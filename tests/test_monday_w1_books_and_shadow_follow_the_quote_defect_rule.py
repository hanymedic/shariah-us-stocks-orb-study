"""W1: the live virtual books and the shadow book treat a wide spread as SPEC v10 §7.12 does.

§7.12: a quote is defective when it is missing, crossed, older than 5 s or wider than 0.30%. A candle
exit (an engine-decided exit) with a defective quote waits for a valid one, for at most 3 completed
candles or until the flatten, then sells at market and is classed `quote_defect`; the daily stop and
the flatten never wait, and are classed `quote_defect` when the quote is defective. §7.9: with no valid
quote the exit is marked against the last trade.

The books' trail gate (`_quote_fresh`) asked only the quote's age, so a wide, crossed or missing-side
quote passed; their daily stop let `spread_wide` through as no defect, and their flatten sold at any
bid, wide or not, and recorded no defect. The shadow's runner candle exit sold at the bid on a wide
spread instead of waiting, and its wait counter was never reset when the quote came good again.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import shadow as shadowbook                          # noqa: E402
from monday.books import VirtualBook                             # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "max_quote_age_sec": 5, "max_spread_pct": 0.30, "daily_stop_pct": 2.0}
V6A = {"stop": "pct", "target": False, "profit_floor_pct": 1.30, "giveback_pct": 40}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


class Market:
    """A market with one snapshot per name; the bar is a completed minute after the entry."""

    def __init__(self):
        self.snaps = {}

    def set(self, sym, bid, ask, last, when, low=None):
        self.snaps[sym] = {"bid": bid, "ask": ask, "last": last, "quote_ts": when.isoformat(),
                           "last_bar": {"t": when.isoformat(), "o": last, "h": last,
                                        "l": low if low is not None else last, "c": last}}

    def snapshot(self, sym):
        return dict(self.snaps.get(sym) or {})


def holding(variant, entry=100.0, qty=100, **extra):
    book = VirtualBook("V", variant, CFG, lambda *a: None)
    book.start_session(at="09:30")
    p = {"symbol": "AAA", "qty": qty, "entry": entry, "stop": round(entry * (1 - 0.0065), 2),
         "target": None, "last": entry, "t_in": "10:00", "entry_bar_t": "x",
         "profit_floor": round(entry * 1.013, 2) if variant.get("profit_floor_pct") else None,
         "giveback_pct": variant.get("giveback_pct"), "floor_order_price": None, "high_water": entry,
         "entry_slip": 0.0, "entry_commission": 0.0}
    p.update(extra)
    book.positions["AAA"] = p
    book.cash -= qty * entry
    book.mark()
    return book


WIDE = (102.40, 103.20)          # about 0.78% wide, fresh: a defective quote by its spread alone


def test_the_books_flatten_on_a_wide_spread_is_a_quote_defect_marked_at_the_last_trade():
    book = holding({"stop": "pct", "target": True})
    m = Market()
    m.set("AAA", WIDE[0], WIDE[1], 100.50, at("15:50", -1))
    book.on_minute(at("15:50"), [], m, force_flat=True)
    c = book.closed[0]
    assert c["rule"] == "time"
    assert c["quote_defect"] is True, "the flatten on a 0.78% spread was not classed a quote defect"
    assert c["exit"] == pytest.approx(100.50), "with no valid quote the exit is marked at the last trade"


def test_the_books_daily_stop_on_a_wide_spread_is_a_quote_defect():
    book = holding({"stop": "pct", "target": True}, qty=1000, stop=1.0)   # stop out of the way
    m = Market()
    m.set("AAA", 97.00, 97.80, 97.0, at("11:00", -1))      # down 3% on 100k of a 100k book
    book.on_minute(at("11:00"), [], m)
    c = [x for x in book.closed if x["rule"] == "daily_stop"]
    assert c, book.closed
    assert c[0]["quote_defect"] is True, "the daily stop on a wide spread was not classed a quote defect"


def test_the_books_trail_waits_on_a_wide_spread_then_sells_as_a_quote_defect():
    book = holding(V6A, high_water=103.0)          # floor 101.30, trail 101.80
    m = Market()
    for i, hhmm in enumerate(("11:00", "11:01")):
        m.set("AAA", WIDE[0] - 0.7, WIDE[1] - 0.7, 101.75, at(hhmm, -1), low=101.75)
        book.on_minute(at(hhmm), [], m)
        assert "AAA" in book.positions, "the trail sold on a defective (wide) quote at %s" % hhmm
    m.set("AAA", WIDE[0] - 0.7, WIDE[1] - 0.7, 101.75, at("11:02", -1), low=101.75)
    book.on_minute(at("11:02"), [], m)
    assert "AAA" not in book.positions, "the trail waited past its three-candle bound"
    c = book.closed[0]
    assert c["rule"] == "trail_giveback" and c["quote_defect"] is True
    assert c["exit"] == pytest.approx(101.75)


def test_the_books_trail_sells_at_the_bid_on_a_valid_quote():
    book = holding(V6A, high_water=103.0)
    m = Market()
    m.set("AAA", 101.74, 101.76, 101.75, at("11:00", -1), low=101.75)
    book.on_minute(at("11:00"), [], m)
    c = book.closed[0]
    assert c["rule"] == "trail_giveback" and c["quote_defect"] is False
    assert c["exit"] == pytest.approx(101.74)


# ---------------------------------------------------------------- the shadow's runner
SCFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
        "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30,
        "max_quote_age_sec": 5, "commission_per_share": 0.005, "slippage_pct": 0.02,
        "start_capital": 100000.0}


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def runner_book():
    rows = []
    quote = {}
    b = shadowbook.ShadowBook({"BBB": 120}, SCFG, lambda n, r: rows.append(r),
                              lambda snap: dict(quote), stamp)
    b.equity = 100000.0
    trade = {"trade_id": "BBB-1", "symbol": "BBB", "rank": 120, "qty": 100, "entry": 100.0,
             "stop": 99.35, "target": 101.3, "t_in": "x", "decision_final": True,
             "leg_a": {"open": False, "qty": 100, "stop": 99.35, "target": 101.3, "exits": []},
             "leg_b": {"open": True, "qty_first": 0, "qty_second": 50, "stop": 99.35,
                       "target": 101.3, "second_stop": 100.0, "at_target": True, "exits": []}}
    st = {"shadow_book": [trade], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    return b, st, quote, rows


def below_ema(now):
    return {"BBB": {"ema9": 101.0, "vwap": 99.0, "bar_c": 100.8, "bar_age_sec": 2}}


def test_the_shadow_runner_candle_exit_waits_on_a_wide_spread():
    b, st, quote, rows = runner_book()
    quote.update({"bid": 100.40, "ask": 101.20, "last": 100.8, "quote_ts": at("11:00", -1).isoformat()})
    b.track(at("11:00"), st, below_ema(at("11:00")), {"BBB": {}}, False)
    assert st["shadow_book"] and st["shadow_book"][0]["leg_b"]["open"], \
        "the runner's candle exit sold on a 0.79% spread instead of waiting for a valid quote"
    refused = [r for r in rows if r.get("kind") == "shadow_leg_refused"]
    assert refused and refused[-1]["reason"] == "spread_wide"
    for hhmm in ("11:01", "11:02"):
        quote["quote_ts"] = at(hhmm, -1).isoformat()
        b.track(at(hhmm), st, below_ema(at(hhmm)), {"BBB": {}}, False)
    closed = st["shadow_book_closed"]
    assert closed, "the wait ran past its three-candle bound"
    ex = closed[0]["b"]["exits"][-1]
    assert ex["rule"] == "below_ema9" and ex["quote_defect"] is True


def test_the_shadow_wait_counter_resets_when_the_quote_is_good_again():
    b, st, quote, rows = runner_book()
    wide = {"bid": 100.40, "ask": 101.20, "last": 100.8}
    good = {"bid": 100.79, "ask": 100.81, "last": 100.8}
    no_exit = {"BBB": {"ema9": 99.0, "vwap": 99.0, "bar_c": 100.8, "bar_age_sec": 2}}
    seq = [("11:00", wide, below_ema), ("11:01", wide, below_ema), ("11:02", good, lambda n: no_exit),
           ("11:03", wide, below_ema)]
    for hhmm, q, sigs in seq:
        quote.update(dict(q, quote_ts=at(hhmm, -1).isoformat()))
        b.track(at(hhmm), st, sigs(at(hhmm)), {"BBB": {}}, False)
    assert st["shadow_book"] and st["shadow_book"][0]["leg_b"]["open"], \
        "two defect candles, a good one, then one more: the count of three was not reset"
    assert st["shadow_book"][0]["quote_defect_candles"] == 1
