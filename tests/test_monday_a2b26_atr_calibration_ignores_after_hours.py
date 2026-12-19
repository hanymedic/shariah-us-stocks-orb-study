"""A2B-26: after-hours rows must not move the previous-close ATR calibration.

SPEC v06 §8 puts the measurement "at the previous session's close". `atr_window` grouped history by
date and handed every row of the day to `five_minute_bars`, so a feed that carries 16:00-16:59 rows put
post-close prices into the 14 five-minute bars and k moved: the auditor's reproduction went from 0.325
to 0.073387 for the same regular session. k is one number for the whole pool, so that moves every V2 and
V4 stop width - and the replay calls this same function (monday/replay/cli.py:256), which is why it is
a five-year-number finding and not a live-only one.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import signals                                        # noqa: E402

EST = None


def _bar(day, hhmm, close):
    return {"t": "%sT%s:00-05:00" % (day, hhmm), "o": close, "h": close + 0.05,
            "l": close - 0.05, "c": close, "v": 1000.0}


def _session(day, start=100.0, step=0.02, minutes=390):
    """One regular session of one-minute bars, 09:30 to 15:59."""
    rows = []
    t = datetime(2026, 1, 1, 9, 30)
    for i in range(minutes):
        rows.append(_bar(day, t.strftime("%H:%M"), round(start + step * i, 2)))
        t = t + timedelta(minutes=1)
    return rows


def _history(days=15, after_hours=False):
    rows = []
    for i in range(days):
        day = "2026-11-%02d" % (i + 1)
        rows.extend(_session(day, start=100.0 + i))
        if after_hours and i == days - 1:
            # the same day, extended hours: 16:00 to 16:59, moving the other way
            t = datetime(2026, 1, 1, 16, 0)
            for _ in range(60):
                rows.append(_bar(day, t.strftime("%H:%M"), 60.0))
                t = t + timedelta(minutes=1)
    return rows


def test_after_hours_rows_do_not_move_k():
    regular = signals.calibrate_atr({"AAA": _history(after_hours=False)}, atr_bars=14, sessions=14)
    extended = signals.calibrate_atr({"AAA": _history(after_hours=True)}, atr_bars=14, sessions=14)
    assert regular["k"] is not None, regular
    assert extended["k"] == pytest.approx(regular["k"]), (
        "16:00-16:59 rows moved k from %r to %r: §8 measures at the previous close"
        % (regular["k"], extended["k"]))


def test_the_window_ends_at_the_regular_close():
    rows = _history(days=15, after_hours=True)
    fives = signals.atr_window(rows, 14, 14)
    last = signals.bar_dt(fives[-1])
    assert last.strftime("%H:%M") <= "15:59", (
        "the calibration window ends at %s, which is after the regular close" % last.strftime("%H:%M"))
