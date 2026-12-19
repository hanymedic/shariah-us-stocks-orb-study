"""L33: `late_open_minute` reads the row's own minute, and the two trees agree on the same bars.

The replay's function returned the enumerate index - the position in the list - which is exactly the
reading `signals.session_open` refuses and the spec forbids. A minute-indexed store pads the front of
the day with None, so the position and the minute are different numbers; where they differ the record
said the open was later or earlier than it was.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from monday import signals                                   # noqa: E402
from monday.replay.engine import late_open_minute             # noqa: E402


def bar(i, t, o=100.0):
    return {"i": i, "t": t, "o": o, "h": o, "l": o, "c": o, "v": 1000, "vw": o}


def test_the_row_minute_decides_not_the_position_in_the_list():
    # a day built from the bars that traded: the first one is 09:33, so it sits at position 0 and its
    # own minute is 3. The position says "exact open"; the row says three minutes late.
    bars = [bar(3, "2026-12-14T09:33:00-05:00"),
            bar(4, "2026-12-14T09:34:00-05:00")]
    assert late_open_minute(bars) == 3
    # and the 09:30 candle at position 0 with an index of 0 is an exact open
    assert late_open_minute([bar(0, "2026-12-14T09:30:00-05:00")]) is None


def test_the_two_readers_agree_on_the_same_bars():
    for rows in (
            [bar(0, "2026-12-14T09:30:00-05:00"), bar(1, "2026-12-14T09:31:00-05:00")],
            [None, None, bar(2, "2026-12-14T09:32:00-05:00"), bar(3, "2026-12-14T09:33:00-05:00")],
            [None, bar(1, "2026-12-14T09:31:00-05:00")],
            [bar(3, "2026-12-14T09:33:00-05:00"), bar(4, "2026-12-14T09:34:00-05:00")],
    ):
        live = signals.session_open([b for b in rows if b])[1]
        assert late_open_minute(rows) == live, rows
