"""L7: B's runner stop moves to the second half's own entry, not the blended one.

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


# ---------------------------------------------------------------- L7
def test_the_runner_stop_moves_to_its_own_entry_not_the_blended_one():
    b, cb, log = account("B")
    cb.orders["leg-s2"] = {"id": "leg-s2", "symbol": "AAA", "side": "sell", "type": "stop",
                           "status": "accepted", "qty": "5", "stop_price": "99.35"}
    b.entries["AAA"] = {
        "qty": 10, "entry": 101.0,                      # the blended entry of 100 and 102
        "halves": {1: {"qty": 5, "entry": 100.0, "stop": 99.35, "target": 101.3, "open": True,
                       "stop_leg": "leg-s1", "target_leg": "leg-t1"},
                   2: {"qty": 5, "entry": 102.0, "stop": 99.35, "target": 103.3, "open": True,
                       "stop_leg": "leg-s2", "target_leg": None}},
        "fills": [{"qty": 5, "px": 100.0}, {"qty": 5, "px": 102.0}]}
    b.exit_legs = [{"leg_id": "leg-s2", "kind": "stop", "symbol": "AAA", "half": 2, "qty": 5,
                    "entry": 102.0}]
    rec = {"leg_id": "leg-t1", "kind": "target", "symbol": "AAA", "half": 1, "qty": 5, "entry": 100.0}
    b._leg_filled(rec, {"status": "filled", "filled_avg_price": "101.3", "filled_qty": "5"})
    moved = [body for oid, body in cb.patched if oid == "leg-s2"]
    assert moved, "the second half's stop was never moved"
    assert float(moved[-1]["stop_price"]) == pytest.approx(102.0), \
        "the runner's stop was moved to the blended entry (101.0), which the runner never paid"
    assert b.entries["AAA"]["halves"][2]["stop"] == pytest.approx(102.0)
