"""EA-3: a reconciled fill doubled the quantity and halved the entry.

The engine writes the PLANNED quantity into the entry record at send. `reconcile` then did
`e["qty"] = e["qty"] + int(qty)` and `entry = sum(q*px)/e["qty"]`, so one fill of 100 shares became
qty 200 with an entry of half the price - every later P&L, R multiple and stop comparison on that
trade was computed from a position twice the size at half the cost.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 60, "cooldown_minutes": 30}


def at(hhmm="10:00"):
    from datetime import datetime
    return datetime.fromisoformat("2026-12-14T%s:00-05:00" % hhmm)


def _a(rows):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    return Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at), client


def test_one_fill_of_a_hundred_shares_is_a_hundred_shares():
    rows = []
    a, client = _a(rows)
    a.enter("AAA", 100.0, {}, qty=100)
    order = [p for p in a.pending if p.get("side") == "buy"][0]
    # what the engine writes at send: the PLANNED quantity, before any fill
    a.entries["AAA"] = {"qty": 100, "decision_ask": 100.0, "stop": 98.0, "target": 104.0}
    client.fill_rest(order["order_id"], 100, 100.02)
    a.reconcile()
    e = a.entries["AAA"]
    assert e["qty"] == 100, e
    assert e["entry"] == 100.02, e
    assert e.get("planned_qty") == 100, e


def test_two_partials_average_on_what_was_filled():
    rows = []
    a, client = _a(rows)
    a.enter("AAA", 100.0, {}, qty=100)
    order = [p for p in a.pending if p.get("side") == "buy"][0]
    # one fill already recorded, then the rest arrives on a later reconcile
    a.entries["AAA"] = {"qty": 100, "decision_ask": 100.0, "stop": 98.0, "target": 104.0,
                        "fills": [{"qty": 60, "px": 100.0, "t": "2026-12-14T15:00:00Z"}]}
    client.fill_rest(order["order_id"], 40, 101.0)
    a.reconcile()
    e = a.entries["AAA"]
    assert e["qty"] == 100, e
    assert e["entry"] == 100.4, e
