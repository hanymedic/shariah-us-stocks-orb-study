"""The ten-second entry window: what the quote did while the order rested, and after the cancel."""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from monday.entrywatch import EntryWatcher


class MovingMarket:
    """Ask walks up while the order rests, then comes back to the limit after the cancel."""

    def __init__(self, asks, lasts):
        self.asks, self.lasts = list(asks), list(lasts)
        self.i = 0

    def snapshot(self, sym):
        i = min(self.i, len(self.asks) - 1)
        self.i += 1
        return {"ask": self.asks[i], "last": self.lasts[i], "bid": self.asks[i] - 0.02}


class Orders:
    def __init__(self, status="accepted"):
        self.status = status
        self.cancelled = []

    def status_of(self, oid):
        return {"id": oid, "status": self.status}

    def cancel(self, oid):
        self.cancelled.append(oid)
        return 200, {"id": oid, "status": "canceled"}


def test_an_order_rests_records_the_quote_and_is_cancelled_at_the_deadline():
    cfg = {"entry_window_sec": 0.15, "entry_post_window_sec": 0.15, "entry_sample_sec": 0.02}
    rows = []
    w = EntryWatcher(cfg, lambda name, rec: rows.append((name, rec)))
    market = MovingMarket(asks=[100.05, 100.10, 100.15, 100.02, 100.00, 100.01],
                          lasts=[100.00, 100.01, 100.02, 100.02, 100.01, 100.00])
    orders = Orders()
    w.watch("ord-1", "AAA", 100.02, 100.01, orders.status_of, orders.cancel, market)
    w.join(3.0)
    rec = [r for n, r in rows if r.get("kind") == "entry_window"][0]
    m = rec["mechanism"]
    assert orders.cancelled == ["ord-1"]
    assert m["filled"] is False and rec["cancel_time"] is not None
    assert m["ask_high"] >= 100.10 and m["ask_low"] <= 100.05
    assert m["quote_updates"] >= 1
    assert m["last_high"] is not None and m["last_low"] is not None
    assert m["returned_to_limit"] is True and m["returned_at_seconds"] is not None
    assert rec["mechanism_classification"] in ("cancel_too_early", "both")
    assert "not from this record" in rec["verdict"]
    assert len(rec["samples"]) >= 2 and len(rec["after_cancel_samples"]) >= 1


def test_a_widening_spread_is_not_read_as_a_stock_running():
    cfg = {"entry_window_sec": 0.1, "entry_post_window_sec": 0.05, "entry_sample_sec": 0.02}
    rows = []
    w = EntryWatcher(cfg, lambda name, rec: rows.append((name, rec)))
    market = MovingMarket(asks=[100.05, 100.20, 100.30, 100.30], lasts=[100.04, 100.04, 100.04, 100.04])
    orders = Orders()
    w.watch("ord-2", "AAA", 100.02, 100.04, orders.status_of, orders.cancel, market)
    w.join(3.0)
    m = [r for n, r in rows if r.get("kind") == "entry_window"][0]["mechanism"]
    assert m["spread_widening_suspected"] is True


def test_a_fill_inside_the_window_is_recorded_as_filled():
    cfg = {"entry_window_sec": 0.1, "entry_post_window_sec": 0.05, "entry_sample_sec": 0.02}
    rows = []
    w = EntryWatcher(cfg, lambda name, rec: rows.append((name, rec)))
    market = MovingMarket(asks=[100.01] * 5, lasts=[100.0] * 5)
    orders = Orders(status="filled")
    w.watch("ord-3", "AAA", 100.02, 100.01, orders.status_of, orders.cancel, market)
    w.join(3.0)
    rec = [r for n, r in rows if r.get("kind") == "entry_window"][0]
    assert rec["mechanism"]["filled"] is True and rec["mechanism_classification"] == "filled_within_window"
    assert orders.cancelled == []


def test_ticks_are_recorded_only_for_symbols_with_a_window():
    from monday.marketdata import LiveMarket
    from datetime import datetime, timezone
    m = LiveMarket(["AAA", "BBB"])
    t = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
    m.now_fn = lambda: t
    m.start_tick_record("AAA", t.timestamp() + 60)
    m.on_quote("AAA", 99.99, 100.01, t)
    m.on_trade("AAA", 100.0, 5, t)
    m.on_quote("BBB", 49.99, 50.01, t)
    buf = m.drain_ticks()
    assert set(buf) == {"AAA"}
    assert len(buf["AAA"]["quotes"]) == 1 and len(buf["AAA"]["trades"]) == 1


def test_the_window_is_counted_from_the_brokers_acceptance_not_the_send():
    cfg = {"entry_window_sec": 0.2, "entry_post_window_sec": 0.05, "entry_sample_sec": 0.02}
    rows = []
    clock = {"t": 1000.0}
    w = EntryWatcher(cfg, lambda name, rec: rows.append((name, rec)), sleep=lambda s: clock.update(t=clock["t"] + s),
                     clock=lambda: clock["t"])
    market = MovingMarket(asks=[100.05] * 20, lasts=[100.0] * 20)
    orders = Orders()
    # the broker accepted 3 s ago: the window still starts there, and ends 0.2 s from now
    w.watch("o1", "AAA", 100.06, 100.05, orders.status_of, orders.cancel, market,
            accepted_at=clock["t"] - 3.0, minute_end=clock["t"] + 30.0)
    w.join(2.0)
    rec = [r for _n, r in rows if r.get("kind") == "entry_window"][0]
    assert rec["window_from"] == "broker acceptance"
    assert rec["accepted_time"] == pytest.approx(997.0), "the window is anchored on the acceptance"
    assert rec["send_time"] == pytest.approx(1000.0), "the send is still recorded as the send"
    assert orders.cancelled == ["o1"]


def test_the_window_never_runs_past_the_end_of_its_own_minute():
    cfg = {"entry_window_sec": 10.0, "entry_post_window_sec": 0.05, "entry_sample_sec": 0.05}
    rows = []
    clock = {"t": 2000.0}
    w = EntryWatcher(cfg, lambda name, rec: rows.append((name, rec)), sleep=lambda s: clock.update(t=clock["t"] + s),
                     clock=lambda: clock["t"])
    market = MovingMarket(asks=[100.05] * 200, lasts=[100.0] * 200)
    orders = Orders()
    # accepted with 1.5 s left in the minute: the order lives 1.5 s, not 10
    w.watch("o2", "AAA", 100.06, 100.05, orders.status_of, orders.cancel, market,
            accepted_at=clock["t"], minute_end=clock["t"] + 1.5)
    w.join(3.0)
    rec = [r for _n, r in rows if r.get("kind") == "entry_window"][0]
    assert rec["window_seconds"] == pytest.approx(1.5, abs=0.01)
    assert rec["cancel_time"] - rec["accepted_time"] <= 1.6
