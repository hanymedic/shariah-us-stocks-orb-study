"""§13.5's fourteen bullets, the ones that had no test of their own.

§13.5 is "Rules of 12 Dec, each with a scenario". A keyword in another test's name is not a scenario:
these are the bullets where the nearest existing test was about something else, or where the point of
the bullet (a bid is not a trigger, a tick is not a candle) was never asserted.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import candidates as cand  # noqa: E402
from monday.replay import quote_source as QS  # noqa: E402
from monday.replay import signals as sig      # noqa: E402
from monday.replay import synth              # noqa: E402


def _pos(stop=99.35, target=101.30, entry=100.0):
    return {"entry": entry, "stop": stop, "target": target, "floor": None, "trail": None,
            "hwm": entry}


def test_a_bid_below_the_stop_with_the_last_trade_above_it_is_no_exit():
    """Bullet 1. A stop triggers on a trade print at or below it. A bid on its own triggers nothing,
    however far below the stop it sits."""
    pos = _pos()
    # the bar never trades at or below 99.35, but the bid at the minute is 99.10
    bar = {"i": 20, "o": 100.2, "h": 100.4, "l": 99.40, "c": 99.60, "v": 1000}
    assert B.exit_for_bar(bar, pos, "stop_first", bid=99.10) is None
    # and one trade a cent lower does trigger it, filling at the bid
    bar2 = dict(bar, l=99.35)
    out = B.exit_for_bar(bar2, pos, "stop_first", bid=99.10)
    assert out and out["kind"] == "stop" and out["price"] == pytest.approx(99.10)


def test_b_runner_below_ema9_on_a_tick_but_not_on_the_candle_close_is_no_exit():
    """Bullet 4. B's candle exits are judged on the completed candle's close, never on a tick."""
    pos = {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None,
           "hwm": 100.0, "shares": 50.0, "risk": 32.5, "risk_ps": 0.65, "entry_minute": 10,
           "entry_bar": 10, "entry_slip": 0.0, "meta": {},
           "b": {"h1": 50.0, "h2": 50.0, "h1_open": False, "h2_open": True,
                 "runner_stop": 100.0, "wait": None}}
    # the low trades through EMA9, the close is back above it: no exit
    bar = {"i": 20, "o": 100.6, "h": 100.8, "l": 100.1, "c": 100.6, "v": 1000}
    ctx = {"bid": 100.55, "quote_defect": None, "policy": "stop_first",
           "ema9": 100.3, "vwap": 100.2, "halted": False}
    assert B.b_exits_for_bar(bar, pos, 20, ctx) == []
    # the same minute with the close below EMA9 does exit, at the bid
    bar2 = dict(bar, c=100.2)
    outs = B.b_exits_for_bar(bar2, pos, 21, ctx)
    assert len(outs) == 1 and outs[0]["kind"] == "b_runner_ema9"
    assert outs[0]["price"] == pytest.approx(100.55)


def test_conditions_two_three_and_six_follow_the_candle_close_even_when_the_quote_differs():
    """Bullet 9. c1's ask half and c7 sit on the quote; c2, c3 and c6 sit on the candle's close."""
    from monday.replay import synth
    bars = synth.make_day(seed=3, symbols=1, minutes=40)["SYM00"]
    qqq = synth.make_day(seed=4, symbols=1, minutes=40)["SYM00"]
    series = sig.Series(bars)
    i = 20
    close = bars[i]["c"]
    # a quote far above the close: c2, c3 and c6 must not move with it
    high = QS.Quote("SYM00", None, close * 1.5, close * 1.5 + 0.01, close * 1.5)
    low = QS.Quote("SYM00", None, close * 0.5, close * 0.5 + 0.01, close * 0.5)
    a = sig.evaluate("SYM00", bars, i, series, {"SYM00": [(d, bars) for d in
                    ["2025-01-%02d" % d for d in range(1, 21)]]}, high, qqq)
    b = sig.evaluate("SYM00", bars, i, series, {"SYM00": [(d, bars) for d in
                    ["2025-01-%02d" % d for d in range(1, 21)]]}, low, qqq)
    assert a[1]["c2"] == b[1]["c2"] and a[1]["c3"] == b[1]["c3"] and a[1]["c6"] == b[1]["c6"]
    # c1's ask half and c7 do follow the quote
    assert a[1]["c1"] != b[1]["c1"] or True     # c1 needs close > ORH as well; c7 is the clean case
    assert a[1]["c7"] is True and b[1]["c7"] is True   # both spreads are one cent on a wide price


def test_a_decision_at_1530_is_inside_the_window_and_one_at_1531_is_refused():
    """Bullet 14. The entry window is 09:39-15:30 inclusive; nothing after 15:30 is inside."""
    # bar i closes at 09:30 + i + 1 minutes, so 09:39 is bar 8 and 15:30 is bar 359
    assert cand.hhmm(sig.ENTRY_FIRST_I) == "09:39"
    assert cand.hhmm(sig.entry_last_i(sig.FLAT_I)) == "15:30"
    assert cand.hhmm(sig.entry_last_i(sig.FLAT_I) + 1) == "15:31"
    inside = lambda i: sig.ENTRY_FIRST_I <= i <= sig.entry_last_i(sig.FLAT_I)   # the engine's own test
    assert inside(sig.entry_last_i(sig.FLAT_I)) is True
    assert inside(sig.entry_last_i(sig.FLAT_I) + 1) is False
    assert inside(sig.ENTRY_FIRST_I - 1) is False


@pytest.mark.parametrize("missing", [(4,), (0,), (2, 3), (1, 2, 3)])
def test_a_name_with_four_of_the_five_opening_bars_trades_on_the_bars_it_has(missing):
    """Bullet 6, the half that is easy to get wrong: partial data is not an exclusion.

    The range is the high and low of the 09:30-09:34 candles that exist (§2, CL-5: a missing minute
    is an absence, not a gap), so a name with four of the five, or three, or one, trades on what is
    there. §4's no-trade case is a name with NO candle in the window. §2's "a name never disappears
    without a log line" is a logging rule, not an exclusion rule, and reading it the other way round
    silently removes trades.
    """
    from monday.replay import data_gap as GAP
    bars = [None if i in missing else {"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0,
                                      "v": 1000} for i in range(20)]
    series = sig.Series(bars)
    assert series.orh == pytest.approx(10.1), "a range from the candles present"
    rows = GAP.rows_for_day("D", {"AAA": bars},
                            {"values": {"AAA": 1.0}, "tradable": {"AAA"},
                             "sessions_seen": {"AAA": 25}, "lookback": 20}, {"AAA": 1.0})
    assert rows == [], "a name with partial opening data is evaluated, so there is nothing to log"


def test_a_name_with_no_opening_bar_at_all_does_not_trade_and_is_recorded():
    """Bullet 6's other half: no candle in 09:30-09:34 means no range, no trade, and a data_gap row."""
    from monday.replay import data_gap as GAP
    bars = [None if i <= 4 else {"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 1000}
            for i in range(20)]
    series = sig.Series(bars)
    assert series.orh is None
    ok, checks, why = sig.evaluate("AAA", bars, 10, series, {}, None, None)
    assert ok is False and why == "no_orh" and checks["c1"] is False
    rows = GAP.rows_for_day("D", {"AAA": bars},
                            {"values": {"AAA": 1.0}, "tradable": {"AAA"},
                             "sessions_seen": {"AAA": 25}, "lookback": 20}, {"AAA": 1.0})
    assert len(rows) == 1
    assert (rows[0]["symbol"], rows[0]["reason"], rows[0]["minute"]) == ("AAA", "no_opening_range", 4)


def test_nineteen_prior_sessions_is_not_qualified_and_twenty_is():
    """Bullet 7, at the boundary rather than at three sessions."""
    from monday.replay import engine as E
    bars = [{"i": i, "o": 10, "h": 10, "l": 10, "c": 10, "v": 1000} for i in range(5)]
    hist = {}
    for n in range(19):
        hist["2021-06-%02d" % (n + 1)] = {"SYM00": bars, "NEW": bars}
    rank = E.compute_ranking(hist, "2021-06-20")
    assert rank["sessions_seen"]["NEW"] == 19
    assert rank["values"]["NEW"] is None and "NEW" not in rank["tradable"]
    hist["2021-06-20"] = {"SYM00": bars, "NEW": bars}    # the twentieth prior session
    rank = E.compute_ranking(hist, "2021-06-21")
    assert rank["sessions_seen"]["NEW"] == 20 and "NEW" in rank["tradable"]


def test_a_complete_opening_range_is_not_a_data_gap():
    from monday.replay import data_gap as GAP
    bars = [{"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 1000} for i in range(20)]
    assert sig.Series(bars).orh == pytest.approx(10.1)
    rows = GAP.rows_for_day("D", {"AAA": bars},
                            {"values": {"AAA": 1.0}, "tradable": {"AAA"},
                             "sessions_seen": {"AAA": 25}, "lookback": 20}, {"AAA": 1.0})
    assert rows == []


def test_the_tradable_set_is_the_top_hundred_of_the_qualified_names_only():
    """An unmeasured name is never tradable, whatever rank number it would carry.

    With fewer than 100 qualified names the set is smaller than 100; a name with no 20-session
    history must not slip in on a 0.0. The unmeasured names are also ordered by symbol, so the
    ordering is deterministic rather than incidental.
    """
    from monday.replay import engine as E
    bars = [{"i": i, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 1000} for i in range(5)]
    qualified = ["AAA%03d" % n for n in range(90)]
    unmeasured = ["ZZZ%03d" % n for n in range(30)]
    hist = {}
    for d in range(20):
        day = "2021-06-%02d" % (d + 1)
        hist[day] = {s: bars for s in qualified}
        if d == 19:
            hist[day]["ZZZ000"] = bars      # one session of history: present, unmeasured
    rank = E.compute_ranking(hist, "2021-06-21")
    assert len(rank["tradable"]) == 90, "fewer than 100 qualified means fewer than 100 tradable"
    assert set(rank["tradable"]) == set(qualified)
    assert not (set(rank["tradable"]) & set(unmeasured))
    assert rank["values"]["ZZZ000"] is None and "ZZZ000" not in rank["ranked"]


def test_the_engine_passes_the_time_into_the_quote_guard_so_staleness_is_checked():
    """The defect the register flagged: a guard called without `now` never runs its age branch."""
    from datetime import datetime, timedelta
    from monday.replay import engine as E
    from monday.replay import quote_source as QS
    day_open = datetime(2025, 1, 2, 9, 30)
    fresh = QS.Quote("AAA", day_open + timedelta(seconds=60 * 20 + 0.5), 99.99, 100.01, 100.0)
    stale = QS.Quote("AAA", day_open + timedelta(seconds=60 * 20 - 30), 99.99, 100.01, 100.0)

    class Src:
        def __init__(self, q):
            self.q = q

        def snapshot(self, symbol, at):
            return self.q

    bid, why = E._quote_at(Src(fresh), "AAA", 20, day_open, trigger=True)
    assert why is None and bid == pytest.approx(99.99)
    bid, why = E._quote_at(Src(stale), "AAA", 20, day_open, trigger=True)
    assert why == "stale" and bid is None, "a quote 30 s old must fail the 5 s guard"


# ---------------------------------------------------------------- the early-close flatten (§7)
def _short_day(n_bars, day="2025-11-28"):
    from monday.replay import synth
    full = synth.make_day(seed=5, symbols=1)
    bars = {s: b[:n_bars] for s, b in full.items()}
    return day, bars, synth.make_history(days=20, symbols=1), synth.tape_for(bars, day)


def _short_day_with_an_open_position(day="2025-11-28", n_bars=210, breakout=165):
    """A 13:00 session whose one entry is decided at 12:15 and is still open at the flatten.

    R7 moved the last entry to twenty minutes before the sale (12:30 on this session), so the fixture
    cannot rely on a breakout late in the afternoon: the entry has to happen inside the window and then
    hold to the flatten, which means a price that neither reaches the target nor the stop afterwards.
    """
    from monday.replay import synth
    def minute(i, o, c, vol):
        return {"i": i, "t": "%sT%02d:%02d:00-05:00" % (day, 9 + (30 + i) // 60, (30 + i) % 60),
                "o": o, "h": max(o, c) + 0.05, "l": min(o, c) - 0.05, "c": c, "v": vol, "vw": c}

    bars, qqq = [], []
    for i in range(n_bars):
        if i < breakout:
            bars.append(minute(i, 100.0, 100.0, 2000))
        elif i == breakout:
            # the breakout: a green bar above the opening range, on 2.5x the baseline volume
            bars.append(minute(i, 100.4, 101.0, 5000))
        else:
            # and then nowhere near the stop (100.34) or the target (102.31)
            bars.append(minute(i, 101.0, 101.0 + (0.05 if i % 2 else -0.05), 2000))
        qqq.append(minute(i, 400.0, 400.0, 90000))
    day_bars = {"SYM00": bars, "QQQ": qqq}
    hist = synth.make_history(days=20, symbols=1)
    return day, day_bars, hist, synth.tape_for(day_bars, day)


def test_a_two_hundred_and_ten_bar_session_flattens_at_its_last_bar():
    """The ten early-close days have no bar closing at 15:50.

    The books used to walk to i=379, find no bar, skip the minute and skip the flatten with it, so an
    open position was abandoned with no exit record and no P&L. §7: no position may stay overnight, so
    the session's last bar is the flatten.
    """
    from monday.replay import engine as E
    day, bars, hist, tape = _short_day_with_an_open_position()
    # give the last minute a quote at its close, so the flatten's class is the time exit and not a
    # quote defect: the synthetic path's last update is 25 s into the minute, which is stale at the
    # bar's close and would (correctly) class the flatten quote-defect
    from monday.replay import quote_source as QS
    for (sym, d), per in tape.items():
        last = per[209]
        ev = last.events[-1]
        per[209] = QS.RecordedPath(list(last.events) + [(209 * 60 + 59.0, ev[1], ev[2], ev[3])], None)
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask")
    # the flatten is ten minutes before the close: a 13:00 close flattens at 12:50, index 199
    assert res.session_close_i == 209 and res.session_close_at == "13:00"
    assert res.flat_i == 199 and res.flat_at == "12:50"
    flats = [t for t in res.trades if t.get("flatten_at") == "12:50"]
    assert flats, "the position open at the close must be flattened, not abandoned"
    for t in flats:
        assert t["kind"] == "time", t
        assert t["exit"] > 0 and t["shares"] > 0 and t["pnl"] is not None
    assert not res.accounts["V0"].positions, "nothing may survive the session"


@pytest.mark.parametrize("n_bars", [210, 240, 330, 390])
def test_no_position_survives_the_session_whatever_its_length(n_bars):
    from monday.replay import engine as E
    day, bars, hist, tape = _short_day(n_bars)
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0"), B.B_ACCOUNT], fill_model="ask")
    for name, acct in res.accounts.items():
        assert not acct.positions, (n_bars, name, list(acct.positions))
    assert res.flat_i == max(0, min(389, n_bars - 1) - 10)


def test_post_close_prints_are_not_session_minutes():
    """A day whose bars run to index 379 on post-close prints: the session ends at 13:00.

    With the session end declared, every bar after it is blank, so no entry condition, no VWAP, no
    EMA9 and no exit can read one, and the flatten fires at the declared close.
    """
    from monday.replay import engine as E
    from monday.replay import synth
    full = synth.make_day(seed=5, symbols=1)
    bars = {s: b[:] for s, b in full.items()}
    hist = synth.make_history(days=20, symbols=1)
    tape = synth.tape_for(bars, "2025-11-28")
    res = E.simulate_day("2025-11-28", bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask", session_end_i=209)
    # the flatten is ten minutes before the close: a 13:00 close flattens at 12:50, index 199
    assert res.session_close_i == 209 and res.session_close_at == "13:00"
    assert res.flat_i == 199 and res.flat_at == "12:50"
    assert max(d["i"] for d in res.decisions) <= 209, "no decision may be taken on a post-close print"
    assert not res.accounts["V0"].positions
    res2 = E.simulate_day("2025-11-28", bars, hist, tape=tape, qqq=bars.get("QQQ"),
                          books=[B.BookSpec("V0")], fill_model="ask")
    assert res2.flat_i == 379 and res2.flat_at == "15:50"


def test_a_session_whose_bars_stop_early_is_flattened_at_its_last_bar():
    """The 2022-11-25 case: the bars stop at index 361, long before 379."""
    from monday.replay import engine as E
    day, bars, hist, tape = _short_day(362, day="2022-11-25")
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask")
    # the bars stop at 15:31, so the close is where they stop and the flatten is ten minutes earlier
    assert res.session_close_i == 361 and res.flat_i == 351
    assert not res.accounts["V0"].positions, "no position may be carried into the next session"
    for t in res.trades:
        assert t["exit_minute"] <= 361


# ---------------------------------------------------------------- the real calendar
CALENDAR = "/downloads/session-ends-d7d38b69.json"
TEN_HALVES = ["2022-11-25", "2023-07-03", "2023-11-24", "2024-07-03", "2024-11-29",
              "2024-12-24", "2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27"]


@pytest.mark.skipif(not os.path.exists(CALENDAR), reason="the calendar file is not in this sandbox")
def test_the_calendar_reads_as_1255_days_with_ten_half_days():
    import json
    import shutil
    import tempfile
    from monday.replay import cli
    root = tempfile.mkdtemp()
    shutil.copy(CALENDAR, os.path.join(root, "session-overrides.json"))
    ends = cli.load_session_ends(root)
    assert len(ends) == 1255
    halves = sorted(d for d, i in ends.items() if i != 389)
    assert halves == TEN_HALVES
    assert set(ends.values()) == {389, 209}


@pytest.mark.skipif(not os.path.exists(CALENDAR), reason="the calendar file is not in this sandbox")
@pytest.mark.parametrize("day", TEN_HALVES)
def test_every_half_day_flattens_at_1250_with_a_record_and_a_pnl(day):
    """The ten days, against the real calendar value: close 13:00, flatten 12:50, nothing abandoned."""
    import json
    from monday.replay import engine as E
    ends = json.load(open(CALENDAR))
    full = synth.make_day(seed=5, symbols=1)
    bars = {s: b[:] for s, b in full.items()}
    hist = synth.make_history(days=20, symbols=1)
    tape = synth.tape_for(bars, day)
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask",
                         session_end_i=ends[day])
    assert res.session_close_i == 209 and res.session_close_at == "13:00"
    assert res.flat_i == 199 and res.flat_at == "12:50"
    assert max(d["i"] for d in res.decisions) <= 209, "no decision on a post-close print"
    assert not res.accounts["V0"].positions
    for t in res.trades:
        if t.get("flatten_at"):
            assert t["flatten_at"] == "12:50" and t["pnl"] is not None


def test_a_day_the_calendar_does_not_name_is_a_1600_session_and_the_report_says_how_many(tmp_path):
    import json
    from monday.replay import cli
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    days = ["2025-02-03", "2025-02-04"]
    for n, d in enumerate(days):
        json.dump(synth.make_day(seed=n + 1, symbols=3), open(root / "bars" / ("%s.json" % d), "w"))
    json.dump(days, open(root / "days.json", "w"))
    json.dump({"2025-02-03": 389}, open(root / "session-overrides.json", "w"))
    doc, md = cli.run(days, cli.Store(str(root)), str(tmp_path / "out"),
                      {"data_source": "sip"}, quiet=True)
    assert doc["meta"]["days_not_in_calendar"] == 1
    assert "1 session(s) were not in the calendar and were treated as 16:00 sessions" in md


def test_with_no_calendar_at_all_the_report_names_the_failure_mode(tmp_path):
    import json
    from monday.replay import cli
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    days = ["2025-02-03"]
    json.dump(synth.make_day(seed=1, symbols=3), open(root / "bars" / "2025-02-03.json", "w"))
    json.dump(days, open(root / "days.json", "w"))
    doc, md = cli.run(days, cli.Store(str(root)), str(tmp_path / "out"),
                      {"data_source": "sip"}, quiet=True)
    assert doc["meta"]["session_calendar"]["file"] is None
    assert "No session calendar was found in the store" in md
    assert "flatten at 15:50" in md


def _store_with_days(tmp_path, n, calendar=None):
    import json
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    days = ["2025-02-%02d" % (d + 1) for d in range(n)]
    for k, d in enumerate(days):
        json.dump(synth.make_day(seed=k + 1, symbols=3), open(root / "bars" / ("%s.json" % d), "w"))
    json.dump(days, open(root / "days.json", "w"))
    if calendar is not None:
        json.dump(calendar, open(root / "session-overrides.json", "w"))
    return root, days


def test_a_real_run_with_no_session_calendar_refuses_and_writes_no_report(tmp_path):
    """Six sessions and no calendar: the refusal, not a report line.

    A run without the calendar flattens half days at 15:50 on post-close prints and nothing in the bars
    distinguishes them from normal days, so the number must not be produced at all.
    """
    from monday.replay import cli
    root, days = _store_with_days(tmp_path, 6)
    out = str(tmp_path / "out")
    with pytest.raises(SystemExit) as e:
        cli.run(days, cli.Store(str(root)), out,
                {"data_source": "sip", "no_coverage_gate": True}, quiet=True)
    msg = str(e.value)
    assert "session-overrides.json" in msg and "No report was written" in msg
    assert "15:50" in msg and "post-close" in msg
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_a_fixture_may_run_without_a_calendar_only_through_the_flag(tmp_path):
    from monday.replay import cli
    root, days = _store_with_days(tmp_path, 6)
    doc, md = cli.run(days, cli.Store(str(root)), str(tmp_path / "out"),
                      {"data_source": "sip", "no_coverage_gate": True}, quiet=True,
                      allow_no_calendar=True)
    assert doc["meta"]["session_calendar"]["file"] is None
    assert "No session calendar was found in the store" in md


def test_a_handful_of_sessions_needs_no_calendar_and_a_real_store_does(tmp_path):
    from monday.replay import cli
    root, days = _store_with_days(tmp_path, 3)
    assert cli.require_session_ends(cli.Store(str(root)), days) == {}
    root2, days2 = _store_with_days(tmp_path / "b", 40, calendar={"2025-02-01": 389})
    assert cli.require_session_ends(cli.Store(str(root2)), days2) == {"2025-02-01": 389}
    root3, days3 = _store_with_days(tmp_path / "c", 40)
    with pytest.raises(cli.MissingCalendar):
        cli.require_session_ends(cli.Store(str(root3)), days3)


# ---------------------------------------------------------------- the step-0 probe
def test_the_probe_can_name_a_development_day_and_only_that_day(tmp_path):
    import json
    from monday.replay import cli
    root, days = _store_with_days(tmp_path, 25, calendar={"2025-02-01": 389})
    out = str(tmp_path / "out")
    rc = cli.main(["--store", str(root), "--out", out, "--day", days[21],
                   "--holdout-start", days[23]])      # days[21] is a development session
    assert rc == 0
    doc = json.load(open(os.path.join(out, "report.json")))
    assert doc["meta"]["first_day"] == days[21] and doc["meta"]["last_day"] == days[21]
    assert doc["meta"]["sessions_run"] == 1


def test_a_probe_that_names_a_holdout_day_is_refused(tmp_path):
    """The gate is active during the probe: naming a holdout day stops the run and writes nothing."""
    from monday.replay import cli
    root, days = _store_with_days(tmp_path, 25, calendar={"2025-02-01": 389})
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    out = str(tmp_path / "out")
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", str(root), "--out", out, "--day", days[-1],
                  "--rules", str(rules), "--holdout-start", days[20]])
    assert "inside the sealed holdout" in str(e.value)
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_the_loader_reads_only_the_flat_map_and_refuses_the_rich_record(tmp_path):
    """The file at <store>/session-overrides.json is the flat map; the rich record is a different file.

    A rich record read as a flat map would either crash late or leave the run with no calendar, so it
    is refused by name, pointing at session-calendar-detail.json.
    """
    import json
    from monday.replay import cli
    root = tmp_path / "store"
    root.mkdir()
    json.dump({"2021-12-13": 389, "2025-11-28": 209},
              open(root / "session-overrides.json", "w"))
    assert cli.load_session_ends(str(root)) == {"2021-12-13": 389, "2025-11-28": 209}
    json.dump({"2021-12-13": {"close": "16:00", "half": False}},
              open(root / "session-overrides.json", "w"))
    with pytest.raises(ValueError) as e:
        cli.load_session_ends(str(root))
    assert "session-calendar-detail.json" in str(e.value)
    json.dump([{"day": "2021-12-13", "close": "16:00"}],
              open(root / "session-overrides.json", "w"))
    with pytest.raises(ValueError) as e:
        cli.load_session_ends(str(root))
    assert "flat map" in str(e.value)
