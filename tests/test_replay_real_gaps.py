"""The real gappy day, end to end: ranking, traded value, splits, coverage and a full simulate_day.

This is the test the fixtures could not be: on 2024-12-09, 142 of 190 symbols have at least one
missing minute, so every consumer of a minute-indexed bar list meets a None on the first real day.
The store here is built from that file alone - the same gappy day repeated as the twenty prior
sessions the ranking and condition 5 need, which is the cheapest way to give them real history.
"""
import gzip
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import bars as B          # noqa: E402
from monday.replay import cli as cli_mod     # noqa: E402
from monday.replay import corporate          # noqa: E402
from monday.replay import engine as E        # noqa: E402
from monday.replay import signals as sig     # noqa: E402
from monday.replay import tape_coverage as TC  # noqa: E402

REAL = "/downloads/2024-12-09.json-d046a4ae.gz"


def _real():
    if not os.path.exists(REAL):
        pytest.skip("the real bars file is not on this box")
    with gzip.open(REAL, "rt") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    raw = _real()
    root = str(tmp_path_factory.mktemp("store"))
    os.makedirs(os.path.join(root, "bars"))
    days = ["2024-11-%02d" % d for d in range(1, 21)] + ["2024-12-09"]
    json.dump(days, open(os.path.join(root, "days.json"), "w"))
    blob = json.dumps(raw)
    for d in days:
        open(os.path.join(root, "bars", "%s.json" % d), "w").write(blob)
    return cli_mod.Store(root), days


def test_a_real_gappy_day_survives_the_whole_input_path(store):
    st, days = store
    day = days[-1]
    day_bars, history, rank, atr, k, cal = cli_mod.per_day_inputs(st, day, None)
    placed = day_bars["TPL"]
    assert [b["i"] for b in placed if b is not None] == [B.session_minute(b["t"])
                                                        for b in placed if b is not None]
    assert placed[1] is None and placed[6] is None and placed[7] is not None
    assert rank["values"], "the ranking produced nothing on a real day"
    assert rank["tradable"], "no name was tradable on a real day"
    assert any(rank["relvol_baseline"].values())
    assert sig.tradable_value(day_bars["TPL"]) > 0
    assert sig.first_five_minute_volume(day_bars["TPL"]) is not None
    assert k and cal.get("k")


def test_a_real_gappy_day_runs_a_whole_simulation(store):
    st, days = store
    day = days[-1]
    day_bars, history, rank, atr, k, _cal = cli_mod.per_day_inputs(st, day, None)
    res = E.simulate_day(day, day_bars, history, qqq=day_bars.get("QQQ"),
                         tradable=rank["tradable"], relvol_base=rank["relvol_baseline"],
                         atr=atr, k=k)
    assert res is not None and res.trades is not None
    assert res.synthetic_path is True


def test_a_real_gappy_day_passes_the_coverage_gate_without_raising(store):
    st, days = store
    day = days[-1]
    splits = cli_mod.load_splits(st)
    day_bars, history, qqq, atr, k = TC.day_inputs(st, day, splits)
    _close_i, flat_i = TC.session_bounds(day_bars)
    r = TC.check_day(day, day_bars, history, qqq, {}, flat_i=flat_i, atr=atr, k=k)
    # the same gappy day is its own twenty sessions of history here, so condition 5's volume ratio
    # is exactly 1 and nothing qualifies: what this asserts is that the gate walks a real day full
    # of holes and returns counts rather than raising
    assert r["qualifying_minutes"] == 0
    assert r["reads"] == 0 and r["gaps"] == []
    assert TC.entry_requirement(day_bars, history, qqq, flat_i) == {}


def test_adjust_bars_keeps_the_holes(store):
    st, days = store
    bars = st.bars(days[-1])["TPL"]
    out = corporate.adjust_bars(bars, 2.0)
    assert len(out) == len(bars)
    assert out[1] is None and out[6] is None
    assert out[7]["c"] == pytest.approx(bars[7]["c"] / 2.0)


def test_the_gate_walks_every_symbol_of_the_real_day(store):
    """Every one of the 190 symbols, not just the sample path: the probe crash was on one of them."""
    st, days = store
    day = days[-1]
    splits = cli_mod.load_splits(st)
    day_bars, history, qqq, atr, k = TC.day_inputs(st, day, splits)
    _close_i, flat_i = TC.session_bounds(day_bars)
    holes = sum(1 for bars in day_bars.values() for b in bars if b is None)
    assert holes > 1000, holes            # the day carries thousands of missing minutes
    for sym in sorted(day_bars):
        if sym == "QQQ":
            continue
        TC.entry_minutes(sym, day_bars[sym], {sym: history.get(sym) or []}, qqq, flat_i)
    r = TC.check_day(day, day_bars, history, qqq, {}, flat_i=flat_i, atr=atr, k=k)
    assert isinstance(r["gaps"], list)


PROBE = "/downloads/2022-01-18.json-0ce29278.gz"


def expected_names():
    return ["IT", "ROP", "WAT", "WST"]


@pytest.fixture(scope="module")
def probe_day():
    if not os.path.exists(PROBE):
        pytest.skip("the 2022-01-18 file is not on this box")
    with gzip.open(PROBE, "rt") as f:
        return B.normalise_day(json.load(f), day="2022-01-18")


def test_the_four_names_with_no_0930_bar_take_their_open_and_evaluate_condition_6(probe_day):
    """IT, ROP, WST and WAT have no bar in the first minute on the real 2022-01-18 file.

    Their open is the open of the first regular-session trade they had, late_open says which minute
    that was, and condition 6 is evaluated rather than refused.
    """
    from monday import signals as live
    expected = {"IT": 3, "ROP": 4, "WST": 4, "WAT": 2}
    qqq = probe_day["QQQ"]
    for sym, late in expected.items():
        placed = probe_day[sym]
        assert placed[0] is None, sym
        o, late_minute = live.session_open(placed)
        assert o == pytest.approx(placed[late]["o"]), sym
        assert late_minute == late, (sym, late_minute)
        checks = sig.bar_checks(placed, late, sig.Series(placed), 1.0, qqq)
        assert checks["c6"] in (True, False), (sym, checks)      # evaluated, not refused
        assert sig.gain_from_open(placed, late) == pytest.approx(
            placed[late]["c"] / o - 1.0)


def test_the_probe_day_carries_the_missing_minutes_the_probe_crashed_on(probe_day):
    holes = sum(1 for bars in probe_day.values() for b in bars if b is None)
    assert holes == 6019, holes
    late = [s for s, bars in probe_day.items() if bars and bars[0] is None]
    assert set(expected_names()) <= set(late)


def test_the_rolling_atr_on_the_real_day_moves_with_the_decision_and_differs_from_the_constant(store):
    """§8 on the real gappy day: k x ATR(14 completed five-minute bars) at the DECISION moment.

    The engine used to hand stop_for a per-day ATR measured at the previous close, so every entry of
    a day carried one stop width. This pins the quantity the stop now reads, on TPL's real bars:
    it is built from completed five-minute buckets only, it moves as the day goes on, and it is not
    the per-day constant. (The engine's call site is exercised end to end on the fixture days in
    tests/test_replay_books.py; on this store the synthetic quote path takes no V2 entry.)
    """
    from monday import signals as live
    st, days = store
    day = days[-1]
    day_bars, history, _rank, atr, _k, _cal = cli_mod.per_day_inputs(st, day, None)
    bars = day_bars["TPL"]
    rows = history.get("TPL") or []
    early = live.atr_at_decision(bars, rows, 20)
    late = live.atr_at_decision(bars, rows, 300)
    assert early and late
    assert abs(early - late) > 1e-6, "the ATR is a constant across the day: not the decision read"
    assert abs(late - atr["TPL"]) > 1e-6, "the decision ATR equals the prior-close constant"
    buckets = live.five_minute_buckets(bars, now_minute=300)
    assert buckets and all(b["i"] * 5 + 4 <= 300 for b in buckets)
    assert [b["i"] for b in buckets] == sorted(set(b["i"] for b in buckets))
    assert sum(1 for b in buckets if b["bars"] < 5) > 0, "no sparse bucket on a real gappy day"
    raw = [None if b is None else {k: v for k, v in b.items() if k != "i"} for b in bars]
    assert live.atr_at_decision(raw, rows, 300) == pytest.approx(late)
