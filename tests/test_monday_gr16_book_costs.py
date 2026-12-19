"""GR-16: the live virtual books charge the same costs as the replay's books.

`VirtualBook._close` booked `pnl = (px - entry) * qty` and the entry paid `qty * entry_px`, so a
live book carried no commission and no 0.02% line while the replay's `BookAccount` charges
`COMMISSION_PER_SHARE` per share per side and `slip_cost` on both executions.

The books exist to be read beside the replay's - the live V0 to V6b against the replay's V0 to V6b
is the comparison the whole experiment rests on - and a live book that charges nothing is not the
same book. These tests put one identical trade through both implementations and require the same
realized result, so the assertion is about the two books agreeing rather than about a number this
test worked out for itself.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import marketdata                                      # noqa: E402
from monday.books import VirtualBook                               # noqa: E402
from monday.replay.books import (BookAccount, BookSpec, COMMISSION_PER_SHARE,   # noqa: E402
                                 slip_cost)

EST = fakes.EST
# the live config's own cost keys: monday/config.json carries the same two numbers the replay uses
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30,
       "commission_per_share": 0.005, "slippage_pct": 0.02,
       "books": {"V0": {"stop": "pct", "target": True}}}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def market(prices):
    m = marketdata.ReplayMarket(list(prices))
    m.load({}, {s: (bid, ask, at("10:00")) for s, (bid, ask) in prices.items()})
    for s, (bid, ask) in prices.items():
        m.last_trade[s] = (bid, at("10:00"))
    return m


def sig(sym, rel=1.0, atr=None, rank=1):
    return {"symbol": sym, "ready": True, "rel_strength": rel, "atr14": atr, "rank": rank}


def one_trade(book, m):
    """Open AAA at the ask, then take it out at its target. Returns (entry, qty, exit, record)."""
    book.on_minute(at("10:00"), [sig("AAA", 1)], m)
    book.settle(at("10:01"), m)          # SPEC v09 §8.2: the limit is read against the ask path
    assert "AAA" in book.positions, "the fixture did not open the position the test is about"
    pos = book.positions["AAA"]
    entry, qty, target = float(pos["entry"]), int(pos["qty"]), float(pos["target"])
    m.load({}, {"AAA": (round(target + 0.4, 2), round(target + 0.42, 2), at("10:05"))})
    m.last_trade["AAA"] = (round(target + 0.05, 2), at("10:05"))
    book.on_minute(at("10:05"), [], m)
    assert book.closed and book.closed[-1]["symbol"] == "AAA", "the position did not close at its target"
    return entry, qty, float(book.closed[-1]["exit"]), book.closed[-1]


def test_the_live_book_realizes_what_the_replay_book_realizes_on_the_same_trade():
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    entry, qty, exit_px, rec = one_trade(book, market({"AAA": (99.99, 100.0)}))

    # the same trade through the replay's own book: same entry, same shares, same exit
    replay = BookAccount(BookSpec("V0"), start=CFG["start_capital"])
    replay.open("AAA", entry, qty, stop=entry * 0.9935, target=exit_px, minute=0)
    replay.close("AAA", exit_px, minute=5, kind="target")

    assert rec["rule"] == "target"
    assert book.realized == pytest.approx(replay.realized, abs=0.005), (
        "the live book realized %.4f where the replay realized %.4f on the same trade"
        % (book.realized, replay.realized))


def test_the_exit_record_carries_both_cost_lines_and_the_gross_it_came_from():
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    entry, qty, exit_px, rec = one_trade(book, market({"AAA": (99.99, 100.0)}))

    commission = 2.0 * qty * COMMISSION_PER_SHARE
    slippage = slip_cost(entry, qty) + slip_cost(exit_px, qty)
    assert rec["gross"] == pytest.approx((exit_px - entry) * qty, abs=0.01)
    assert rec["costs"]["commission"] == pytest.approx(round(commission, 2), abs=0.01)
    assert rec["costs"]["slippage"] == pytest.approx(round(slippage, 2), abs=0.01)
    assert rec["pnl"] == pytest.approx(rec["gross"] - commission - slippage, abs=0.01)
    assert rec["pnl"] < rec["gross"], "the exit was booked with no cost against it"


def test_the_entry_pays_the_commission_and_the_slippage_it_will_be_charged():
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA", 1)], m)
    book.settle(at("10:01"), m)
    pos = book.positions["AAA"]
    qty, entry = int(pos["qty"]), float(pos["entry"])
    spent = CFG["start_capital"] - book.cash
    expected = qty * entry + COMMISSION_PER_SHARE * qty + slip_cost(entry, qty)
    assert spent == pytest.approx(expected, abs=0.005), (
        "the entry took %.4f out of cash where the replay's entry takes %.4f" % (spent, expected))


def test_the_book_equity_carries_the_cost_of_the_trade_it_is_holding():
    """Equity is cash plus the position at its mark, so a charged entry shows in equity at once."""
    log = lambda *a: None
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, log)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [sig("AAA", 1)], m)
    book.settle(at("10:01"), m)
    pos = book.positions["AAA"]
    qty, entry = int(pos["qty"]), float(pos["entry"])
    costs = COMMISSION_PER_SHARE * qty + slip_cost(entry, qty)
    # marked at the entry price the position is worth what was paid for it, less the costs
    assert book.equity == pytest.approx(CFG["start_capital"] - costs, abs=0.005)
