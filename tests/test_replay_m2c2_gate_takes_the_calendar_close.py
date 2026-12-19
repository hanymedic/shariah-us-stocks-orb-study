"""M2-C2: the coverage gate takes the calendar's close, as the engine does, whatever the tape holds.

SPEC §11.6 (A2B-49): "When the calendar names the day, the close is the calendar's, whatever the tape
holds. A tape that stops early cannot pull the close or the flatten earlier." The engine was changed to
`min(calendar, 389)`; the gate's `session_bounds` kept the old `min(calendar, last bar, 389)`. On a day
whose bars stop early the gate therefore computed an earlier flatten and an earlier entry deadline than
the run uses, and did not require the quotes the run reads at its own flatten or for the decisions in
the minutes between the two deadlines.

Hand check: a 16:00 session (calendar 389) whose last bar is index 385.
    engine:  close = min(389, 389) = 389, flatten = 389 - 10 = 379, last entry = 379 - 20 = 359
    gate (defect): close = min(389, 385, 389) = 385, flatten = 375, last entry = 355
A half day (calendar 209) whose bars run on to 379 on post-close prints: both give close 209, flatten 199.
A day the calendar does not name: both fall back to the last bar (385 -> flatten 375).
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as E          # noqa: E402
from monday.replay import tape_coverage as TC  # noqa: E402


def _bars(last):
    return {"AAA": [{"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 100}
                    for i in range(last + 1)]}


def test_a_tape_that_stops_early_does_not_move_the_flatten():
    assert TC.session_bounds(_bars(385), 389) == (389, 379)


def test_the_gate_and_the_engine_agree_on_the_flatten():
    day = _bars(385)
    res = E.simulate_day("2024-03-04", day, {}, tape={}, books=[], session_end_i=389)
    assert TC.session_bounds(day, 389)[1] == res.flat_i == 379


def test_a_half_day_and_an_unnamed_day_are_unchanged():
    assert TC.session_bounds(_bars(379), 209) == (209, 199)
    assert TC.session_bounds(_bars(385), None) == (385, 375)
