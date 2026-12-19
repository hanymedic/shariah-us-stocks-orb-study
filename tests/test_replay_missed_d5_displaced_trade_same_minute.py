"""D5 (the owner's decision of 15 December 2026, decision 34): the displaced trade may be in the same minute.

missed.py's attach_slot_trades took the book's next fill strictly after the cancelled entry's minute.
In the replay a cancelled order holds no slot, so a lower-ranked candidate that filled in the same
minute took the slot the missed entry would have held: that is the displaced trade. The search now
starts at the cancelled entry's own minute (>=). A candidate ranked above the cancelled entry in that
minute would have filled anyway and is not displaced, and the cancelled entry itself, or any trade of
the same signal, is never its own displaced trade.

The case, one session, book V0, all decided at bar 10's close (minute 11), in rank order:
    rank 1 AAA filled (P&L +50 on 10,000 notional = +0.50%)
    rank 2 BBB cancelled -> the missed row
    rank 3 CCC filled (P&L -30 on 10,000 = -0.30%)
and DDD filled at minute 20 (P&L +80 = +0.80%).
The displaced trade is CCC: slot -0.30%, net = missed return - (-0.30). The old rule took DDD.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import missed as M  # noqa: E402

DAY = "2024-03-04"
BARS = [{"o": 100.0, "h": 100.0, "l": 100.0, "c": 100.0}]


def _entry(sym, filled, minute=11):
    e = {"book": "V0", "symbol": sym, "i": minute - 1, "minute": minute, "ask": 100.0,
         "limit": 100.02, "filled": filled, "fill_price": 100.0 if filled else None}
    if not filled:
        e.update({"first_ask_after_cancel": 100.05, "returned_within_60s": False,
                  "missed_a": (1.0, "target", False), "missed_b": (1.0, "target", False)})
    return e


def _trade(sym, pnl, minute=11, exit_minute=40):
    return {"book": "V0", "symbol": sym, "entry": 100.0, "shares": 100.0, "pnl": pnl,
            "entry_minute": minute, "exit_minute": exit_minute}


def _rows(entries, trades):
    bars = {e["symbol"]: BARS for e in entries}
    return M.build(entries, bars, day=DAY, trades=trades)


def test_a_lower_ranked_fill_in_the_same_minute_is_the_displaced_trade():
    entries = [_entry("AAA", True), _entry("BBB", False), _entry("CCC", True),
               _entry("DDD", True, minute=20)]
    trades = [_trade("AAA", 50.0), _trade("CCC", -30.0, exit_minute=25),
              _trade("DDD", 80.0, minute=20)]
    rows = _rows(entries, trades)
    assert len(rows) == 1
    r = rows[0]
    assert r["slot_symbol"] == "CCC"
    assert r["slot_trade_pct"] == pytest.approx(-0.30)
    assert r["net_pct"] == pytest.approx(r["return_pct"] + 0.30)


def test_the_first_lower_ranked_fill_is_taken_whatever_its_exit_minute():
    # CCC (rank 3) exits later than EEE (rank 4); both filled in the cancelled entry's minute.
    # The slot the missed entry would have held went to the next candidate in rank, CCC.
    entries = [_entry("BBB", False), _entry("CCC", True), _entry("EEE", True)]
    trades = [_trade("EEE", 10.0, exit_minute=15), _trade("CCC", -30.0, exit_minute=60)]
    r = _rows(entries, trades)[0]
    assert r["slot_symbol"] == "CCC"


def test_a_higher_ranked_fill_in_the_same_minute_is_not_displaced():
    entries = [_entry("AAA", True), _entry("BBB", False)]
    trades = [_trade("AAA", 50.0)]
    r = _rows(entries, trades)[0]
    assert r["slot_symbol"] is None and r["slot_trade_pct"] is None and r["net_pct"] is None


def test_the_cancelled_entry_is_never_its_own_displaced_trade():
    # a record of the same signal (same book, symbol and minute) is skipped; the next one is taken
    entries = [_entry("BBB", False), _entry("DDD", True, minute=20)]
    trades = [_trade("BBB", 99.0), _trade("DDD", 80.0, minute=20)]
    r = _rows(entries, trades)[0]
    assert r["slot_symbol"] == "DDD"
    assert r["slot_trade_pct"] == pytest.approx(0.80)


def test_a_later_minute_is_still_taken_when_nothing_filled_in_the_same_minute():
    entries = [_entry("BBB", False), _entry("DDD", True, minute=20)]
    trades = [_trade("DDD", 80.0, minute=20)]
    r = _rows(entries, trades)[0]
    assert r["slot_symbol"] == "DDD"
