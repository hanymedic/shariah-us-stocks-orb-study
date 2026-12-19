"""MR4: a missed position's result is after costs, like the filled set it is judged against (§6.8, §9).

§6.8: commission $0.005 a share and 0.02% slippage on every execution, entry and exit, "in every book
and in the replay". The live missed book (monday/books.py `net_of_costs`) declares its comparison as
"mean percent of notional per trade after costs, missed against filled". The replay's missed rows
were the bare price move, while `filled_pcts` - the set §9.3 compares them with - and the displaced
trade subtracted from them are both after costs. Every missed row was flattered by its round-trip
cost, about 0.05% of notional at $100, which is the direction that fires a lever.

Hand check, a missed position opened at the first ask after the cancel, 100.00. The bar after the
fill bar trades 101.35, so A's target 101.30 fills (1¢ through) and B's first half takes the target
too; B's runner is flat at the bar's close 101.30. Before costs both are +1.30%.
Costs in % of notional, as live counts them: commission 2 x 0.005 / 100.00 = 0.0100%, slippage
0.02% x (entry + exit) / entry = 0.02% x (1 + 1.013) = 0.04026%; total 0.05026%.
    after costs: 1.30 - 0.05026 = 1.24974%
The displaced trade: V0's next fill, 200 shares at 100.00, pnl -50.00 after costs = -0.25% of its
notional 20,000; netted = 1.24974 - (-0.25) = 1.49974%.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import missed as M  # noqa: E402

BARS = [None] * 11 + [
    {"o": 100.2, "h": 100.6, "l": 100.1, "c": 100.5, "v": 1000, "i": 11},
    {"o": 100.5, "h": 101.35, "l": 100.4, "c": 101.3, "v": 1000, "i": 12},
]
ENTRY = {"book": "V0", "symbol": "AAA", "i": 10, "filled": False, "first_ask_after_cancel": 100.0,
         "returned_within_60s": False, "limit": 100.02}
SLOT = {"book": "V0", "symbol": "BBB", "entry": 100.0, "shares": 200, "pnl": -50.0,
        "entry_minute": 20, "exit_minute": 40}


def test_the_missed_rows_carry_the_round_trip_cost():
    row = M.build([dict(ENTRY)], {"AAA": BARS}, day="2024-01-02", trades=[SLOT])[0]
    assert row["return_pct_before_costs"] == pytest.approx(1.30)
    assert row["return_pct"] == pytest.approx(1.24974, abs=1e-6)
    assert row["b_pct_before_costs"] == pytest.approx(1.30)
    assert row["b_pct"] == pytest.approx(1.24974, abs=1e-6)
    assert row["net_pct"] == pytest.approx(1.49974, abs=1e-6)
    assert row["b_net_pct"] == pytest.approx(1.49974, abs=1e-6)


def test_the_cost_is_live_s_net_of_costs():
    from monday import books as LIVE
    pnl = (101.30 - 100.00) * 7
    net = LIVE.net_of_costs(pnl, 100.00, [{"px": 101.30, "qty": 7}], 7,
                            {"commission_per_share": 0.005, "slippage_pct": 0.02})
    live_pct = net / (100.00 * 7) * 100.0
    assert M.after_costs_pct(100.00, 1.30) == pytest.approx(live_pct, abs=1e-9)
