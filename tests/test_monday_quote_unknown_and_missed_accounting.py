"""Four ways the same mistake got into the numbers: silence read as evidence.

1. `entrywatch` scored a window with no asks at all as "the ask never came near", so a quote outage
   was classified `limit_too_tight` - and the missed book's grouping then turned that into the
   report's advice to widen the entry offset. A broken feed could talk him into changing a rule.
2. `MissedBook` dropped a missed trade in three places without a record, and the summary reported
   `count` as the missed trades: a minute of missing quotes shrank the denominator and raised every
   would_have_filled / of ratio. Now every drop is recorded, and one line reconciles priced plus
   dropped against the cancelled-unfilled `entry_window` records.
3. `symbols()` derived quote interest from `self.records`, which is only appended when the window is
   over, so a watcher actually resting an order contributed nothing.
4. The cancel was fire-and-forget: its answer was dropped and `cancel_time` was set regardless, so an
   unconfirmed cancel was recorded as a confirmed one.
"""
import os
import sys
import threading
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import books, entrywatch, marketdata, signals            # noqa: E402

CFG = {"entry_window_sec": 2, "entry_post_window_sec": 0, "entry_sample_sec": 0.01,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0}


def _watcher(recs=None):
    return entrywatch.EntryWatcher(dict(CFG), lambda name, rec: (recs or []).append(rec))


class _Market:
    def __init__(self, snaps=None):
        self.snaps = snaps or {}

    def snapshot(self, sym):
        return dict(self.snaps.get(sym) or {})


def test_a_quote_outage_is_quote_unknown_not_a_tight_limit():
    """Every snapshot empty for the whole window: that is an outage, not the ask staying away."""
    rec = _watcher()._run("o1", "AAA", 100.0, 100.0,
                          status=lambda oid: {"status": "open"},
                          cancel=lambda oid: (204, {}),
                          market=_Market(), accepted_at=0.0, sent_at=0.0)
    mech = rec["mechanism"]
    assert mech["quote_unknown"] is True, mech
    assert mech["ask_never_approached"] is False, mech
    assert rec["mechanism_classification"] == "quote_unknown", rec["mechanism_classification"]
    assert rec["mechanism_classification"] != "limit_too_tight"


def test_the_watcher_reports_the_names_it_is_working():
    gate = threading.Event()
    w = _watcher()
    w.cfg["entry_window_sec"] = 0.3
    th = w.watch("o2", "BBB", 50.0, 50.0, status=lambda oid: (gate.wait(5), {"status": "open"})[1],
                 cancel=lambda oid: (204, {}), market=_Market())
    try:
        assert w.symbols() == {"BBB"}, w.symbols()
    finally:
        gate.set()
        th.join(5)
    assert w.symbols() == set(), w.symbols()


def test_an_unconfirmed_cancel_is_not_recorded_as_confirmed():
    rec = _watcher()._run("o3", "AAA", 100.0, 100.0,
                          status=lambda oid: {"status": "open"},
                          cancel=lambda oid: (422, {"error": "order is not cancelable"}),
                          market=_Market({"AAA": {"ask": 100.5}}), accepted_at=0.0, sent_at=0.0)
    assert rec["cancel_confirmed"] is False, rec
    assert rec["cancel_time"] is None, rec
    assert rec["cancel_http"] == 422, rec
    assert rec["cancel_requested_at"] is not None, rec


def _window(order_id="o1", **mech):
    m = {"filled": False, "cancel_time": 5.0, "mechanism": dict({"filled": False}, **mech)}
    return {order_id: m}


def test_a_window_with_no_asks_is_not_grouped_into_a_lever():
    book = books.MissedBook(dict(CFG), lambda n, r: None)
    book.register({"symbol": "AAA", "order_id": "o1", "qty": 100, "decision_ask": 100.0},
                  datetime(2026, 12, 14, 9, 41, tzinfo=timezone.utc),
                  _Market({"AAA": {"ask": 101.0}}),
                  _window(quote_unknown=True, ask_never_approached=False))
    pos = book.positions.get("AAA") or {}
    assert pos.get("group") == "quote_unknown", pos.get("group")
    groups = {g["group"]: g for g in book.summary()["groups"]} if isinstance(book.summary()["groups"], list) else book.summary()["groups"]
    ran = groups.get("ran") or {}
    assert not (ran.get("lever") or "").startswith("widen the entry offset"), groups


def test_a_missed_trade_that_cannot_be_priced_is_recorded():
    book = books.MissedBook(dict(CFG), lambda n, r: None)
    now = datetime(2026, 12, 14, 9, 41, tzinfo=timezone.utc)
    book.register({"symbol": "AAA", "order_id": "o1", "qty": 100, "decision_ask": 100.0}, now,
                  _Market(), _window(ask_high=100.5))
    assert [d["reason"] for d in book.dropped] == ["no_price"], book.dropped
    doc = book.summary()
    assert doc["count"] == 0 and doc["dropped"] == 1 and doc["population"] == 1, doc


def test_the_reconcile_line_accounts_for_every_cancelled_window():
    ok = books.reconcile_missed(3, [{"reason": "no_price"}], ["a", "b", "c", "d"])
    assert ok["ok"] is True and ok["unaccounted"] == 0, ok
    assert "4 cancelled-unfilled" in ok["detail"], ok
    bad = books.reconcile_missed(2, [], ["a", "b", "c", "d"])
    assert bad["ok"] is False and bad["unaccounted"] == 2, bad
    assert "2 MISSING" in bad["detail"], bad


def test_a_quote_with_no_timestamp_is_not_live():
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    assert signals.quote_check({"bid": 100.0, "ask": 100.02}, CFG, now)[2] == "quote_stale"
    assert signals.quote_check({"bid": 100.0, "ask": 100.02, "quote_ts": "not-a-time"}, CFG, now)[2] == "quote_stale"
    assert signals.quote_check({"bid": 100.0, "ask": 100.02,
                                "quote_ts": "2026-12-14T09:50:00Z"}, CFG, now)[2] == "quote_stale"


def test_quote_for_refuses_a_quote_with_no_timestamp():
    m = marketdata.LiveMarket(["AAA"])
    m.quote["AAA"] = {"bid": 100.0, "ask": 100.02}
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    try:
        m.quote_for("AAA", now=now)
    except marketdata.QuoteUnavailable as e:
        assert "stale" in str(e) or "timestamp" in str(e), str(e)
    else:
        raise AssertionError("a quote with no timestamp was accepted as live")
