"""Item 1: V2's k is calibrated across the 100 tradable names, not across every name in the store.

SPEC v05 §8: "k is set before 09:30 each day so that the median of k x ATR% across the 100 tradable
names, measured at the previous session's close, equals 0.65%." The pool is a population, so it
changes the number: the top 100 by relative volume are the volatile names, and a median taken over
every name with an ATR is a different median over a different population.
"""
from monday.replay import cli, synth
from monday.replay import report as RPT


class _Store:
    """Days and bars in memory: the surface atr_inputs and per_day_inputs read."""

    def __init__(self, days, bars_by_day):
        self.days = list(days)
        self._bars = bars_by_day

    def bars(self, day):
        return self._bars.get(day, {})

    def hist(self, day):
        return self._bars.get(day, {})


def _days(n):
    return ["2025-02-%02d" % (d + 1) for d in range(n)]


def _store(days, symbols=6, wide=(), factor=0.25):
    """Synthetic sessions; every name in `wide` gets a blown-out intraday range."""
    bars = {}
    for n, d in enumerate(days):
        day = synth.make_day(seed=n + 1, symbols=symbols)
        for sym in wide:
            for b in day.get(sym, []):
                b["h"] = round(b["c"] * (1 + factor), 2)
                b["l"] = round(b["c"] * (1 - factor), 2)
        bars[d] = day
    return _Store(days, bars)


# --------------------------------------------------- the pool is the population the median is over
def test_a_name_outside_the_tradable_set_does_not_move_k():
    """A wildly volatile name that is not in the tradable set must leave k exactly where it was."""
    days = _days(15)
    day = days[-1]
    pool = {"SYM00", "SYM01", "SYM02"}
    quiet = _store(days)
    loud = _store(days, wide=("SYM03", "SYM04", "SYM05"))

    _, cal_quiet = cli.atr_inputs(quiet, day, None, pool=pool)
    _, cal_loud = cli.atr_inputs(loud, day, None, pool=pool)
    assert cal_quiet["k"] and cal_loud["k"]
    assert cal_loud["k"] == cal_quiet["k"]
    assert cal_loud["median_atr_pct"] == cal_quiet["median_atr_pct"]
    assert cal_loud["n"] == 3
    assert cal_loud["pool_requested"] == 3
    assert cal_loud["pool_no_atr"] == 0
    assert cal_loud["pool"] == "the tradable names"

    # the same names outside the pool do move a median taken over everything: the population is the
    # whole point, not a detail of the wiring
    _, all_quiet = cli.atr_inputs(quiet, day, None)
    _, all_loud = cli.atr_inputs(loud, day, None)
    assert all_loud["median_atr_pct"] > all_quiet["median_atr_pct"]
    assert all_loud["k"] < all_quiet["k"]
    assert all_loud["pool_requested"] is None


def test_a_tradable_name_without_an_atr_is_counted_not_silently_dropped():
    """Day one of a listing: in the tradable set, no ATR yet. It cannot enter the median, and the
    report has to be able to say how many such names there were."""
    days = _days(15)
    day = days[-1]
    _, cal = cli.atr_inputs(_store(days), day, None, pool={"SYM00", "NOT_IN_THE_STORE"})
    assert cal["pool_requested"] == 2
    assert cal["pool_no_atr"] == 1
    assert cal["n"] == 1


# --------------------------------------------------- the wiring: per_day_inputs passes the ranking
def test_per_day_inputs_calibrates_on_the_tradable_set_the_ranking_produced(monkeypatch):
    days = _days(25)
    store = _store(days)
    day = days[-1]
    real = cli.R.compute_ranking
    calls = []

    def spy(history_by_day, d, lookback=None):
        out = real(history_by_day, d)
        calls.append(out["tradable"])
        return out

    monkeypatch.setattr(cli.R, "compute_ranking", spy)
    day_bars, history, rank, atr, k, cal = cli.per_day_inputs(store, day, None)
    assert calls, "the ranking has to run before the calibration, or the pool cannot be known"
    assert rank["tradable"] == calls[-1]
    assert cal["pool"] == "the tradable names"
    assert cal["pool_requested"] == len(rank["tradable"])
    assert cal["n"] == len([s for s in rank["tradable"] if s in atr])
    assert k == cal["k"] and k is not None


def test_the_report_names_the_calibration_pool():
    doc = RPT.build([], [], meta={"atr_calibration": {
        "k": 1.2, "n": 100, "pool": "the tradable names", "pool_requested": 100, "pool_no_atr": 4,
        "median_atr_pct": 0.5, "median_stop_width_pct": 0.65,
        "stop_width_pct": {"p10": 0.3, "median": 0.65, "p90": 1.1}, "wider_than_daily_stop": 3}})
    md = RPT.render(doc)
    assert "the 100 tradable names" in md
    assert "4 tradable names had no ATR" in md
