"""GR-14: one lock in the market object, because two threads write to it.

`on_trade` and `on_quote` run on the stream thread; `seal_all`, `bars_for` and `snapshot` run on the
engine thread. With no lock, a trade can update a bucket `seal_all` has just removed - the trade is
lost, or one minute ends up with two buckets - and a reader can see half an update. The test holds
the lock and proves the stream's own entry points wait for it, which is the property the fix adds and
the only one a test can check without racing.
"""
import os
import sys
import threading
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import marketdata                                      # noqa: E402

EST = fakes.EST
DAY = "2026-12-14"


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("%sT%s:%02d" % (DAY, hhmm, int(sec))).replace(tzinfo=EST)


def market():
    return marketdata.LiveMarket(["AAA"], now_fn=lambda: at("09:35"))


def test_a_trade_waits_for_the_lock_the_engine_thread_holds():
    m = market()
    assert isinstance(m._lock, type(threading.RLock())), "the market object has no lock"
    applied = threading.Event()
    m._lock.acquire()
    try:
        th = threading.Thread(target=lambda: (m.on_trade("AAA", 100.0, 10, at("09:34", 1.0)),
                                              applied.set()))
        th.start()
        assert not applied.wait(0.2), "on_trade did not wait for the lock"
        assert not m.bucket.get("AAA"), "the trade was applied while the lock was held"
    finally:
        m._lock.release()
    assert applied.wait(2.0), "on_trade never ran after the lock was released"
    th.join(2.0)
    assert m.bucket["AAA"]["v"] == 10


def test_sealing_and_reading_wait_for_the_same_lock():
    """`seal_all` and `bars_for` take the same lock as the stream's entry points."""
    m = market()
    m.on_trade("AAA", 100.0, 10, at("09:34", 1.0))
    done = {}

    def seal():
        m.seal_all(at("09:35", 1))
        done["seal_all"] = True

    def read():
        done["bars_for"] = m.bars_for("AAA")
        done["snapshot"] = m.snapshot("AAA")

    m._lock.acquire()
    try:
        threads = [threading.Thread(target=seal), threading.Thread(target=read)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(0.2)
        assert not done, "a reader or the sealer ran while the lock was held: %r" % (done,)
    finally:
        m._lock.release()
    for th in threads:
        th.join(2.0)
    assert set(done) == {"seal_all", "bars_for", "snapshot"}, done
    assert len(m.bars_for("AAA")) == 1, "the minute was not sealed once the lock was free"
