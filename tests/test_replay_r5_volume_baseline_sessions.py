"""R5: the volume baseline is over 20 sessions, and a session with no bar in the minute counts zero.

Both trees took the days that had a bar in the minute and divided by how many there were, so a name that
traded at 11:03 in 15 of the last 20 sessions was measured against 15 sessions' volume: its baseline came
out a third too high and condition 5 passed too easily. The rule is the same minute's average over the
prior 20 sessions, and a session that did not trade in that minute contributed zero volume to it.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import signals as live            # noqa: E402
from monday.replay import signals as rsig     # noqa: E402

MINUTE = 93          # 11:03
SESSIONS = 20


def _day(i, traded):
    """One session's minute-indexed bars: the 11:03 bar present only when it traded."""
    bars = [None] * (MINUTE + 1)
    bars[MINUTE] = {"i": MINUTE, "t": "2025-01-01T11:03:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1,
                    "v": 1000.0} if traded else None
    return bars


def test_a_minute_that_traded_in_15_of_20_sessions_is_divided_by_20():
    days = ["2025-01-%02d" % (d + 1) for d in range(SESSIONS)]
    history_rows = [(d, _day(i, i < 15)) for i, d in enumerate(days)]
    # the replay's reader
    replay = rsig.volume_baseline({"AAA": history_rows}, "AAA", MINUTE, SESSIONS)
    assert replay == 15 * 1000.0 / 20.0, replay

    # the live reader, from the same sessions as flat rows
    flat = []
    for d, bars in history_rows:
        b = bars[MINUTE]
        if b is not None:
            flat.append({"t": d + "T11:03:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1000.0})
        else:
            # a session that traded earlier in the day but not in this minute
            flat.append({"t": d + "T09:31:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 500.0})
    live_base = live.build_vol_baseline({"AAA": flat}, sessions=SESSIONS)
    assert live_base["AAA"]["11:03"] == replay, (live_base["AAA"]["11:03"], replay)


def test_fewer_than_twenty_sessions_has_no_baseline():
    days = ["2025-01-%02d" % (d + 1) for d in range(19)]
    history_rows = [(d, _day(i, True)) for i, d in enumerate(days)]
    assert rsig.volume_baseline({"AAA": history_rows}, "AAA", MINUTE, SESSIONS) is None
    flat = [{"t": d + "T11:03:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1000.0} for d in days]
    assert "11:03" not in live.build_vol_baseline({"AAA": flat}, sessions=SESSIONS)["AAA"]
