"""R7: the last entry is twenty minutes before the SALE, on every session.

The owner's decision, 13 Dec: "the last entry is twenty minutes before the sale on every session." On a
normal day that is 15:30 for a 15:50 flatten; on a 13:00 session, 12:30 for a 12:50 flatten. The deadline
is therefore derived from the session's own close - `flat_i - ENTRY_RUNWAY_MIN` - and not from a second
constant or an `if half_day` branch, so a session whose close nobody has listed still lands twenty
minutes before its own sale.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_replay_13_5_audit as audit          # noqa: E402  (its short-day fixture)
from monday.replay import books as B            # noqa: E402
from monday.replay import candidates as cand    # noqa: E402
from monday.replay import engine as E           # noqa: E402
from monday.replay import signals as sig        # noqa: E402

DAY = "2025-11-28"


def _run(n_bars, breakout):
    day, bars, hist, tape = audit._short_day_with_an_open_position(DAY, n_bars=n_bars, breakout=breakout)
    return E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                          books=[B.BookSpec("V0")], fill_model="ask")


def test_the_deadline_is_derived_from_the_session_own_close():
    # a normal session: close 389, flatten 379, last entry 359 = 15:30
    assert sig.entry_last_i(sig.FLAT_I) == 359
    assert cand.hhmm(sig.entry_last_i(sig.FLAT_I)) == "15:30"
    # a 13:00 session: close 209, flatten 199, last entry 179 = 12:30
    assert sig.entry_last_i(199) == 179
    assert cand.hhmm(sig.entry_last_i(199)) == "12:30"


@pytest.mark.parametrize("breakout,expect_entry,minute", [(184, False, "12:35"), (174, True, "12:25")])
def test_a_short_day_decides_its_last_entry_twenty_minutes_before_the_sale(breakout, expect_entry, minute):
    assert cand.hhmm(breakout) == minute
    res = _run(210, breakout)
    filled = [e for e in res.entries if e.get("filled")]
    assert bool(filled) is expect_entry, (
        "a candidate at %s %s" % (minute, "was taken" if filled else "was not taken"))


@pytest.mark.parametrize("breakout,expect_entry,minute", [(364, False, "15:35"), (354, True, "15:25")])
def test_a_normal_day_keeps_the_same_runway(breakout, expect_entry, minute):
    assert cand.hhmm(breakout) == minute
    res = _run(390, breakout)
    filled = [e for e in res.entries if e.get("filled")]
    assert bool(filled) is expect_entry, (
        "a candidate at %s %s" % (minute, "was taken" if filled else "was not taken"))
