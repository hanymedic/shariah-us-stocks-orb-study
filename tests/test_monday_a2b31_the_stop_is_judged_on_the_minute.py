"""A2B-31: the virtual stop is evaluated on a snapshot, not on the triggering minute.

The books read one number off `snapshot()` - the last trade - and asked whether it was through the
stop, and priced a gap from the snapshot's `open`, which is the SESSION's open. §7 says a stop triggers
on a trade at or below the level, and CL-15 prices a gap at the triggering bar's open. Read on the
snapshot both rules get the wrong answer: a minute whose low went through the stop and closed back
above it never triggered at all, and the gap that finally did trigger was priced from 09:30 - the
auditor's case entered at 100 with the session open at 90 and booked a 10% loss on a 0.65% stop.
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
V0 = {"stop": "pct", "target": True}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def bar(hhmm, o, h, l, c):
    return {"t": at(hhmm).isoformat(), "o": o, "h": h, "l": l, "c": c, "v": 1000, "vw": c, "n": 10}


def sig(sym="AAA"):
    return {"symbol": sym, "ready": True, "rel_strength": 1.0, "atr14": None, "rank": 1}


class Tape:
    """A book on a market whose bars and quotes both advance, the way a live session's do."""

    def __init__(self, open_bar):
        self.bars = [open_bar] if open_bar else []
        self.m = marketdata.ReplayMarket(["AAA"])
        self.book = VirtualBook("V0", V0, CFG, lambda *a: None)

    def minute(self, hhmm, o, h, l, c, bid, ask=None, enter=False):
        self.bars = self.bars + [bar(hhmm, o, h, l, c)]
        self.m.load({"AAA": self.bars}, {"AAA": (bid, ask or bid + 0.02)}, at(hhmm))
        self.book.on_minute(at(hhmm), [sig()] if enter else [], self.m)
        if enter:
            # SPEC v09 §8.2: the entry is a limit read against the ask path once its window is over;
            # the ask does not move in the window, so it fills on arrival at that ask
            self.book.settle(at(hhmm) + timedelta(seconds=11), self.m)
        return self.book


def test_a_low_through_the_stop_is_a_stop_even_when_the_minute_closes_back_above_it():
    """The auditor's first half: entry 100, stop 99.35, a bar with low 99.00 that closed at 100.00."""
    t = Tape(bar("09:30", 100.0, 100.2, 99.9, 100.0))
    t.minute("09:59", 100.0, 100.1, 99.9, 100.0, bid=99.99, ask=100.0, enter=True)
    assert t.book.positions["AAA"]["stop"] == 99.35
    t.minute("10:00", 100.20, 100.50, 99.00, 100.00, bid=100.00)
    closed = t.book.closed
    assert closed, "the minute traded through the stop, so the position is out"
    assert closed[0]["rule"] == "stop"
    assert closed[0]["exit"] == 99.35, "a stop never fills above its own level"
    assert closed[0]["trigger_source"] == "bar_low"
    assert closed[0]["trigger_price"] == 99.00, "the print that triggered it is the minute's low"
    assert closed[0]["t_out"] == "10:00"


def test_a_gap_through_the_stop_fills_at_the_triggering_bars_open():
    """The auditor's second half: the gap was priced from the session open (90), a 10% loss on a 0.65%
    stop. CL-15 prices it at the open of the bar that gapped."""
    t = Tape(bar("09:30", 90.0, 90.0, 90.0, 90.0))
    t.minute("09:59", 100.0, 100.1, 99.9, 100.0, bid=99.99, ask=100.0, enter=True)
    assert t.book.positions["AAA"]["entry"] == 100.0
    t.minute("10:00", 98.00, 98.10, 97.50, 97.90, bid=97.88)
    closed = t.book.closed
    assert closed and closed[0]["rule"] == "stop"
    assert closed[0]["exit"] == 98.00, "the triggering bar's open, not the session's"
    assert closed[0]["exit_source"] == "gap open"
    assert closed[0]["gross"] == pytest.approx((98.0 - 100.0) * closed[0]["qty"])


def test_the_bar_that_closed_before_the_entry_cannot_stop_it_out():
    """The guard the fix needs: a 0.65% stop sits under the previous minute's low all the time."""
    t = Tape(bar("09:30", 100.0, 100.2, 99.9, 100.0))
    # the 09:59 candle traded down to 98.00, well through the 99.35 stop, before the order existed
    t.minute("09:59", 99.00, 99.20, 98.00, 99.00, bid=98.98, ask=99.00, enter=True)
    assert t.book.positions["AAA"]["entry"] == 99.0
    assert t.book.positions["AAA"]["stop"] == pytest.approx(98.36)
    # the entry minute closes above the stop: nothing happened
    t.minute("10:00", 99.00, 99.40, 98.60, 99.30, bid=99.28)
    assert "AAA" in t.book.positions, "the low that closed before the entry is not this trade's stop"
    # and a later minute that does trade through it still stops the position out
    t.minute("10:01", 99.20, 99.30, 98.10, 98.20, bid=98.18)
    assert "AAA" not in t.book.positions
    assert t.book.closed[0]["rule"] == "stop" and t.book.closed[0]["t_out"] == "10:01"


def test_a_target_needs_a_print_a_cent_through_it_in_the_minute():
    """The same snapshot defect in the other direction: the bar traded a cent through and closed back."""
    t = Tape(bar("09:30", 100.0, 100.2, 99.9, 100.0))
    t.minute("09:59", 100.0, 100.1, 99.9, 100.0, bid=99.99, ask=100.0, enter=True)
    assert t.book.positions["AAA"]["target"] == 101.30
    t.minute("10:00", 100.50, 101.31, 100.40, 100.60, bid=100.58)
    closed = t.book.closed
    assert closed and closed[0]["rule"] == "target", "the minute's high printed through the target"
    assert closed[0]["exit"] == 101.30
    assert closed[0]["trigger_source"] == "bar_high"
