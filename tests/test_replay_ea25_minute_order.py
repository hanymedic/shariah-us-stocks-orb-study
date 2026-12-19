"""EA-25: the replay's minute runs in the live engine's order - daily stop, exits, entries.

SPEC v09 §11.6: "The replay minute runs in the live order: the daily stop, then the exits, then the
entries." Live, `monday/engine.py` on_minute calls each account's `daily_stop()` before anything else,
and `monday/books.py` on_minute returns on `_daily_stop` before its exit loop. The replay used to run
the exits first, so a minute that crossed both a position's own stop and the book's daily stop booked
the ordinary stop at its level and never saw the daily stop the bar's close had crossed.

The minute built here does exactly that: two positions are open, and one bar falls from about 50 to
40. Its low is under both stops, and its close takes the book's equity far below the 2% daily stop.
The daily stop must act first: both positions leave as daily-stop exits at the bid at the bar's
close, not as stops at their level, and the book takes nothing afterwards.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402

CRASH_I = 30          # the bar that falls through both levels
CRASH_TO = 40.0       # its low and its close


def _bars():
    from monday.replay import synth
    day_bars = synth.make_day(seed=11, symbols=2)
    for sym in ("SYM00", "SYM01"):
        px = 50.0
        for b in day_bars[sym]:
            if b["i"] < CRASH_I:
                o = px
                px = px * 1.0002
            else:
                o, px = px, CRASH_TO
            b["o"], b["c"], b["h"], b["l"] = o, px, max(o, px), min(o, px)
            b["v"] = 40000 if 20 <= b["i"] < 24 else 2000
    for b in day_bars["QQQ"]:
        b["o"] = b["c"] = b["h"] = b["l"] = 400.0
    return day_bars, synth.make_history(days=20, symbols=2)


def _day(monkeypatch, pct):
    real_init = B.BookAccount.__init__

    def init(self, spec, start=100000.0, **kw):
        kw["daily_stop_pct"] = pct
        real_init(self, spec, start=start, **kw)

    monkeypatch.setattr(B.BookAccount, "__init__", init)
    return _bars()


def test_no_position_is_closed_before_the_minute_it_was_bought_in(monkeypatch):
    from monday.replay import engine as E
    day_bars, history = _day(monkeypatch, 0.01)
    res = E.simulate_day("2025-10-02", day_bars, history, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert res.trades
    for t in res.trades:
        assert t["exit_i"] >= t["entry_minute"], (
            "a %s exit at bar %d closed a position bought in minute %d" % (
                t["kind"], t["exit_i"], t["entry_minute"]))


def test_the_daily_stop_acts_before_an_ordinary_stop_in_the_same_minute():
    from monday.replay import engine as E
    day_bars, history = _bars()
    res = E.simulate_day("2025-10-02", day_bars, history, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    filled = [d for d in res.decisions if d["kind"] == "entry_filled"]
    assert len(filled) == 2 and all(d["i"] < CRASH_I for d in filled), filled
    # the fixture really is the case: both positions' own stops are above the crash bar's low, so
    # an exit loop run first would have closed them as stops at their level
    crash = day_bars["SYM00"][CRASH_I]
    assert all(d["stop"] > crash["l"] and d["stop"] < crash["o"] for d in filled)

    at_crash = [t for t in res.trades if t["exit_i"] == CRASH_I]
    assert len(at_crash) == 2, res.trades
    for t in at_crash:
        assert t["kind"] == "daily-stop", (
            "the minute crossed the daily stop and the position left as %r: the exits ran before "
            "the daily stop" % t["kind"])
        # the daily stop sells at the bid at the bar's close (§8.2: the first valid bid), which on
        # this path is the close itself - not the stop's level, which the market had already left
        assert t["exit"] == CRASH_TO, t
        assert t["exit"] < t["stop"]
    assert not [t for t in res.trades if t["kind"] == "stop"], res.trades
    stops = [d for d in res.decisions if d["kind"] == "daily_stop"]
    assert {d["i"] for d in stops} == {CRASH_I}
    assert not [d for d in res.decisions if d["kind"] == "exit" and d["i"] == CRASH_I]
    # and no entry after it: the book is halted for the rest of the session
    assert res.accounts["V0"].halted
    assert not [e for e in res.entries if e["i"] >= CRASH_I], res.entries
    assert not [d for d in res.decisions
                if d["kind"] == "entry_filled" and d["i"] >= CRASH_I]
