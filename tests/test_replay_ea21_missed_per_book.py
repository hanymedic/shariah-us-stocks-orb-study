"""EA-21: §9's missed-book decision is read on one book per rule, not on every book's copy.

One cancelled signal is a missed row in V0, V2, V3, V5, V6a, V6b and B (and V1 and V4 when in
play). Pooling them counted each signal up to nine times, shrank the standard error by about the
square root of that, and met §9's 20-trade gate on two or three real signals.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import missed as M  # noqa: E402

BOOKS = ("V0", "V2", "V3", "V5", "V6a", "V6b", "B")


def _rows(signals):
    rows = []
    for n in range(signals):
        for book in BOOKS:
            rows.append({"book": book, "group": "ran", "symbol": "S%d" % n, "i": 30,
                         "return_pct": 2.0, "b_pct": 1.0, "net_pct": 1.5, "b_net_pct": 0.5,
                         "slot_trade_pct": 0.5})
    return rows


def _trades():
    out = []
    for book in ("V0", "B", "V3"):
        for k in range(30):
            pnl = 10.0 if k % 2 else -8.0
            if book == "V3":
                pnl = 500.0                  # another book's results must not enter A's baseline
            out.append({"book": book, "entry": 100.0, "shares": 10, "pnl": pnl})
    return out


def test_five_real_signals_do_not_pass_the_twenty_trade_gate():
    rows = _rows(5)                          # 35 rows, five signals
    block = M.report_block(rows, [], sessions_seen=12, trades=_trades())
    assert block["rows_per_rule"] == {"a": 5, "b": 5} and block["rows_all_books"] == 35
    a = block["a"]["groups"]["ran"]
    assert a["fires"] is False and a["n"] == 5, a


def test_each_rule_is_compared_with_its_own_books_filled_trades():
    block = M.report_block(_rows(25), [], sessions_seen=12, trades=_trades())
    # V0 and B: 15 wins of 1% and 15 losses of 0.8% -> mean 0.1%; V3's +50% trades are not in it
    assert abs(block["a"]["filled"]["mean_pct"] - 0.1) < 1e-9
    assert abs(block["b"]["filled"]["mean_pct"] - 0.1) < 1e-9
    assert block["a"]["filled"]["n"] == 30 and block["b"]["filled"]["n"] == 30
    assert "one book per rule" in block["filled_basis"]
