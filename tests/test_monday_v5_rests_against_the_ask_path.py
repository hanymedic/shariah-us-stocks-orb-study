"""Live V5: the entry is a limit at the book's own offset, resting against the recorded ask path.

SPEC v09 §8.1 defines V5 as "V0 at a 5 bps entry offset, capped at 6 bps"; §8.2 makes the entry, for
every book, "the limit rule of §6 against the recorded ask path (V0-V4, V6a, V6b at the §6 offset; V5 at
5 bps, cap 6 bps)"; §9.3 has V5 confirm an offset change as a whole portfolio.

Every live virtual book filled at the decision ask and only recorded the offset, so live V5 was V0 with
a different note beside it and measured nothing. The order is now modelled as the replay models it
(`rest_against_path`, EA-20): sent at the cycle, it meets the quote standing 500 ms later and fills there
if marketable; otherwise it rests for the entry window (10 s) and fills only if the ask comes back to
the limit; otherwise there is no entry, and that is logged. The window lies after the cycle that sends
the order, so the next cycle reads it from the market's quote series.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import books, marketdata                              # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "entry_window_sec": 10,
       "entry_limit_floor_cents": 1, "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3}
V0 = {"stop": "pct", "target": True}
V5 = {"stop": "pct", "target": True, "entry_offset_bps": 5, "entry_offset_cap_bps": 6}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


def sig(sym="AAA"):
    return {"symbol": sym, "ready": True, "rel_strength": 1.0, "atr14": None, "rank": 1}


def tape(ask0, bid_gap=0.01):
    """A market whose decision quote is `ask0` at 10:00:00."""
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (round(ask0 - bid_gap, 2), ask0, at("10:00"))})
    return m


def stream(m, path, bid_gap=0.01):
    """path: [(seconds after 10:00:00, ask)], delivered as the stream delivers quotes: after the cycle
    that sends the order and before the next one."""
    for sec, ask in path:
        m.on_quote("AAA", round(ask - bid_gap, 2), ask, at("10:00", sec))


def run(variant, ask0, path, name="V"):
    rows = []
    book = books.VirtualBook(name, dict(variant), CFG, lambda f, r: rows.append(r))
    m = tape(ask0)
    book.on_minute(at("10:00"), [sig()], m)                 # the cycle that sends the order
    stream(m, path)                                          # the ten seconds that follow it
    book.on_minute(at("10:01"), [], m)                       # the next cycle reads that window
    return book, rows


# the ask rises 4 cents (4 bps on 100.00) before the order arrives and stays there: above V0's limit
# (100.02) and its 3 bps cap (100.03), under V5's limit (100.05) and its 6 bps cap (100.06)
RISE = [(0.3, 100.04), (3.0, 100.04), (7.0, 100.04)]


def test_an_ask_that_rises_between_the_two_caps_fills_v5_and_not_v0():
    v5, _ = run(V5, 100.00, RISE, "V5")
    v0, v0_rows = run(V0, 100.00, RISE, "V0")
    assert "AAA" in v5.positions, "V5's 5 bps limit (100.05) was marketable at the 100.04 ask it met"
    assert v5.positions["AAA"]["entry"] == pytest.approx(100.04), "it pays the ask it met, not the limit"
    assert v5.positions["AAA"]["limit"] == pytest.approx(100.05)
    assert v5.positions["AAA"]["stop"] == pytest.approx(99.39), "the levels come from the price paid"
    assert "AAA" not in v0.positions and not v0.closed, (
        "V0's §6 limit (100.02) filled although the ask stood at 100.04 for the whole window: the "
        "books still fill at the decision ask and V5 measures nothing")
    missed = [r for r in v0_rows if r.get("kind") == "book_entry_unfilled"]
    assert len(missed) == 1 and missed[0]["symbol"] == "AAA", "the missed entry is logged"
    assert missed[0]["limit"] == pytest.approx(100.02) and missed[0]["low_ask"] == pytest.approx(100.04)


def test_an_ask_that_stays_flat_fills_both_at_the_ask():
    flat = [(0.3, 100.00), (5.0, 100.00)]
    v5, _ = run(V5, 100.00, flat, "V5")
    v0, _ = run(V0, 100.00, flat, "V0")
    for book in (v0, v5):
        assert book.positions["AAA"]["entry"] == pytest.approx(100.00), book.name
        assert book.positions["AAA"]["ask"] == pytest.approx(100.00), book.name


def test_a_resting_order_fills_when_the_ask_comes_back_to_the_limit_inside_the_window():
    back = [(0.3, 100.04), (4.0, 100.02), (6.0, 100.05)]
    v0, _ = run(V0, 100.00, back, "V0")
    assert v0.positions["AAA"]["entry"] == pytest.approx(100.02), "it waited and filled at the limit"
    assert v0.positions["AAA"]["fill_how"] == "waited"


def test_an_ask_that_comes_back_after_the_window_is_no_fill():
    late = [(0.3, 100.04), (10.6, 100.00)]                   # the window ends at 10.5 s
    v0, rows = run(V0, 100.00, late, "V0")
    assert "AAA" not in v0.positions
    assert [r["kind"] for r in rows].count("book_entry_unfilled") == 1


@pytest.mark.parametrize("ask,limit", [(100.00, 100.05), (101.46, 101.52), (250.00, 250.13),
                                       (50.00, 50.03), (20.00, 20.02)])
def test_v5s_limit_is_five_bps_capped_at_six_rounded_up_to_the_cent(ask, limit):
    """§6.2's limit rule at V5's numbers, the same as the replay's widened `entry_limit`."""
    from monday.replay.books import entry_limit
    book = books.VirtualBook("V5", dict(V5), CFG, lambda *a: None)
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (round(ask - 0.01, 2), ask, at("10:00"))})
    book.on_minute(at("10:00"), [sig()], m)
    book.on_minute(at("10:01"), [], m)
    assert book.positions["AAA"]["limit"] == pytest.approx(limit)
    assert book.positions["AAA"]["limit"] == pytest.approx(entry_limit(ask, widened=True)["limit"])


def test_the_cap_binds_when_the_offset_would_pass_it():
    """A book declaring 8 bps with a 6 bps cap prices at 6 bps: the cap is read from the book."""
    book = books.VirtualBook("VX", {"stop": "pct", "target": True, "entry_offset_bps": 8,
                                    "entry_offset_cap_bps": 6}, CFG, lambda *a: None)
    m = tape(100.00)
    book.on_minute(at("10:00"), [sig()], m)
    book.on_minute(at("10:01"), [], m)
    assert book.positions["AAA"]["limit"] == pytest.approx(100.06)


def test_v0_sends_the_section_six_limit():
    book = books.VirtualBook("V0", dict(V0), CFG, lambda *a: None)
    m = tape(100.00)
    book.on_minute(at("10:00"), [sig()], m)
    book.on_minute(at("10:01"), [], m)
    assert book.positions["AAA"]["limit"] == pytest.approx(100.02)


def test_a_working_order_holds_its_slot_and_its_cash_until_it_is_read():
    rows = []
    book = books.VirtualBook("V0", dict(V0), CFG, lambda f, r: rows.append(r))
    m = marketdata.ReplayMarket(["AAA", "BBB", "CCC"])
    m.load({}, {s: (99.99, 100.0, at("10:00")) for s in ("AAA", "BBB", "CCC")})
    book.on_minute(at("10:00"), [sig("AAA"), sig("BBB"), dict(sig("CCC"), rel_strength=0.5)], m)
    assert set(book.pending) == {"AAA", "BBB"} and book.rejections.get("no_slot") == 1, (
        "two working orders fill both slots")
    reserved = sum(o["reserved"] for o in book.pending.values())
    assert book.cash == pytest.approx(CFG["start_capital"] - reserved)
    assert book.equity == pytest.approx(CFG["start_capital"]), "a reservation is not a loss"
    # nothing in the window comes back to either limit: both are released, cash and slots alike
    for sym in ("AAA", "BBB"):
        m.on_quote(sym, 100.10, 100.11, at("10:00", 0.2))
    book.on_minute(at("10:01"), [], m)
    assert book.pending == {} and book.positions == {}
    assert book.cash == pytest.approx(CFG["start_capital"])
    assert book.slots_used() == 0


def test_the_window_survives_a_busy_minute():
    """The series keeps its last 600 quotes; a pinned name keeps the whole window until it is read."""
    book = books.VirtualBook("V5", dict(V5), CFG, lambda *a: None)
    m = tape(100.00)
    book.on_minute(at("10:00"), [sig()], m)
    # the order meets 100.04 on arrival, then 900 quotes run the ask far above both limits
    m.on_quote("AAA", 100.03, 100.04, at("10:00", 0.2))
    for i in range(900):
        m.on_quote("AAA", 100.49, 100.50, at("10:00", 11 + i * 0.05))
    book.on_minute(at("10:01"), [], m)
    assert book.positions["AAA"]["entry"] == pytest.approx(100.04)
    assert not m.quote_pins, "the pin is released once the window is read"
    m.on_quote("AAA", 100.49, 100.50, at("10:01", 30))
    assert len(m.quote_hist["AAA"]) == 600, "an unpinned series is trimmed again"
