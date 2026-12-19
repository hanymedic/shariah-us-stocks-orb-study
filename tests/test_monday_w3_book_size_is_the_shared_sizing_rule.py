"""W3: a live virtual book sizes through the one sizing rule, `monday/sizing.size` (SPEC v10 §5).

Over a grid of equity, deployment, cash and price - including the 40% cap's headroom, a book at the cap,
and the cash guard's reserve on the start capital - `VirtualBook.size_for` must answer exactly what
`sizing.size` answers, so the books cannot drift from the accounts and the replay.
"""
import itertools
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import sizing                                        # noqa: E402
from monday.books import VirtualBook                             # noqa: E402

CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30}


def test_size_for_equals_the_shared_rule_over_a_grid():
    checked = cap_hits = guard_hits = refusals = 0
    for equity, deployed, cash, price in itertools.product(
            (100000.0, 98500.0, 103000.0),
            (0.0, 20000.0, 35000.0, 40000.0, 45000.0),
            (100000.0, 60000.0, 21000.0, 2500.0, 1500.0),
            (12.34, 100.0, 333.33, 25000.0)):
        book = VirtualBook("V0", {"stop": "pct"}, CFG, lambda *a: None)
        book.equity, book.cash = equity, cash
        book.positions = {"X": {"qty": 1, "last": deployed}} if deployed else {}
        want, notional, why = sizing.size(equity, deployed, cash, price, position_pct=20.0,
                                          deployment_pct=40.0, cash_guard_pct=98.0,
                                          start_capital=100000.0)
        assert book.size_for(price) == want, (equity, deployed, cash, price)
        checked += 1
        headroom = equity * 0.4 - deployed
        cap_hits += 0 < headroom < equity * 0.2 and want > 0
        guard_hits += (cash - 2000.0) < min(equity * 0.2, headroom) and want > 0
        refusals += want == 0
    assert checked == 300 and cap_hits and guard_hits and refusals, (cap_hits, guard_hits, refusals)
