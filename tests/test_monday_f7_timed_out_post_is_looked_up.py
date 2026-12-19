"""F7 (SPEC v10 §6.9, §7.9): an order POST that times out is looked up before it is called not placed.

`AlpacaClient` answers a timeout or a dropped connection with status 0 and no body. Every POST read
that as "not placed", but the broker may have accepted the order before the answer was lost: a bracket
then filled with nothing in the engine's book, or an exit sold with no closed row. After a timeout the
order is asked for by its own `client_order_id`; found, it is booked as the order it is; not found, it
is not placed and the timeout is logged.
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

    def kinds(self):
        return [r.get("kind") or r.get("event") for _n, r in self.rows]


def account(name="A"):
    log = Log()
    client = fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG), None, log, clock=at, sleep=lambda s: None), client, log


def test_an_entry_the_broker_accepted_behind_a_timeout_is_booked():
    a, ca, log = account()
    ca.post_timeouts = ["accepted"]
    res = a.enter("AAA", 100.0, {}, qty=10)
    assert [o for o in ca.orders.values() if o.get("side") == "buy"], \
        "the fixture did not place the bracket behind the timeout"
    assert res["ok"] is True, "an order the broker holds was reported as not placed"
    assert a.entries.get("AAA", {}).get("fills"), "the filled bracket is missing from the engine's book"
    assert {r["kind"] for r in a.exit_legs if r["symbol"] == "AAA"} == {"stop", "target"}
    assert "order_post_timeout_found" in log.kinds()


def test_an_entry_that_never_reached_the_broker_is_not_placed_and_logged():
    a, ca, log = account()
    ca.post_timeouts = ["lost"]
    res = a.enter("AAA", 100.0, {}, qty=10)
    assert res["ok"] is False
    assert not ca.orders
    assert "AAA" not in a.entries or not a.entries["AAA"].get("fills")
    assert "order_post_timeout_not_placed" in log.kinds()
    lookups = [c for c in ca.calls if c[0] == "/v2/orders:by_client_order_id"]
    assert lookups, "the order was called not placed without being looked up"


def test_an_exit_sell_behind_a_timeout_is_booked_as_the_exit():
    a, ca, log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    ca.post_timeouts = ["accepted"]
    out = a.exit_position("AAA", "test", "close_below_ema9")
    assert out is not None and out.get("status") == "filled", out
    closed = [c for c in a.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1 and closed[0]["rule"] == "close_below_ema9"
    assert "AAA" not in a.entries


def test_every_order_the_account_posts_carries_a_client_order_id():
    """The lookup needs the id, so the re-protect and the protective sell carry one too."""
    a, ca, _log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.exit_legs = []
    a.adopt_exit_legs = lambda only=None: 0
    for leg in list(ca.orders.values()):
        if leg.get("parent_id"):
            leg["status"] = "canceled"
    ca.holds.clear()
    a.refresh()
    a._reprotect("AAA")
    a._unprotected("AAA", 1, 99.35, "test")
    assert ca.posted and all(p.get("client_order_id") for p in ca.posted), \
        [p for p in ca.posted if not p.get("client_order_id")]
