"""N1: the V6 trail's trigger and its high-water mark read trade prints only, never the bid.

SPEC v10 §7.6: a stop, a floor or a trail is triggered by a TRADE print; a bid or an ask on its own
triggers nothing, and a missing print is no trigger (W4). The high-water mark the trail is measured
from is a print too. The live books fell back from the last trade to the bid for both, so a V6 name
with only a quote raised its high-water mark on a bid and was trailed out on a bid.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.books import VirtualBook                             # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "max_quote_age_sec": 5, "max_spread_pct": 0.30}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


class QuoteOnly:
    """A name with a valid live quote, no completed bar and no last trade."""

    def __init__(self, bid):
        self.bid = bid

    def snapshot(self, sym):
        return {"bid": self.bid, "ask": round(self.bid + 0.02, 2), "last": None,
                "quote_ts": at("11:00", -1).isoformat()}


def v6_book(high_water, floor_order_price=None):
    book = VirtualBook("V6a", {"stop": "pct", "target": False}, CFG, lambda *a: None)
    book.start_session(at="09:30")
    book.positions["AAA"] = {"symbol": "AAA", "qty": 100, "entry": 100.0, "stop": 99.35,
                             "target": None, "last": 100.0, "t_in": "10:00", "entry_bar_t": "x",
                             "profit_floor": 101.3, "giveback_pct": 40.0,
                             "floor_order_price": floor_order_price,
                             "high_water": high_water, "entry_slip": 0.0, "entry_commission": 0.0}
    book.cash -= 10000.0
    book.mark()
    return book


def test_a_bid_does_not_raise_the_high_water_mark():
    book = v6_book(100.0)
    book.on_minute(at("11:00"), [], QuoteOnly(102.5))
    p = book.positions["AAA"]
    assert float(p["high_water"]) == 100.0, p
    assert p.get("floor_order_price") is None, p


def test_a_bid_under_the_trail_does_not_trail_the_position_out():
    book = v6_book(102.0)
    book.on_minute(at("11:00"), [], QuoteOnly(101.0))
    assert "AAA" in book.positions, "no trade printed, yet the book booked %r" % (book.closed,)
