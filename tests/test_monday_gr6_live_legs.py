"""GR-6, GR-8, GR-9, L6 and L7: the legs of a filled position, the partial fill, and the runner stop.

GR-6 is the one that could carry a position overnight. After an entry fills, its stop and target are
live orders at the broker and they hold the shares, so a market sell of the whole position is
refused ("insufficient qty available"). `exit_position` cancelled only the legs of *pending* orders
and then dropped the tracking of a filled position's legs, so the 15:50 flatten and the daily stop
failed on every filled position. The legs are day orders: they expired at the close and the
position was carried overnight with no stop.

`FakeAccountClient` now holds shares for live sell legs and refuses a sell of more than is available,
which is what Alpaca does. Before that, no test could see this: the fake was more forgiving than the
broker.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

EST = fakes.EST
CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3,
       "time_in_force": "day", "commission_per_share": 0.005, "slippage_pct": 0.02,
       "cooldown_minutes": 30}


def at(hhmm="10:00"):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


class Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec


def account(name="A", client=None, cfg=None):
    log = Log()
    client = client or fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG, **(cfg or {})), None, log, clock=at), client, log


def live_orders(client):
    return [o for o in client.orders.values()
            if o.get("status") in ("new", "accepted", "pending_new", "held", "partially_filled")]


# ---------------------------------------------------------------- GR-6
def test_the_legs_of_a_filled_position_hold_its_shares():
    """The precondition the fake did not model: with the bracket live, nothing can be sold."""
    a, ca, _ = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    assert a.held().get("AAA"), "the entry did not fill"
    assert ca.held_for_sell("AAA") == 10.0
    assert ca.available("AAA") == 0.0


def test_the_flatten_cancels_the_broker_legs_and_leaves_nothing_open():
    a, ca, log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.flatten_all("flat_by_1550")
    a.refresh()
    assert not a.held(), "the position was not closed: the sell was refused by the live legs"
    assert live_orders(ca) == [], "a leg was left live at the broker"
    assert ca.available("AAA") == 0.0
    assert any(r.get("kind") == "exit_legs_cancelled" for n, r in log.rows)


def test_the_daily_stop_cancels_the_legs_and_leaves_nothing_open():
    a, ca, log = account()
    a.refresh()
    a.set_opening_equity(a.equity)                  # the open: the stop is 2% below 100,000
    a.enter("AAA", 100.0, {}, qty=200)
    a.refresh()
    ca.set_prices({"AAA": (89.0, 89.0)})            # equity 79,996 + 200 x 89 = 97,796, below 98,000
    a.refresh()
    assert a.daily_stop() is True
    a.refresh()
    assert not a.held(), "the daily stop could not close the position"
    assert live_orders(ca) == []


def test_b_runner_exit_cancels_the_legs_and_leaves_nothing_open():
    b, cb, log = account("B")
    b.enter("AAA", 100.0, {}, qty=10)               # 5 + 5, both fill at once
    b.refresh()
    first = [o for o in cb.orders.values() if o.get("order_class") == "bracket"][0]
    cb.fill_leg(first["id"], "limit", 101.3)        # the first half hits its target
    b.reconcile()
    b.refresh()
    assert b.held().get("AAA") and float(b.held()["AAA"]["qty"]) == 5.0
    b.exit_position("AAA", "B runner: close below EMA9", "close_below_ema9", qty=5)
    b.refresh()
    assert not b.held(), "the runner exit could not sell the second half"
    assert live_orders(cb) == [], "a leg was left live on a flat position"
