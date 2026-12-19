"""W4: a name with no completed bar and no last trade has no low, and a missing low triggers nothing.

SPEC v10 §7.6: a stop triggers when a TRADE prints at or below it; a bid or an ask on its own triggers
nothing. The live books read the low as the bar's low or else the last trade, and the last trade was
`float(snap.get("last") or 0)`: with neither, the low read 0.0, under every stop, so a book holding a
name with only a quote booked a stop that no trade ever printed. The paired ledger's one-share B branch
compared the same fallback unguarded: 0.0 fired its stop, and None raised.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.books import VirtualBook                             # noqa: E402
from monday.chain import Chain                                   # noqa: E402
from monday.ledger import PairedLedger                           # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "max_quote_age_sec": 5, "max_spread_pct": 0.30}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


class QuoteOnly:
    """A name with a live quote, no completed bar and no last trade."""

    def snapshot(self, sym):
        return {"bid": 100.0, "ask": 100.02, "last": None, "quote_ts": at("11:00", -1).isoformat()}


def test_a_book_holding_a_name_with_no_bar_and_no_trade_is_not_stopped():
    book = VirtualBook("V0", {"stop": "pct", "target": True}, CFG, lambda *a: None)
    book.start_session(at="09:30")
    book.positions["AAA"] = {"symbol": "AAA", "qty": 100, "entry": 100.0, "stop": 99.35,
                             "target": 101.3, "last": 100.0, "t_in": "10:00", "entry_bar_t": "x",
                             "profit_floor": None, "giveback_pct": None, "floor_order_price": None,
                             "high_water": 100.0, "entry_slip": 0.0, "entry_commission": 0.0}
    book.cash -= 10000.0
    book.mark()
    book.on_minute(at("11:00"), [], QuoteOnly())
    assert "AAA" in book.positions, "no trade printed, yet the book booked %r" % (book.closed,)


def test_the_paired_ledgers_one_share_b_is_not_stopped_by_a_missing_low(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    led = PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)
    led.register("AAA", 100.0, 1, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    for last in (None, 0.0):
        led.observe("AAA", "10:30", 100.0, last, None, None)
    rec = list(led.open.values())[0]
    assert rec["b"]["second_open"] and not rec["b"]["exits"], rec["b"]
    assert rec["a"]["open"]
