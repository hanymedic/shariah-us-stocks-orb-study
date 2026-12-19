"""A2B-50: a flatten minute with no bars is still the flatten.

The minute loop skips a minute where no symbol has a bar (`if not any(...): continue`), and that guard sits
ABOVE `if i == flat_i:`. So a flatten minute whose bars are all missing skips the flatten with the minute,
the loop ends, and a filled position is left open with no closed trade and no exit in the results - missing
from the number rather than priced badly. §7 and §8 require the forced exit even when quotes are defective.
"""
import pytest

from monday.replay import books as B
from monday.replay import engine as E
from test_replay_13_5_audit import _short_day_with_an_open_position


def _run(bars, day, hist, tape):
    return E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                          books=[B.BookSpec("V0")], fill_model="ask")


def test_an_empty_flatten_minute_still_flattens_the_position():
    day, bars, hist, tape = _short_day_with_an_open_position()
    res = _run(bars, day, hist, tape)
    assert res.flat_i == 199, res.flat_i
    full_flat = [t for t in res.trades if t.get("flatten_at")]
    assert full_flat, "the fixture does not hold an open position at the flatten"
    # the flatten minute now has no bar for any symbol: a missing minute, not a reason to keep shares
    holed = {s: (b[:199] + [None] + b[200:]) for s, b in bars.items()}
    res2 = _run(holed, day, hist, tape)
    assert not res2.accounts["V0"].positions, (
        "a position survived the session because the flatten minute had no bars: %r"
        % (list(res2.accounts["V0"].positions),))
    flats2 = [t for t in res2.trades if t.get("flatten_at")]
    assert flats2, "the flatten minute passed with no exit recorded"
    assert len(flats2) == len(full_flat), (
        "the empty flatten minute dropped %d exit(s) from the results" % (len(full_flat) - len(flats2),))
