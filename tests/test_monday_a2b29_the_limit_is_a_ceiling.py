"""A2B-29: V5 books the offset as the execution price.

The V5 book is the account that decides the entry-offset question. Its order is a limit at
ask + 5 bps (capped at 6), and §8 makes that limit a CEILING: a marketable limit buys at the ask it
was priced from. The book wrote the limit straight into the position as the entry, so on a name whose
only eligible ask was 101.46 it recorded 101.51 - a price that was never quoted - and derived the
stop, the target and the risk from that price, so every level on the trade was wrong too.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import marketdata                                    # noqa: E402
from monday.books import VirtualBook                             # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30}
V5 = {"stop": "pct", "target": True, "entry_offset_bps": 5, "entry_offset_cap_bps": 6}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def bar(hhmm, o, h, l, c):
    return {"t": at(hhmm).isoformat(), "o": o, "h": h, "l": l, "c": c, "v": 1000, "vw": c, "n": 10}


def market(bid, ask):
    m = marketdata.ReplayMarket(["AAA"])
    m.load({"AAA": [bar("09:59", ask, ask, ask, ask)]}, {"AAA": (bid, ask)}, at("10:00"))
    return m


def sig(sym="AAA"):
    return {"symbol": sym, "ready": True, "rel_strength": 1.0, "atr14": None, "rank": 1}


def enter(variant, bid, ask):
    book = VirtualBook("V5", variant, CFG, lambda *a: None)
    m = market(bid, ask)
    book.on_minute(at("10:00"), [sig()], m)
    # SPEC v09 §8.2: the limit is read against the ask path at the next cycle; the ask is unchanged,
    # so the order meets it on arrival and pays it
    book.settle(at("10:01"), m)
    return book.positions["AAA"]


def test_v5_buys_the_ask_it_was_priced_from_not_the_limit():
    """The auditor's case: the only eligible ask is 101.46, so the fill is 101.46."""
    pos = enter(V5, 101.44, 101.46)
    assert pos["ask"] == 101.46
    assert pos["entry"] == 101.46, "the entry is the ask the limit was priced from"
    # §6.2: ask + min(max(1c, 5 bps), 6 bps) = 101.46 + 0.0507, rounded UP to the cent (ceil_to_cent).
    # This read 101.51 while the book rounded half-up, which is not the §6 tick rounding.
    assert pos["limit"] == 101.52, "the limit is still recorded, because it is the ceiling that was sent"
    assert pos["entry"] < pos["limit"], "a marketable limit never fills above its own ask"


def test_the_levels_are_derived_from_the_price_paid():
    """The stop and the target were derived from the offset price, so both were wrong with it."""
    pos = enter(V5, 101.44, 101.46)
    assert pos["stop"] == pytest.approx(100.80), pos["stop"]          # 101.46 * (1 - 0.65%)
    assert pos["target"] == pytest.approx(102.78), pos["target"]      # 101.46 * (1 + 1.30%)


def test_a_book_with_no_offset_still_buys_the_ask():
    """The boundary: the fix must not turn the ask into something else for V0-V4.

    It goes red if the fix moves the price in the other direction. SPEC v09 §8.2: V0-V4 send a limit
    too, at the §6 offset - min(max(1c, 2 bps), 3 bps) - so the limit is recorded and is not the price.
    """
    pos = enter({"stop": "pct", "target": True}, 99.99, 100.0)
    assert pos["entry"] == 100.0 and pos["ask"] == 100.0
    assert pos["limit"] == 100.02, "the §6 limit: 100.00 + 2 bps"
