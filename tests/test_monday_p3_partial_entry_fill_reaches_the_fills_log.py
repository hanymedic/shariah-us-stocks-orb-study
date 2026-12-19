"""P3: a partly filled entry writes its fill to fills.jsonl, once (SPEC v10 §6.8, §12).

A buy that filled in part and was then cancelled reached `_settle_partial`, which kept the filled
shares, put levels on them from the average fill and logged `entry_partial_settled` (or
`entry_partial_legs_live`) in decisions.jsonl - and wrote nothing to fills.jsonl. The only fills.jsonl
row for the order was the reconcile's `status: canceled` line with no quantity, so the fills log said
the session bought nothing for a position the account held. The settle now writes the fill row for
the filled quantity at its average price, once per order, whichever path settles it.
"""
import os
import sys
from datetime import datetime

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


def _entered(kill_legs=True):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    log = Log()
    a = Account("A", client, dict(CFG), None, log, clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    client.fill_partial(order, 3, 100.01, kill_legs=kill_legs)
    return a, client, log, order


def _buy_fills(log, order):
    return [r for n, r in log.rows
            if n == "fills.jsonl" and r.get("order_id") == order and r.get("side") == "buy"
            and r.get("qty") is not None]


def _assert_one_fill(log, order):
    rows = _buy_fills(log, order)
    assert len(rows) == 1, "fills.jsonl rows with a quantity for the partial entry: %r" % rows
    r = rows[0]
    assert float(r["qty"]) == 3.0 and float(r["fill"]) == 100.01, r
    assert r["planned_qty"] == 10 and r["symbol"] == "AAA" and r["account"] == "A", r
    assert r.get("partial") is True, r
    # the log sums to what the account holds: no second quantity row for the same order
    assert sum(float(x["qty"]) for x in rows) == float(a_qty(log)), rows


def a_qty(log):
    settled = [r for n, r in log.rows if r.get("kind") in ("entry_partial_settled", "entry_partial_legs_live")]
    assert len(settled) == 1, settled
    return settled[0]["filled_qty"]


def test_a_cancelled_parent_settled_with_an_oco_writes_its_fill():
    a, client, log, order = _entered(kill_legs=True)
    client.orders[order]["status"] = "canceled"
    a.reconcile()
    _assert_one_fill(log, order)
    a.reconcile()                      # a second read of the book records nothing twice
    _assert_one_fill(log, order)


def test_a_cancelled_parent_whose_legs_are_live_writes_its_fill():
    a, client, log, order = _entered(kill_legs=False)
    client.orders[order]["status"] = "canceled"
    a.reconcile()
    assert any(r.get("kind") == "entry_partial_legs_live" for _, r in log.rows)
    _assert_one_fill(log, order)


def test_a_working_partial_cancelled_by_reconcile_writes_its_fill():
    a, client, log, order = _entered(kill_legs=True)
    a.reconcile()                      # status partially_filled: the settle cancels the remainder
    _assert_one_fill(log, order)


def test_a_working_partial_cancelled_at_the_cycle_boundary_writes_its_fill():
    a, client, log, order = _entered(kill_legs=True)
    a.cancel_all("cycle_boundary", only=[order])
    _assert_one_fill(log, order)
