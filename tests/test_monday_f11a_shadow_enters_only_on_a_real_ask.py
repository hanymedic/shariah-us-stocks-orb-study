"""F11a: the shadow book enters only on a real ask (SPEC v10 §3.4, commit 62f2beb).

`signals.quote_prices` returns `ask or last`, so before 62f2beb a snapshot that carried no ask at all
passed the shadow book's `if not ask` guard with the last trade standing in for the ask, and the
shadow trade was opened and priced off that print. No test drove that case: with shadow.py and
marketdata.py put back to their pre-62f2beb text every shadow test still passed. These do not.

They drive `ShadowBook.cycle` with the engine's own `quote_prices`, a ready shadow signal that would
win a free slot, and a snapshot whose ask is missing (or zero) while the last trade is there.
"""
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import shadow as shadowbook   # noqa: E402
from monday import signals               # noqa: E402

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                          # pragma: no cover
    from datetime import timezone
    ET = timezone.utc

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30,
       "max_spread_pct": 0.30, "start_capital": 100000.0}
NOW = datetime(2026, 12, 14, 9, 45, tzinfo=ET)
SYM = "WIDE"


def _stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def _cycle(snap):
    rows = []
    book = shadowbook.ShadowBook({SYM: 150}, CFG, lambda name, rec: rows.append((name, rec)) or rec,
                                 signals.quote_prices, _stamp)
    st = {}
    sig = {"ready": True, "stock_gain": 1.2, "qqq_gain": 0.2, "cond": {"c1": True}}
    out = book.cycle(NOW, st, {SYM: sig}, {SYM: snap}, real_candidates=[], taken=[],
                     slots_free_before=1, force_flat=False)
    return book, st, out, rows


def _assert_refused(snap):
    book, st, out, rows = _cycle(snap)
    assert book.open_trades(st) == [], "a shadow trade was opened with no ask: %r" % book.open_trades(st)
    assert not [r for _, r in rows if r.get("kind") == "shadow_entry"], rows
    refused = [r for _, r in rows if r.get("kind") == "shadow_entry_refused"]
    assert len(refused) == 1, rows
    r = refused[0]
    assert r["reason"] == "no_ask" and r["symbol"] == SYM, r
    assert r["last"] == float(snap["last"]), r
    assert r["quote_ts"] == snap.get("quote_ts"), r
    # the signal is still on record, and says why it did not become a trade
    assert [x.get("outcome") for x in out] == ["not taken: no ask to enter on"], out


def test_a_snapshot_with_no_ask_is_refused_not_priced_off_the_last_trade():
    _assert_refused({"bid": 49.95, "last": 50.0, "quote_ts": NOW.isoformat()})


def test_a_zero_ask_is_no_ask():
    _assert_refused({"ask": 0, "bid": 49.95, "last": 50.0, "quote_ts": NOW.isoformat()})


def test_a_real_ask_still_opens_at_the_ask():
    book, st, out, rows = _cycle({"ask": 50.10, "bid": 50.05, "last": 50.0, "quote_ts": NOW.isoformat()})
    trades = book.open_trades(st)
    assert len(trades) == 1 and trades[0]["entry"] == 50.10, trades
    assert not [r for _, r in rows if r.get("kind") == "shadow_entry_refused"], rows
