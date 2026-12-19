"""GR-8 and L6: a partly filled entry always ends with a stop on the shares that filled.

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


# ---------------------------------------------------------------- GR-8
def test_a_cancelled_parent_with_filled_shares_and_no_live_legs_gets_an_oco():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, ca, log = account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.fill_partial(order, 3, 100.01, kill_legs=True)   # 3 shares, and the broker kept no legs
    ca.orders[order]["status"] = "canceled"             # the watcher cancelled it at the deadline
    a.reconcile()
    oco = [o for o in ca.posted if o.get("order_class") == "oco"]
    assert oco, "3 filled shares were left with no stop"
    assert int(oco[0]["qty"]) == 3
    placed = [o for o in ca.orders.values() if o.get("order_class") == "oco"][-1]
    assert a.pending and a.pending[-1]["order_id"] == placed["id"], \
        "the OCO was posted and then dropped: reconcile rebuilt pending from its own snapshot"


def test_a_cancelled_parent_whose_legs_are_still_live_gets_no_second_sell():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, ca, log = account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.fill_partial(order, 3, 100.01)                   # the broker kept the bracket's legs
    ca.orders[order]["status"] = "canceled"
    a.reconcile()
    assert not [o for o in ca.posted if o.get("order_class") == "oco"], \
        "a second sell was posted for shares the live legs already hold"
    assert any(r.get("kind") == "entry_partial_legs_live" for n, r in log.rows)
    assert a.exit_legs, "the live legs are not watched, so their fill would never be recorded"

# ---------------------------------------------------------------- L6
def test_a_refused_oco_sells_the_filled_shares_instead_of_leaving_them_naked():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    client.oco_response = (422, {"error": "oco rejected"})
    a, ca, log = account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.fill_partial(order, 3, 100.01, kill_legs=True)
    ca.orders[order]["status"] = "canceled"
    a.reconcile()
    refused = [r for n, r in log.rows if r.get("kind") == "entry_partial_oco_refused"]
    assert refused, "the refused OCO was not handled"
    sells = [o for o in ca.posted if o.get("side") == "sell" and o.get("type") == "market"]
    assert sells and int(sells[-1]["qty"]) == 3, "the unprotected shares were not sold"
    assert any(r.get("kind") == "stop_rejected_422" and str(r.get("why")).startswith("oco_refused")
               for n, r in log.rows)
