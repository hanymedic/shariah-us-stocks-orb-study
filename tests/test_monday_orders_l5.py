"""L5: the per-cycle cancel net fires, because the pending record now carries its cycle.

`reconcile` cancels a buy whose `p["cycle"]` is not the account's current cycle, and `end_of_cycle`
reports the buys whose `p["cycle"]` IS the current cycle. No pending record ever carried `cycle`: it
was written into the `entry_sent` log record, not into the order record built by `_after_post` or by
the second-half branch. So both halves of the net were dead code, and the only thing that cancelled
an unfilled entry was the entry watcher's thread - which dies with the process and does nothing if
its cancel call fails.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import monday_fakes as fakes          # noqa: E402

from test_monday_accounts import account, at   # noqa: E402


def _working_buy(client, acc, qty=10):
    """An entry that stays accepted at the broker, so it sits in pending like a real working order."""
    acc.cycle = 1
    acc.enter("AAA", 100.0, {}, qty=qty)
    assert acc.pending, "the fixture must leave an order working or this proves nothing"
    return acc.pending[0]


def test_a_pending_buy_carries_the_cycle_it_was_sent_in():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="never")
    acc, ca, log = account("A", client=client)
    p = _working_buy(client, acc)
    assert p.get("cycle") == 1, "the pending record carries no cycle, so both halves of the net are dead"


def test_a_buy_from_an_earlier_cycle_is_cancelled_and_leaves_pending():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="never")
    acc, ca, log = account("A", client=client)
    p = _working_buy(client, acc)
    order_id = p["order_id"]

    acc.cycle = 2
    acc.reconcile()
    assert order_id in ca.cancelled, (
        "an order from cycle 1 was still working in cycle 2 and nothing cancelled it: %r" % (ca.cancelled,))
    assert p.get("cancel_requested") is True

    acc.reconcile()                      # the broker now reports it cancelled
    assert not [x for x in acc.pending if x["order_id"] == order_id], (
        "the cancelled order is still in pending after two cycles")
    rows = [r for n, r in log.rows if n == "fills.jsonl" and r.get("order_id") == order_id]
    assert rows and rows[-1].get("status") == "canceled", rows
