"""A2B-21: the size is computed at the price the order will be valued at, not at the ask.

`sizing.size` computes the headroom under the deployment cap from `deployed()`, and `deployed()` values
a working buy at its LIMIT price. The live account sized the new order at the decision ask, which is
below that limit, so an accepted order could push the same calculation over the cap the moment it was
written down: the auditor's reproduction, at 100,000 equity with 20,000 deployed and an ask of 100,
raised deployed() to 40,004 against a 40,000 cap.

The replay book does not have this defect: `BookAccount.size` is called with the price the book pays
(monday/replay/engine.py:352, `acct.size(price, mk)`), so this is a live-side fix and leaves the
five-year number alone.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account, limit_quote                  # noqa: E402

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day",
       "daily_stop_pct": 2.0, "start_capital": 100000.0,
       "entry_limit_floor_cents": 1, "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3}


def _account(deployed_dollars=20000.0):
    client = fakes.FakeAccountClient("A", equity=100000.0, cash=100000.0, prices={"AAA": (99.98, 100.0)})
    a = Account("A", client, dict(CFG), None, lambda n, r: None)
    a.equity, a.cash = 100000.0, 100000.0
    a.positions = [{"symbol": "AAA", "qty": "200", "avg_entry_price": "100.0",
                    "market_value": str(deployed_dollars)}]
    return a


def test_the_order_does_not_breach_the_cap_it_was_sized_under():
    a = _account()
    ask = 100.0
    qty, _notional = a.size_for(ask)
    limit = float(limit_quote(ask, a.cfg)["price"])
    assert limit > ask, limit
    cap = a.equity * float(a.cfg["max_invested_pct"]) / 100.0
    after = a.deployed() + qty * limit
    assert after <= cap + 1e-9, (
        "the order sized at the ask takes deployment to %.2f against a %.2f cap: size at the price "
        "the order is valued at (%s), not the ask (%s)" % (after, cap, limit, ask))


def test_a_smaller_cap_leaves_room_for_the_limit_price():
    a = _account(deployed_dollars=0.0)
    ask = 100.0
    qty, _notional = a.size_for(ask)
    limit = float(limit_quote(ask, a.cfg)["price"])
    cap = a.equity * float(a.cfg["max_invested_pct"]) / 100.0
    assert qty * limit <= cap + 1e-9, (qty, limit, cap)
    # and the position's own 20% is still the binding bound on a fresh account
    assert qty == int((a.equity * 0.20) // limit), (qty, limit)
