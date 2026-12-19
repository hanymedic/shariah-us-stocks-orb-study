"""EA-18: the watcher crashed on an unconfirmed cancel, and the minute landed on the wrong record.

`returned_at = round(s["t"] - cancel_t, 2)` ran for any post-window sample at or below the limit, but
`cancel_t` is set only when the cancel returned 200/204/207. A refused cancel left it None and the
subtraction raised TypeError inside the watcher thread: no entry_window record, the order never left
`self.live`, quotes stayed subscribed for the session.

And the engine wrote `minute` onto `self.watcher.records[-1]` immediately after `watch()`, which only
starts a thread - so the minute landed on the previous order's record.
"""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import entrywatch                                    # noqa: E402

CFG = {"entry_window_sec": 0.2, "entry_post_window_sec": 0.2, "entry_sample_sec": 0.01}


class _Market:
    def __init__(self, snaps=None):
        self.snaps = snaps or {}

    def snapshot(self, sym):
        return dict(self.snaps.get(sym) or {})


def _recs():
    out = []
    return out, (lambda n, r: out.append(r))


def test_a_refused_cancel_does_not_crash_the_watcher():
    recs, log = _recs()
    w = entrywatch.EntryWatcher(dict(CFG), log)
    rec = w._run("o1", "AAA", 100.0, 100.0, status=lambda oid: {"status": "open"},
                 cancel=lambda oid: (422, {"error": "not cancelable"}),
                 # the ask comes back BELOW the limit after the cancel: that is the branch that
                 # subtracted from the confirmed-cancel clock and raised when there was none
                 market=_Market({"AAA": {"ask": 99.5}}), accepted_at=0.0, sent_at=0.0, minute="09:41")
    assert rec is not None
    assert rec["cancel_confirmed"] is False, rec
    # the ask did come back below the limit after the cancel; the record says so, and the point of
    # this test is that recording it no longer needs a clock that may not exist
    assert rec["mechanism"]["returned_to_limit"] is True, rec["mechanism"]
    assert rec["mechanism"]["returned_at_seconds"] is not None
    assert recs and recs[0]["kind"] == "entry_window"
    assert w.symbols() == set(), "the order stayed subscribed after the window ended"


def test_the_minute_belongs_to_the_order_that_was_watched():
    recs, log = _recs()
    w = entrywatch.EntryWatcher(dict(CFG), log)
    gate = threading.Event()
    w.watch("o1", "AAA", 100.0, 100.0,
            status=lambda oid: (gate.wait(5), {"status": "open"})[1],
            cancel=lambda oid: (204, {}), market=_Market({"AAA": {"ask": 100.5}}),
            minute="09:41")
    gate.set()
    w.join(5)
    assert recs, "no record was written"
    assert recs[0]["minute"] == "09:41", recs[0]["minute"]
