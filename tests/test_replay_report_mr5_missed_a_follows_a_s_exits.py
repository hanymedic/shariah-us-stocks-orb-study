"""MR5: a missed position under A's exits is priced by A's own exit rule (§6.4, §7.7, §9.1, §11.4).

§9.1: the missed position "follows A's and B's exits". B's side already runs the account's own
function (books.b_exits_for_bar). A's side was a second, reduced rule: levels not rounded to the cent
by the shared half-up function (§6.4), a stop that always filled at its level even when the bar
opened below it (§7.7: at the open on a gap), and a minute spanning both levels always read stop-first
even when the bar's open settles the order (§11.4, EA-22). Each of those differs from what the books
and the missed B side do, and the gap case flatters the missed book.

Hand checks (missed position opened at the first ask after the cancel; minute 11 is its fill bar):
1. Entry 33.37: stop 33.37 x 0.9935 = 33.153095 -> 33.15; target 33.37 x 1.013 = 33.80381 -> 33.80.
   Minute 12 trades down to 33.152 and closes 33.20; the cent stop 33.15 is not reached, so the
   position is flat at that close: (33.20 / 33.37 - 1) x 100 = -0.50944%. (The unrounded stop
   33.153095 booked -0.65%.)
2. Entry 100.00, stop 99.35: minute 12 opens 99.00 through the stop; a stop is a market sell and
   fills at the open: (99.00 / 100.00 - 1) x 100 = -1.00%. (The level gave -0.65%.)
3. Entry 100.00, target 101.30: minute 12 opens 101.40 (1¢ through the target and more), trades down
   to 99.30. The open settles the order - the target traded first: +1.30%, not ambiguous. (Read
   stop-first it gave -0.65%.)
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import missed as M  # noqa: E402


def _bars(fill_bar, bar12):
    return [None] * 11 + [dict(fill_bar, i=11, v=1000), dict(bar12, i=12, v=1000)]


def test_the_levels_are_the_shared_half_up_cents():
    bars = _bars({"o": 33.40, "h": 33.45, "l": 33.30, "c": 33.40},
                 {"o": 33.30, "h": 33.35, "l": 33.152, "c": 33.20})
    pct, kind = M.track_a(33.37, bars, 11)
    assert kind == "time"
    assert pct == pytest.approx(-0.50944, abs=1e-4)


def test_a_stop_on_a_gap_fills_at_the_open():
    bars = _bars({"o": 100.10, "h": 100.20, "l": 100.00, "c": 100.10},
                 {"o": 99.00, "h": 99.10, "l": 98.90, "c": 99.05})
    pct, kind = M.track_a(100.00, bars, 11)
    assert kind == "stop"
    assert pct == pytest.approx(-1.00)


def test_the_open_settles_a_minute_that_spans_both_levels():
    bars = _bars({"o": 100.10, "h": 100.20, "l": 100.00, "c": 100.10},
                 {"o": 101.40, "h": 101.50, "l": 99.30, "c": 99.50})
    pct, kind, amb = M.track_a_ambiguous(100.00, bars, 11)
    assert kind == "target"
    assert pct == pytest.approx(1.30)
    assert amb is False
