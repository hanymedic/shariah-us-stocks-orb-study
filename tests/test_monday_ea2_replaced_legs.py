"""EA-2: a replace returns a NEW order id, and nothing was following it.

`_replace_leg` patched the leg and returned `(True, code)`, discarding the response. Alpaca's replace
does not edit an order: it retires it and returns a new id (`replaced_by` on the old one). So after
the first stop move the engine kept reading a `replaced` order for ever, the new order holding the
shares was never watched, and the flatten refused to sell because the dead leg looked live. B's
runner stop moves on every trade that reaches target, so this was the normal path, not an edge.

The fake hid it: `patch` edited the order in place and returned the same id. It now behaves like the
broker - a new id, the old one `replaced` with `replaced_by` - which is why these tests can see it.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import accounts as accounts_mod                      # noqa: E402
from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 60, "cooldown_minutes": 30}


def at(hhmm="10:00"):
    from datetime import datetime
    return datetime.fromisoformat("2026-12-14T%s:00-05:00" % hhmm)


def _b(rows=None, clock=at):
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b = Account("B", client, dict(CFG), None, lambda n, r: (rows if rows is not None else []).append((n, r)),
                clock=clock)
    return b, client


def test_a_replace_returns_a_new_id_and_the_half_follows_it():
    rows = []
    b, client = _b(rows)
    b.enter("AAA", 100.0, {}, qty=100)
    second = [p for p in b.pending if p.get("half") == 2][0]
    old_leg = second["stop_leg"]
    assert old_leg
    ok = b.move_stop(second, 99.0)
    assert ok is True
    assert second["stop_leg"] != old_leg, "the half still points at the retired order"
    assert client.orders[old_leg]["status"] == "replaced", client.orders[old_leg]
    assert client.orders[old_leg]["replaced_by"] == second["stop_leg"]
    assert float(client.orders[second["stop_leg"]]["stop_price"]) == 99.0
    assert second["stop"] == 99.0


def test_the_watched_leg_follows_the_replace():
    rows = []
    b, client = _b(rows)
    b.enter("AAA", 100.0, {}, qty=100)
    second = [p for p in b.pending if p.get("half") == 2][0]
    old_leg = second["stop_leg"]
    # what the fill path does when it starts watching the leg
    b.exit_legs.append({"symbol": "AAA", "leg_id": old_leg, "kind": "stop", "qty": 50, "half": 2})
    watched = [r for r in b.exit_legs if r.get("leg_id") == old_leg]
    assert watched, [r.get("leg_id") for r in b.exit_legs]
    b.move_stop(second, 99.0)
    assert watched[0]["leg_id"] == second["stop_leg"], watched[0]
    assert watched[0]["replaced_from"] == old_leg


def test_a_fill_on_the_new_leg_is_recorded():
    """The new order holds the shares; a fill on it is the exit, and it used to be invisible."""
    rows = []
    b, client = _b(rows)
    b.enter("AAA", 100.0, {}, qty=100)
    second = [p for p in b.pending if p.get("half") == 2][0]
    first = [p for p in b.pending if p.get("half") == 1][0]
    client.fill_rest(first["order_id"], 50, 100.01)
    client.fill_rest(second["order_id"], 50, 100.01)
    b.reconcile()
    client.fill_leg(first["order_id"], "limit", 101.31)      # the target: the runner is born
    b.reconcile()
    b.move_stop(second, 100.01)                              # the runner's stop moves to the entry
    client.fill_leg(second["order_id"], "stop", 100.01)      # and fills there
    b.reconcile()
    runner = [c for c in b.closed if c.get("half") == 2]
    assert runner and runner[0]["rule"] == "breakeven", (runner, rows[-4:])


def test_a_refused_move_does_not_move_the_recorded_stop():
    rows = []
    b, client = _b(rows)
    b.enter("AAA", 100.0, {}, qty=100)
    second = [p for p in b.pending if p.get("half") == 2][0]
    before = second["stop"]
    client.patch_fail_times = 1
    ok = b.move_stop(second, 99.0)
    assert ok is False
    assert second["stop"] == before, "the engine believed a move the broker refused"


def test_a_replaced_leg_is_terminal_for_the_cancel_and_not_live_for_the_check():
    assert "replaced" in accounts_mod.TERMINAL
    assert "replaced" not in accounts_mod.NON_TERMINAL
