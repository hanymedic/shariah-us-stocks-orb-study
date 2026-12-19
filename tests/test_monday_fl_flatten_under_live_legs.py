"""FL-1..FL-3: the flatten under legs the broker will not confirm are gone.

The defect this file pins: at the flatten `cancel_exit_legs` asks the broker to cancel the position's
own stop and target and then reads each leg once. A broker that accepts the DELETE but has not yet
retired the order - an asynchronous cancel, a lagging read, a 500 on the read - answers "still live",
`exit_position` logs `exit_blocked_by_live_legs` and sends nothing, and the position is held past the
close. Because the next cycle's re-protect posts a fresh leg for the same shares, retrying the flatten
never gets any closer: the leg count grows and the position stays.

Three behaviours are pinned here:
  FL-1  the reads after an accepted DELETE are bounded, not one: a cancel that lands inside the budget
        still lets the flatten sell.
  FL-2  if it has not landed by the end of the budget the flatten sells the shares the broker itself
        says are free, and what it cannot sell is recorded as a failed flatten with an alert, never as
        a quiet return.
  FL-3  the cycle after a failed flatten does not re-arm a leg for that symbol.
The in-session rule is unchanged: an exit before the flatten still refuses to sell around a leg whose
state is unknown.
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


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


class Broker(fakes.FakeAccountClient):
    """The fake account with the three broker behaviours this defect needs to be expressible.

    reflect_after   the cancellation appears in the order store after this many order reads (0: at
                    once, as a healthy broker answers). Until it appears the order is still live and
                    still holds the shares, which is what an asynchronous cancel looks like.
    delete_code     what DELETE answers (500: the broker refuses it, so the state is unknown).
    sell_code       what a market sell answers (403: the broker refuses to sell shares a live order
                    holds, which is the safety net the flatten relies on).
    qty_available   what /v2/positions reports as free; None means the broker does not report it.
    """

    def __init__(self, *a, reflect_after=0, delete_code=200, sell_code=None, qty_available=None,
                 go_short=None, read_fails=False, vanish=False, **kw):
        super().__init__(*a, **kw)
        self.go_short = go_short
        self.read_fails = read_fails          # the order read answers 500 until the cancel lands
        self.vanish = vanish                  # ... and then the broker has no such order at all
        self.reflect_after = reflect_after
        self.delete_code = delete_code
        self.sell_code = sell_code
        self.qty_available = qty_available
        self._pending_cancel = {}

    def available(self, sym):
        """What the broker will let this account sell: its own answer, when the test sets one."""
        if self.qty_available is not None:
            return float(self.qty_available)
        return super().available(sym)

    def get(self, path, params=None, data=False):
        if not data and path == "/v2/positions":
            code, rows = super().get(path, params, data)
            if code == 200 and self.qty_available is not None:
                for p in rows:
                    p["qty_available"] = str(self.qty_available)
            return code, rows
        if not data and path.startswith("/v2/orders/"):
            oid = path.rsplit("/", 1)[-1]
            if oid in self._pending_cancel:
                seen = self._pending_cancel[oid]
                self.calls.append((path, dict(params or {})))
                if seen < self.reflect_after:
                    self._pending_cancel[oid] = seen + 1
                    if self.read_fails:
                        return 500, {"error": "internal server error"}
                    return 200, dict(self.orders[oid])          # still live, still holding the shares
                self._pending_cancel.pop(oid, None)
                if self.vanish:
                    self.orders.pop(oid, None)                  # the broker has forgotten the order
                    return 404, {"error": "no such order"}
                o = self.orders[oid]
                o["status"] = "canceled"
                self._release_group(o)
                return 200, dict(o)
        return super().get(path, params, data)

    def delete(self, path):
        if self.delete_code != 200:
            self.cancelled.append(path.rsplit("/", 1)[-1])
            return self.delete_code, {"error": "internal server error"}
        order_id = path.rsplit("/", 1)[-1]
        o = self.orders.get(order_id)
        if not o:
            return 404, {"error": "no such order"}
        if o.get("status") in ("filled", "canceled", "rejected", "expired"):
            return 422, {"error": "order is not cancelable", "status": o.get("status")}
        self.cancelled.append(order_id)
        self._pending_cancel.setdefault(order_id, 0)           # a second DELETE does not restart it
        return 200, dict(o)

    def post(self, path, body):
        if self.sell_code and (body.get("side") or "").lower() == "sell" \
                and body.get("type") == "market":
            self.posted.append(dict(body))
            return self.sell_code, {"error": "insufficient qty available for order"}
        code, resp = super().post(path, body)
        if self.go_short and (body.get("side") or "").lower() == "sell" and body.get("type") == "market":
            # the broker let the sell through and the leg's shares are gone too: what an accepted
            # oversell looks like afterwards, a short position
            left = [pos for pos in self.positions if pos["symbol"] == body["symbol"]]
            if left:
                left[0]["qty"] = str(-self.go_short)
            else:
                self.positions.append({"symbol": body["symbol"], "qty": str(-self.go_short),
                                       "avg_entry_price": "100.0", "current_price": "100.0",
                                       "market_value": "0", "unrealized_pl": "0",
                                       "unrealized_plpc": "0"})
        return code, resp


class Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec

    def kinds(self):
        return [r.get("kind") or r.get("event") for _, r in self.rows]

    def of(self, kind):
        return [r for _, r in self.rows if (r.get("kind") or r.get("event")) == kind]


def account(client, hhmm="15:49"):
    log = Log()
    sleeps = []
    clock = [hhmm]
    acc = Account("A", client, dict(CFG), None, log,
                  clock=lambda: at(clock[0]), sleep=sleeps.append)
    client.set_prices({"AAA": (100.0, 100.02)})
    acc.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=100)     # filled: 100 shares, stop and target
    assert acc.refresh()[0] and acc.positions, "the fixture needs a held position"
    assert acc.exit_legs, "the fixture needs the position's own legs watched"
    return acc, log, sleeps, clock


def cycle(acc, clock, hhmm):
    """One session cycle as the engine runs it at and after the flatten minute."""
    clock[0] = hhmm
    acc.refresh()
    acc.reconcile()                     # reads every leg, and re-protects an unprotected position
    return acc.flatten_all("flat_by_1550")


def test_a_cancel_that_lands_on_the_third_read_still_flattens():
    """FL-1. The broker accepts the cancel and retires the order on the third read: the position sells.

    On the bytes before FL-1 the single read sees a live leg, `cancel_exit_legs` calls it unconfirmed,
    and `exit_position` returns without a sell - the position is still held at the end of the day.
    """
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=3)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert not acc.positions, "the flatten sold the position"
    sells = [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    assert len(sells) == 1 and int(sells[0]["qty"]) == 100
    assert "exit" in log.kinds()
    assert "exit_blocked_by_live_legs" not in log.kinds()


def test_the_read_budget_after_an_accepted_delete_is_capped():
    """FL-1's hard cap: a leg the broker never retires costs a bounded number of reads, not a wait."""
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6)
    acc, log, sleeps, clock = account(client)
    acc.cancel_exit_legs("AAA")
    legs = len(acc.exit_legs)
    assert legs == 2
    assert len(sleeps) == legs * 4, "four waits between five reads per leg, and no more"
    assert sum(sleeps) <= legs * 1.0
    assert len(log.of("exit_leg_unconfirmed")) == legs


def test_the_flatten_sells_only_the_shares_the_broker_says_are_free():
    """FL-2. Part of the position is held by a leg that never confirms: that part is not sold."""
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6, qty_available=40)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert [(p["symbol"], float(p["qty"])) for p in acc.positions] == [("AAA", 60.0)]
    sells = [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    assert len(sells) == 1 and int(sells[0]["qty"]) == 40
    row = log.of("exit_sold_available_under_live_legs")
    assert row and row[0]["alert"] is True and row[0]["free_to_sell"] == 40
    assert "AAA" in acc.flatten_blocked, "the shares that could not be sold are on record"


def test_a_flatten_that_cannot_free_the_shares_is_recorded_as_a_failed_flatten():
    """FL-2. Nothing can be sold: the flatten says so with an alert, and no sell is invented.

    The sell is not sent at all here - the broker reports no free shares - so this is the escalation
    side of FL-2: the record is loud, and the account is left in a state an operator can see.
    """
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6, qty_available=0)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert [float(p["qty"]) for p in acc.positions] == [100.0]
    assert not [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    row = log.of("exit_blocked_by_live_legs")
    assert row and row[-1]["alert"] is True and row[-1]["free_to_sell"] == 0
    assert acc.flatten_blocked["AAA"]["legs"], "the legs that held the shares are named"


def test_a_broker_that_does_not_report_a_free_quantity_sells_nothing():
    """FL-2 without a measurement: no qty_available means no sell, not the whole position.

    A positions payload with no `qty_available` while a live leg holds the shares is the one case
    where the engine, rather than the broker, would size the order - and the only size it could pick
    is the whole position, which is the oversell. The answer is zero: the flatten blocks, escalates,
    and names the legs.
    """
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6)   # no qty_available
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert not [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    assert [float(p["qty"]) for p in acc.positions] == [100.0]
    row = log.of("exit_blocked_by_live_legs")
    assert row and row[-1]["alert"] is True and row[-1]["free_to_sell"] == 0
    assert not log.of("exit_sold_available_under_live_legs")
    assert acc.flatten_blocked["AAA"]["legs"], "the legs that held the shares are named"


def test_a_sell_the_broker_refuses_at_the_flatten_is_an_alert_not_a_quiet_return():
    """FL-2's other half: the broker reports free shares and then refuses the sell."""
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=3, sell_code=403,
                    qty_available=100)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert [float(p["qty"]) for p in acc.positions] == [100.0]
    row = log.of("flatten_sell_refused")
    assert row and row[0]["alert"] is True and row[0]["http"] == 403
    assert "AAA" in acc.flatten_blocked


def _blocked_flatten():
    """A flatten that cannot confirm its legs and cannot sell, then loses the legs for good.

    Cycle 1: every order read answers 500, so the legs are unconfirmed and nothing can be sold. The
    next read finds the broker has forgotten them, which is the state in which the position is both
    uncovered and blocked - the only state in which re-protecting it would re-arm the loop.
    """
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=6, qty_available=0,
                    read_fails=True, vanish=True)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    assert "AAA" in acc.flatten_blocked and acc.flatten_blocked["AAA"]["legs"]
    log.rows.clear()
    return acc, log, client, clock


def test_the_cycle_after_a_failed_flatten_does_not_re_arm_a_leg():
    """FL-3. Re-protecting a symbol the flatten could not free is what makes the loop endless.

    The cycle after the failed flatten reads the legs, finds them cancelled, and would re-protect the
    position - posting a fresh OCO that holds the same shares for the next flatten to trip over. On
    the bytes before FL-3 that is exactly what happens: one more live leg per cycle, and the position
    still held at the close. The legs are emptied here rather than timed, because the point is what
    the guard does once the broker has retired them.
    """
    acc, log, client, clock = _blocked_flatten()
    client.orders.clear()                   # the broker has forgotten the legs it never confirmed
    acc.exit_legs = []
    clock[0] = "15:51"
    acc.refresh()
    acc.reconcile()
    kinds = log.kinds()
    assert "position_unprotected" in kinds, "the exposure is still recorded"
    assert "reprotect_suppressed_flatten_blocked" in kinds
    assert not log.of("reprotect"), "no fresh leg is posted"
    assert not [b for b in client.posted if b.get("order_class") == "oco"]
    assert [float(p["qty"]) for p in acc.positions] == [100.0], "still held, and still on record"


def test_a_confirmation_still_records_the_exposure_the_flatten_left_behind():
    """FL-3 against the confirmation's suppression: the confirmation's guard wins and the run fails.

    The confirmation does not post orders either, and it keeps its own list of positions it found
    uncovered. A flatten-blocked symbol has to reach that list: if the flatten's guard ran first the
    confirmation would report a clean book over a position nobody covered.
    """
    acc, log, client, clock = _blocked_flatten()
    client.orders.clear()
    acc.exit_legs = []
    acc.confirming = True                   # the confirmation's process, as the installed change sets it
    clock[0] = "15:52"
    acc.refresh()
    acc.reconcile(cancel=False)             # the confirmation reads and books, it does not cancel
    kinds = log.kinds()
    assert "reprotect_suppressed_confirmation" in kinds
    assert not log.of("reprotect_suppressed_flatten_blocked"), "the confirmation's guard answers first"
    assert [e["symbol"] for e in acc.suppressed_protection] == ["AAA"]
    assert not [b for b in client.posted if b.get("order_class") == "oco"]


def test_a_sell_the_broker_lets_through_under_a_live_leg_is_recorded_as_a_short():
    """FL-2's assumption, checked: the broker does not hold the shares back and the account goes short."""
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6, qty_available=100,
                    go_short=100)
    acc, log, sleeps, clock = account(client)
    cycle(acc, clock, "15:50")
    row = log.of("flatten_oversold")
    assert row and row[0]["alert"] is True and row[0]["position_now"] < 0
    assert "AAA" in acc.flatten_blocked
    log.rows.clear()
    clock[0] = "15:51"
    acc.refresh()
    acc.reconcile()
    assert not log.of("reprotect"), "a short is not protected with a sell stop"
    assert not [b for b in client.posted if b.get("order_class") == "oco"]


def test_an_in_session_exit_still_refuses_to_sell_around_an_unconfirmed_leg():
    """The rule that is NOT changed: before the flatten, an unknown leg still stops the sell."""
    client = Broker("A", prices={"AAA": (100.0, 100.02)}, reflect_after=10 ** 6, qty_available=0)
    acc, log, sleeps, clock = account(client)
    clock[0] = "14:00"
    acc.refresh()
    out = acc.exit_position("AAA", "stop hit", "stop")           # force=False: the session's own exit
    assert out is None
    assert not [b for b in client.posted if b.get("side") == "sell" and b.get("type") == "market"]
    assert log.of("exit_blocked_by_live_legs")
    assert not getattr(acc, "flatten_blocked", None)
