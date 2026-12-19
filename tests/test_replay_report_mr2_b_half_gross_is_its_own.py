"""MR2: a B half's before-cost result is measured from that half's own fill (SPEC v10 §6.8, §11.9).

B's halves are two orders and fill at their own prices (B5); each half's P&L, costs and risk are its
own. Its "gross" - the before-cost result the report's "before costs" column sums - used the
position's blended entry instead, so before costs minus after costs was not the cost line.

Hand check. First half 50 shares filled at 100.00 (stop 99.35, target 101.30); second half 50
shares filled at 100.10 (stop 99.45). The first half exits at 101.30, the second at 100.10:
    half 1 gross = (101.30 - 100.00) x 50 = 65.00
    half 2 gross = (100.10 - 100.10) x 50 =  0.00
    total gross 65.00. The blended entry 100.05 gave half 1 (101.30 - 100.05) x 50 = 62.50.
    And for each half, gross - commission - slippage = pnl:
    half 1: commission 2 x 0.005 x 50 = 0.50, slippage 0.0002 x (100.00 + 101.30) x 50 = 2.013,
            pnl 65.00 - 0.50 - 2.013 = 62.487.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402
from monday.replay import report as RPT  # noqa: E402


def _closed_b():
    acct = B.BookAccount(B.B_ACCOUNT)
    acct.open("AAA", 100.00, 100, 99.35, 101.30, 11, meta={}, bar=10,
              halves=((50, 100.00, 99.35), (50, 100.10, 99.45)))
    # as b_exits_for_bar does: the half's flag is closed before the engine books it
    acct.positions["AAA"]["b"]["h1_open"] = False
    t1 = acct.close_part("AAA", 101.30, 20, "target", 50, entry=100.00, stop=99.35)
    acct.positions["AAA"]["b"]["h2_open"] = False
    t2 = acct.close_part("AAA", 100.10, 30, "breakeven runner", 50, entry=100.10, stop=99.45)
    return t1, t2


def test_each_half_gross_is_from_its_own_fill():
    t1, t2 = _closed_b()
    assert t1["gross"] == pytest.approx(65.00)
    assert t2["gross"] == pytest.approx(0.00)
    assert t1["pnl"] == pytest.approx(62.487)


def test_before_costs_minus_costs_is_after_costs_for_every_half():
    for t in _closed_b():
        c = t["costs"]
        assert t["gross"] - c["commission"] - c["slippage"] == pytest.approx(t["pnl"])


def test_the_report_before_cost_column_is_the_sum_of_the_halves_own_gross():
    t1, t2 = _closed_b()
    s = RPT.book_summary([t1, t2], [], "B")
    assert s["gross_pnl"] == pytest.approx(65.00)
    assert s["gross_pnl"] - s["cost_total"] == pytest.approx(s["pnl"], abs=0.01)
