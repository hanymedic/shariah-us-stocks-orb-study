"""L32: the cycle boundary is set once, before it is read, and the buys it names are cancelled.

Three defects, one mechanism. `acc.cycle` was assigned inside `_entries`, which runs after
`reconcile` has already compared the working orders against it, so a buy rested one cycle past its
minute; `_entries` returns before that assignment outside 09:39-15:30, so from 15:30 to the close
nothing advanced the number and the boundary net was inert; and `end_of_cycle()`'s return was dropped
at the call site, so the method that was supposed to enforce the boundary enforced nothing.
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


def resting_account(name="A", symbols=("AAA", "BBB")):
    """An account whose buys rest at the broker instead of filling on the post."""
    client = fakes.FakeAccountClient(name, prices={s: (100.0, 100.02) for s in symbols},
                                     fill_mode="rest")
    log = Log()
    acc = Account(name, client, dict(CFG), None, log, clock=at)
    return acc, client, log


def test_end_of_cycle_names_the_buys_an_earlier_cycle_left_working():
    acc, client, _ = resting_account()
    acc.cycle = 40
    first = acc.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=10)
    assert first["ok"] and acc.pending, "the fixture must leave a working buy"
    sent = acc.pending[0]["cycle"]
    assert sent == 40, "an entry carries the cycle that sent it"

    # inside its own cycle nothing is stale: it has its ten-second window
    assert acc.end_of_cycle() == []

    # the next cycle: it survived the boundary, so it is named and cancelled
    acc.cycle = 41
    assert acc.end_of_cycle() == [first["order_id"]]
    left = acc.cancel_all("cycle_boundary", only=acc.end_of_cycle())
    assert left == [] and acc.pending == []
    assert client.cancelled and client.cancelled[0] == first["order_id"]


def test_cancel_all_with_only_leaves_the_other_orders_alone():
    acc, client, _ = resting_account()
    acc.cycle = 40
    a = acc.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=10)
    b = acc.enter("BBB", 100.0, {"cond": {"c1": True}}, qty=10)
    assert a["ok"] and b["ok"]
    keep = [p for p in acc.pending if p["order_id"] == b["order_id"]]
    assert keep, "both buys must be working for this test to mean anything"

    acc.cancel_all("cycle_boundary", only=[a["order_id"]])
    assert [p["order_id"] for p in acc.pending] == [b["order_id"]]


def test_a_buy_the_broker_already_filled_is_recorded_not_cancelled_out_from_under_it():
    acc, client, log = resting_account()
    acc.cycle = 40
    a = acc.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=10)
    assert a["ok"]
    client.fill_rest(a["order_id"], 10, 100.02)     # the fill lands before the boundary cancel
    acc.cycle = 41
    left = acc.cancel_all("cycle_boundary", only=acc.end_of_cycle())
    assert left == []
    fills = [rec for name, rec in log.rows
             if name == "fills.jsonl" and rec.get("order_id") == a["order_id"]]
    assert fills and fills[0]["fill"] == 100.02, "the fill is recorded, not cancelled out from under it"


def test_the_cycle_number_is_current_before_reconcile_and_after_the_entry_window(tmp_path):
    """The number reconcile compares against must be this cycle's, set before reconcile reads it.

    Old code set it inside `_entries`, which runs after reconcile - so reconcile compared against the
    previous cycle's number and a buy rested a minute too long - and skipped the assignment entirely
    outside 09:39-15:30, so from 15:30 the number froze and the boundary net never fired again.
    """
    import test_monday_engine as base
    eng, cfg, symbols = base.build(tmp_path)
    seen = []
    for name, acc in list(eng.accounts.items()):
        acc.reconcile = (lambda n=name, a=acc: seen.append((n, getattr(a, "cycle", None))))

    eng.on_minute(base.at("10:00"))
    assert eng.state["minutes"] == 1
    assert dict(seen) == {"A": 1, "B": 1}, seen

    seen.clear()
    eng.on_minute(base.at("15:31"))
    assert eng.state["minutes"] == 2
    assert dict(seen) == {"A": 2, "B": 2}, "after the entry window the number must still advance"
