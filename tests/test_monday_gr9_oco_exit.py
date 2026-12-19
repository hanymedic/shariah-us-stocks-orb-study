"""GR-9: the OCO that protects a partial fill is a sell, and its own fill is an exit.

GR-6 is the one that could carry a position overnight. After an entry fills, its stop and target are
live orders at the broker and they hold the shares, so a market sell of the whole position is
refused ("insufficient qty available"). `exit_position` cancelled only the legs of *pending* orders
and then dropped the tracking of a filled position's legs, so the 15:50 flatten and the daily stop
failed on every filled position. The legs are day orders: they expired at the close and the
position was carried overnight with no stop.

`FakeAccountClient` now holds shares for live sell legs and refuses a sell of more than is available,
which is what Alpaca does. Before that, no test could see this: the fake was more forgiving than the
broker.
These tests build on the settle path fixed for GR-8: the OCO exists because that fix posts it.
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


# ---------------------------------------------------------------- GR-9
def _settled_oco(account_pair):
    a, ca, log = account_pair
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.fill_partial(order, 3, 100.01, kill_legs=True)
    ca.orders[order]["status"] = "canceled"
    a.reconcile()
    return a.pending[-1]["order_id"]


def test_the_oco_is_tracked_as_a_sell_that_protects_the_position():
    a, ca, log = account("A", client=fakes.FakeAccountClient(
        "A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted"))
    _settled_oco((a, ca, log))
    rec = a.pending[-1]
    assert rec["side"] == "sell", "the OCO was tracked as a buy"
    assert rec["kind"] == "oco_exit"


def test_an_oco_whose_target_fills_closes_the_position_and_starts_the_cooldown():
    a, ca, log = account("A", client=fakes.FakeAccountClient(
        "A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted"))
    oco_id = _settled_oco((a, ca, log))
    ca.fill_leg(oco_id, "limit", 101.3)
    a.reconcile()
    assert a.closed and a.closed[-1]["rule"] == "target", "the OCO's target fill was read as a buy"
    assert a.closed[-1]["qty"] == 3
    assert a.blocked.get("AAA"), "no cooldown started"
    assert not a.held()


def test_an_oco_whose_stop_fills_writes_no_missed_entry_row():
    a, ca, log = account("A", client=fakes.FakeAccountClient(
        "A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted"))
    oco_id = _settled_oco((a, ca, log))
    ca.fill_leg(oco_id, "stop", 99.35)
    a.reconcile()
    misses = [r for n, r in log.rows
              if r.get("kind") == "entry_fill_measure" and r.get("filled") is False]
    assert misses == [], "the OCO's stop was logged as an unfilled entry"
    assert a.closed and a.closed[-1]["rule"] == "stop"
    assert "AAA" in a.stopped, "a stop-out must ban re-entry"


def test_the_oco_order_itself_filling_is_an_exit_not_an_entry():
    """The branch `side` actually governs: the OCO ORDER fills, not one of its legs.

    The two tests above fill a leg of the OCO, and a leg fill goes through `_watch_legs` ->
    `_leg_filled`, which never reads `side`. So they pass with the bug restored: they exercise a
    path that cannot see the field the fix changed. `side` is read in `reconcile` when the OCO order
    itself comes back filled - `_record_fill` records an exit for a sell and an entry for a buy. That
    is the line `ad3f322` changed, and this is the test that fills it.
    """
    a, ca, log = account("A", client=fakes.FakeAccountClient(
        "A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted"))
    oco_id = _settled_oco((a, ca, log))
    assert a.entries["AAA"]["qty"] == 3, a.entries
    ca.fill_partial(oco_id, 3, 101.3)
    ca.orders[oco_id]["status"] = "filled"          # a partly filled order is never recorded
    a.reconcile()
    assert a.closed and a.closed[-1]["rule"] == "target", \
        "the OCO's own fill was not recorded as an exit: %r" % (a.closed[-1:],)
    assert a.closed[-1]["qty"] == 3
    assert a.blocked.get("AAA"), "no cooldown started after the OCO's own fill"
    # a full exit closes the entry, so the record must be gone. Read as a buy, the fill is added to
    # it instead: qty 6 and still open.
    assert "AAA" not in a.entries, \
        "the OCO's own fill was added to the entry quantity, so it was read as a buy: %r" % (a.entries.get("AAA"),)
    assert not a.held()
