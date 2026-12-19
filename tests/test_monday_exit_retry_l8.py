"""L8: an exit sell that does not fill inside the wait is not dropped.

`exit_position` posts the market sell and waits (`await_fill`). If the order was not `filled` when the
wait ended, the code logged a `fills.jsonl` row and returned: the order was never added to
`self.pending`, so `reconcile` never read it again, and `blocked` and `stopped` were not set because
both sat inside `if status == "filled"`. The position stayed open while the engine believed it had
exited, and the next cycle sold the same shares again.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import monday_fakes as fakes          # noqa: E402

from test_monday_accounts import account   # noqa: E402

SELL_ID = "ord-sell-slow"


class _AcceptedThenFilled(fakes.FakeAccountClient):
    """The broker accepts the market sell, keeps it working through the wait, then fills it."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.sell_reads = 0

    def post(self, path, body):
        if body.get("side") == "sell" and body.get("type") == "market":
            self.posted.append(dict(body))
            o = {"id": SELL_ID, "symbol": body["symbol"], "side": "sell", "type": "market",
                 "qty": body.get("qty"), "status": "accepted", "filled_qty": "0",
                 "filled_avg_price": None, "legs": []}
            self.orders[SELL_ID] = o
            return 200, dict(o)
        return super().post(path, body)

    def get(self, path, params=None, data=False):
        if path == "/v2/orders/%s" % SELL_ID:
            self.sell_reads += 1
            o = dict(self.orders[SELL_ID])
            if self.sell_reads > 6:          # the wait is six reads; it fills on the reconcile after
                o.update({"status": "filled", "filled_qty": o["qty"], "filled_avg_price": "101.00"})
                self.orders[SELL_ID] = dict(o)
            return 200, o
        return super().get(path, params, data)


def _account_with_a_position(name="A"):
    client = _AcceptedThenFilled(name, prices={"AAA": (100.9, 101.0)})
    acc, ca, log = account(name, client=client)
    acc.sleep = lambda *_a, **_k: None        # the wait is six reads; do not sleep through them
    acc.enter("AAA", 100.0, {}, qty=10)
    acc.refresh()
    assert acc.held().get("AAA"), "the fixture must hold a position or there is nothing to exit"
    return acc, ca, log


def test_an_unfilled_exit_is_kept_pending_and_completed_by_reconcile():
    acc, ca, log = _account_with_a_position()
    acc.cycle = 3
    out = acc.exit_position("AAA", "target", "target")

    assert out and out.get("status") != "filled", "the fixture must not fill inside the wait"
    sells = [p for p in acc.pending if p.get("side") == "sell"]
    assert sells, "the unfilled exit was dropped: nothing in pending will ever complete it"
    assert sells[0]["order_id"] == SELL_ID
    assert sells[0]["rule"] == "target"
    assert sells[0].get("cycle") == 3

    acc.reconcile()                            # the broker now reports it filled
    closed = [c for c in acc.closed if c["symbol"] == "AAA"]
    assert closed, "the reconciled fill did not close the position"
    assert closed[-1]["exit"] == 101.00 and closed[-1]["rule"] == "target"
    assert closed[-1].get("reconciled") is True
    assert acc.blocked.get("AAA"), "the cooldown must start from the fill"
    assert not [p for p in acc.pending if p["order_id"] == SELL_ID]


def test_a_reconciled_stop_exit_bans_re_entry():
    acc, ca, log = _account_with_a_position()
    acc.cycle = 4
    acc.exit_position("AAA", "stop", "stop")
    acc.reconcile()
    assert "AAA" in acc.stopped, "a stop that fills on reconcile must still ban re-entry"
