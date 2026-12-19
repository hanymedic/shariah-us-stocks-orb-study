"""The pool grows across the five years: a name can have no bars on an early day.

The real store goes 186 -> 189 -> 190 -> 191 names as CEG, GEV, Q, SN and VLTO list, and nothing is
ever dropped. Absence must read as absence: not a zero or null dollar volume in the ranking, not a
seat in the tradable 100 before it has bars, and not a condition 5 that passes because there is no
baseline to fail against.
"""
import pytest

from monday.replay import engine as E
from monday.replay import signals as sig


def _bars(px=50.0, minutes=20, vol=2000):
    out, p = [], px
    for i in range(minutes):
        o = p
        p = p * 1.0005
        out.append({"t": "09:%02d" % i, "o": o, "h": max(o, p), "l": min(o, p), "c": p, "v": vol})
    return out


def _history(days, symbols, late_from=30):
    """{day: {symbol: bars}}: SYM_LATE has bars only from `late_from`, SYM_GHOST never."""
    hist = {}
    for n, day in enumerate(days):
        row = {}
        for sym in symbols:
            row[sym] = _bars()
        if n >= late_from:
            row["SYM_LATE"] = _bars(px=80.0)
        hist[day] = row
    return hist


def test_a_symbol_with_no_bars_yet_is_not_ranked_or_tradable():
    days = ["2021-01-%02d" % (d + 1) for d in range(1, 29)]
    hist = _history(days, ["SYM%02d" % i for i in range(120)])
    day = "2021-01-29"
    rank = E.compute_ranking(hist, day)
    assert "SYM_LATE" not in rank["values"]          # absent from the union of prior days
    assert "SYM_LATE" not in rank["tradable"]
    assert "SYM_LATE" not in rank["ranked"]
    assert "SYM_LATE" not in rank["relvol_baseline"]


def test_a_symbol_that_lists_on_day_thirty_enters_only_once_it_has_bars():
    days = ["2021-02-%02d" % (d + 1) for d in range(0, 28)]
    hist = _history(days, ["SYM%02d" % i for i in range(120)], late_from=0)
    # before it exists, it is nowhere; the day after it appears it can be ranked
    hist["2021-02-01"].pop("SYM_LATE")
    rank_before = E.compute_ranking(hist, "2021-02-02")
    assert "SYM_LATE" not in rank_before["tradable"]
    rank_after = E.compute_ranking(hist, "2021-02-03")
    assert "SYM_LATE" in rank_after["values"]


def test_a_symbol_with_no_bars_at_all_never_appears_anywhere():
    days = ["2021-03-%02d" % (d + 1) for d in range(1, 6)]
    hist = _history(days, ["SYM00", "SYM01"])
    rank = E.compute_ranking(hist, "2021-03-06")
    assert "SYM_GHOST" not in rank["values"]
    assert "SYM_GHOST" not in rank["tradable"]


def test_a_missing_baseline_never_passes_condition_five():
    bars = _bars()
    series = sig.Series(bars)
    checks = sig.bar_checks(bars, 5, series, None, None)   # no baseline: the name has no history
    assert checks["c5"] is False


def test_a_zero_or_null_traded_value_is_not_a_ranking_entry():
    days = ["2021-04-%02d" % (d + 1) for d in range(1, 4)]
    hist = {d: {"SYM00": _bars(), "EMPTY": []} for d in days}
    rank = E.compute_ranking(hist, "2021-04-04")
    assert "EMPTY" not in rank["ranked"]
    assert rank["values"].get("EMPTY") is None


def test_a_day_with_one_symbol_missing_does_not_break_the_replay():
    """The absent name is absent: no bar, no entry, no crash, and the rest of the day still plays."""
    from monday.replay import cli
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03"])
    day = store.days[2]
    day_bars = store.bars(day)
    missing = sorted(day_bars)[0]
    day_bars = {s: b for s, b in day_bars.items() if s != missing}
    _, history, rank, atr, k, cal = cli.per_day_inputs(store, day, None)
    res = E.simulate_day(day, day_bars, history, tape=store.tape(day), qqq=day_bars.get("QQQ"),
                         tradable=rank["tradable"], relvol_base=rank["relvol_baseline"],
                         atr=atr, k=k)
    assert missing not in {t["symbol"] for t in res.trades}
    assert missing not in {e["symbol"] for e in res.entries}


def test_a_present_but_empty_session_is_not_counted_as_a_session():
    """A day where the name has a row but no bars must not count toward its history or its average."""
    days = ["2021-05-%02d" % (d + 1) for d in range(0, 21)]
    hist = {day: {"SYM00": _bars(vol=2000)} for day in days}
    hist[days[0]]["SYM00"] = []                      # the oldest session: a row, no bars
    rank = E.compute_ranking(hist, "2021-05-22")
    assert rank["sessions_seen"]["SYM00"] == 20      # twenty real sessions, the empty one is absent
    assert rank["relvol_baseline"]["SYM00"] == 10000.0   # five minutes x 2000, undeflated
    # and when the empty session is inside the window, the name is short of the lookback and drops out
    hist[days[-1]]["SYM00"] = []
    short = E.compute_ranking(hist, "2021-05-22")
    assert short["sessions_seen"]["SYM00"] == 19
    assert short["values"]["SYM00"] is None and "SYM00" not in short["tradable"]


# ------------------------------------------------- the 20-session rule (b)
def test_a_name_with_fewer_sessions_than_the_lookback_does_not_rank():
    days = ["2021-06-%02d" % (d + 1) for d in range(0, 20)]
    hist = {}
    for n, day in enumerate(days):
        hist[day] = {"SYM00": _bars()}
        if n >= 17:                                  # three sessions of its own, then the ranking day
            hist[day]["SYM_NEW"] = _bars(px=90.0, vol=90000)
    rank = E.compute_ranking(hist, "2021-06-21")
    assert rank["sessions_seen"]["SYM_NEW"] == 3
    assert rank["values"]["SYM_NEW"] is None
    assert "SYM_NEW" not in rank["ranked"] and "SYM_NEW" not in rank["tradable"]
    assert "SYM_NEW" in rank["thin"] and rank["removed"] == 1
    # twenty sessions later it ranks on the same footing as everyone else
    for n in range(20, 40):
        hist["2021-07-%02d" % (n - 19)] = {"SYM00": _bars(), "SYM_NEW": _bars(px=90.0, vol=90000)}
    later = E.compute_ranking(hist, "2021-08-01")
    assert later["values"]["SYM_NEW"] is not None
    assert "SYM_NEW" in later["tradable"]


def test_nothing_is_tradable_until_twenty_prior_sessions_exist():
    days = ["2021-09-%02d" % (d + 1) for d in range(0, 25)]
    hist = {d: {"SYM%02d" % i: _bars() for i in range(5)} for d in days}
    for n in range(1, 25):
        rank = E.compute_ranking(hist, days[n] if n < len(days) else "2021-09-26")
        tradable = rank["tradable"]
        if n < 20:
            assert not tradable, "day %d has only %d prior sessions" % (n, n)
        else:
            assert tradable
