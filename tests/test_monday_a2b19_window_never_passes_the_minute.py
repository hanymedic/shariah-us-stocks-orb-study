"""A2B-19: the entry window starts at the broker's acceptance and ends with that minute.

`_watcher_window` is given the broker's acceptance stamp and the cycle's `now`, and it converts both into
the watcher's own clock. It got the start right - the acceptance instant - and then computed the minute's
end from the CYCLE clock: `60 - now.second`. By the time the broker has answered, the cycle can be most of
a minute old. At a cycle time of :01, an acceptance at :53 and a reply at :56, that gave a window ending at
:115: 55 seconds past the end of the minute it belongs to. §6 allows at most ten seconds from acceptance
and never past that boundary.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402

from monday.entrywatch import EntryWatcher                          # noqa: E402
from monday.engine import MondayEngine                              # noqa: E402

EST = timezone(timedelta(hours=-5))
CYCLE = datetime(2026, 12, 14, 10, 5, 1, tzinfo=EST)                # the cycle runs at :01
CYCLE_EPOCH = CYCLE.timestamp()
ACCEPTED = datetime(2026, 12, 14, 10, 5, 53, tzinfo=EST)            # the broker accepts at :53
REPLY_EPOCH = datetime(2026, 12, 14, 10, 5, 56, tzinfo=EST).timestamp()   # and answers at :56


def _engine(tmp_path, reply_epoch):
    cfg = sd.home_config(tmp_path)
    # the engine's clock has moved on to the reply; `now` is the cycle it started from, which is what
    # the defect read the minute's end off
    eng = MondayEngine(str(tmp_path), cfg=cfg,
                       clock=lambda: datetime.fromtimestamp(reply_epoch, EST))
    # the watcher's clock is the one the window is expressed in; it stands where the reply landed
    eng.watcher = EntryWatcher(eng._flat_cfg(), eng.chain.append, clock=lambda: reply_epoch)
    return eng


def test_the_window_ends_at_the_end_of_the_accepted_minute(tmp_path):
    eng = _engine(tmp_path, REPLY_EPOCH)
    start, end = eng._watcher_window(ACCEPTED.isoformat(), CYCLE)
    assert start == REPLY_EPOCH - 3.0, (
        "the window does not start at the broker's acceptance (%r vs %r)" % (start, REPLY_EPOCH - 3.0))
    minute_end = (CYCLE_EPOCH - CYCLE_EPOCH % 60) + 60.0
    assert end == minute_end, (
        "the window was allowed to run to %r, %.0f s past the end of its own minute (%r): §6 never lets "
        "it past that boundary" % (end, end - minute_end, minute_end))
    assert end - start <= 10.0, "the window is %r s long from acceptance" % (end - start,)


def test_a_fast_reply_gets_the_whole_ten_seconds(tmp_path):
    """The guard must not shorten an ordinary window: acceptance and reply inside the same second."""
    fast = datetime(2026, 12, 14, 10, 5, 20, tzinfo=EST).timestamp()
    eng = _engine(tmp_path, fast)
    start, end = eng._watcher_window(datetime(2026, 12, 14, 10, 5, 19, 900000, tzinfo=EST).isoformat(),
                                     CYCLE)
    assert min(10.0, end - start) == 10.0, (start, end)
