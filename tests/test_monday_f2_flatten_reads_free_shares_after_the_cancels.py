"""F2 (SPEC v09 §7.11 FL-2): the flatten sells the shares the broker says are free NOW.

The defect: `_free_to_sell` read `qty_available` from the positions read at the top of the cycle,
taken while every leg still held the shares. One of B's legs never confirmed its cancel, the others
did, and the broker then said the other half was free - but the flatten read the old 0, sold
nothing and left the whole position held into the close.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_fl_flatten_under_live_legs as T               # noqa: E402

from monday.accounts import Account                              # noqa: E402


class LiveBroker(T.Broker):
    """`qty_available` is the broker's live answer: the position less what each live leg holds. One
    leg's cancel never lands; every other cancel lands at once."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.stuck = set()

    def get(self, path, params=None, data=False):
        code, rows = super().get(path, params, data)
        if not data and path == "/v2/positions" and code == 200:
            for p in rows:
                p["qty_available"] = str(self.available(p["symbol"]))
        return code, rows

    def delete(self, path):
        oid = path.rsplit("/", 1)[-1]
        code, body = super().delete(path)
        if oid not in self.stuck and oid in self._pending_cancel:
            self._pending_cancel.pop(oid)
            o = self.orders[oid]
            o["status"] = "canceled"
            self._release_group(o)
        return code, body

    def held_for_sell(self, sym):
        # per leg, as the broker holds them: a live leg holds its own quantity
        return sum(float(h["qty"]) for gid, h in self.holds.items()
                   if h["symbol"] == sym and self._group_live(gid))


def test_the_flatten_sells_what_the_cancels_freed_not_what_the_cycle_read():
    client = LiveBroker("B", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6)
    log = T.Log()
    clock = ["15:49"]
    acc = Account("B", client, dict(T.CFG), None, log, clock=lambda: T.at(clock[0]),
                  sleep=lambda s: None)
    acc.enter("AAA", 100.0, {"cond": {}}, qty=100)
    acc.refresh()
    acc.reconcile()
    assert [float(p["qty_available"]) for p in acc.positions] == [0.0], "every leg holds its half"
    runner = next(r["leg_id"] for r in acc.exit_legs if r["half"] == 2)
    client.stuck = {runner}

    clock[0] = "15:50"
    acc.refresh()
    acc.reconcile()
    acc.flatten_all("flat_by_1550")

    sells = [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    assert [int(b["qty"]) for b in sells] == [50], "the first half's 50 shares were free and not sold"
    row = log.of("exit_sold_available_under_live_legs")
    assert row and row[0]["free_to_sell"] == 50
    assert [float(p["qty"]) for p in client.positions] == [50.0]
    assert acc.flatten_blocked["AAA"]["legs"] == [runner], "the stuck leg's shares are on record"


def test_a_fresh_read_that_fails_is_no_free_quantity():
    client = LiveBroker("B", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6)
    log = T.Log()
    acc = Account("B", client, dict(T.CFG), None, log, clock=lambda: T.at("15:50"),
                  sleep=lambda s: None)
    acc.enter("AAA", 100.0, {"cond": {}}, qty=100)
    acc.refresh()
    acc.positions[0]["qty_available"] = "100"         # an old answer the broker no longer gives
    client.fail.add("positions")
    assert acc._free_to_sell("AAA") == 0.0
