"""A2B-49: bars removed after the flatten cannot change the flatten.

`close_i` was `min(calendar_end, last_bar, 379)`, so a tape that stopped early pulled the close - and the
flatten ten minutes before it - earlier with it. The auditor's reproduction: calendar end 59, a 60-bar tape
exited at 49; removing only indices 54-59 moved the reported close to 53 and the exit to 43, both exits
before the removed data. §11.1: a missing later bar cannot change a decision on an identical earlier prefix.

When the calendar names the day, the close is the calendar's; the flatten's price is the last bar at or
before the flatten minute, and a position with nothing to price it is left unpriced and counted rather than
priced at the session open.
"""
import pytest

from monday.replay import books as B
from monday.replay import engine as E
from test_replay_13_5_audit import _short_day_with_an_open_position


def _run(bars, day, hist, tape, end_i):
    return E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                          books=[B.BookSpec("V0")], fill_model="ask", session_end_i=end_i)


def test_removing_bars_after_the_flatten_does_not_move_the_exit():
    day, bars, hist, tape = _short_day_with_an_open_position()      # 210 bars, the flatten at 199
    full = _run(bars, day, hist, tape, 209)
    assert full.flat_i == 199 and full.session_close_i == 209, (full.flat_i, full.session_close_i)
    assert [t for t in full.trades if t.get("flatten_at")], "the fixture holds no position at the flatten"
    # every bar after the flatten minute is removed: nothing a decision at 199 could depend on
    cut = {s: b[:200] for s, b in bars.items()}
    part = _run(cut, day, hist, tape, 209)
    assert part.session_close_i == 209, (
        "the close moved to %r because the tape stopped at 199: the calendar names this day"
        % (part.session_close_i,))
    assert part.flat_i == 199, part.flat_i
    assert [t["exit"] for t in full.trades] == [t["exit"] for t in part.trades], (
        "the exit changed when bars after it were removed: %r vs %r"
        % ([t["exit"] for t in full.trades], [t["exit"] for t in part.trades]))
    assert [t.get("flatten_at") for t in full.trades] == [t.get("flatten_at") for t in part.trades]


def test_a_day_the_calendar_does_not_name_still_closes_where_its_bars_stop():
    """The other half of the rule, unchanged: no calendar entry means the last bar is the close."""
    day, bars, hist, tape = _short_day_with_an_open_position()
    cut = {s: b[:200] for s, b in bars.items()}
    res = _run(cut, day, hist, tape, None)
    assert res.session_close_i == 199 and res.flat_i == 189, (res.session_close_i, res.flat_i)
    assert not res.accounts["V0"].positions


def test_the_last_bar_at_or_before_a_minute_is_the_price_the_flatten_uses():
    """The rule the flatten's fallback runs on, as a unit, plus the property it exists for.

    Driven from a hole in the tape as far as the fixtures allow: with the flatten minute's bar removed the
    exit is still priced, and it is priced from a market price at or near that minute - never from the
    session open, which is nine hours earlier and did not trade then. The pure helper is asserted directly
    because the tape in these fixtures always carries a quote somewhere at the flatten minute, so the
    bar-only path (`close-no-bid`) is not reachable from them; that is stated rather than papered over.
    """
    day, bars, hist, tape = _short_day_with_an_open_position()
    holed = {s: (b[:199] + [None] + b[200:]) if s == "SYM00" else b[:] for s, b in bars.items()}
    res = _run(holed, day, hist, tape, 209)
    flats = [t for t in res.trades if t.get("flatten_at")]
    assert flats, "the position was not flattened"
    day_open = float(bars["SYM00"][0]["o"])
    last_before = float(bars["SYM00"][198]["c"])
    assert last_before != day_open, "the fixture cannot tell the two prices apart"
    for t in flats:
        assert abs(t["exit"] - day_open) > 0.5, (
            "the flatten was priced at the session open (%r): the last bar before it is %r"
            % (t["exit"], last_before))
    # and the helper itself: the last present bar at or before the minute, None before the first
    assert E._last_close_at_or_before(holed["SYM00"], 199) == pytest.approx(last_before)
    assert E._last_close_at_or_before(holed["SYM00"], 100) == pytest.approx(float(bars["SYM00"][100]["c"]))
    assert E._last_close_at_or_before([None, None], 1) is None
