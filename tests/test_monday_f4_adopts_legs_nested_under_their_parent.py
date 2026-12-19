"""F4 (SPEC v10 §7.14): the broker's exit legs are adopted where Alpaca puts them.

`adopt_exit_legs` asks for the order list with `nested=true`. Alpaca then returns a bracket as ONE row,
the buy parent, with its stop and target inside `legs`; the legs are not rows of their own. The
adoption read only the top level and skipped every buy, so the legs of a filled bracket were never
adopted: a fresh process called a protected position unprotected and posted a second sell for shares
the bracket already held, and a target that filled while nobody watched was never booked. The test
fake answered with a flat list, which is why nothing saw it. The fake now answers nested on request.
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
        return [r.get("kind") for _n, r in self.rows]


def nested_client(name="A"):
    c = fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    c.nest_legs = True
    return c


def account(name="A", client=None):
    log = Log()
    client = client or nested_client(name)
    return Account(name, client, dict(CFG), None, log, clock=at), client, log


def test_the_fake_rolls_the_legs_up_under_their_parent():
    """The fixture's own shape: what the broker returns for nested=true."""
    a, ca, _log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    code, rows = ca.get("/v2/orders", {"status": "all", "limit": 500, "direction": "desc", "nested": "true"})
    assert code == 200 and len(rows) == 1, rows
    assert rows[0]["side"] == "buy" and rows[0]["status"] == "filled"
    assert {l["type"] for l in rows[0]["legs"]} == {"stop", "limit"}


def test_a_fresh_process_adopts_the_legs_nested_under_a_filled_buy():
    a, ca, _log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    assert a.held().get("AAA"), "the entry did not fill"
    before = len(ca.posted)

    fresh, _c, flog = account(client=ca)
    fresh.refresh()
    fresh._check_exit_legs()

    kinds = {r.get("kind") for r in fresh.exit_legs if r.get("symbol") == "AAA"}
    assert {"stop", "target"} <= kinds, fresh.exit_legs
    assert "position_unprotected" not in flog.kinds()
    assert len(ca.posted) == before, "a fresh process posted a second sell for shares the bracket holds"


def test_a_nested_target_that_filled_unwatched_is_booked():
    a, ca, _log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    parent = a.entries["AAA"]["fills"][0]["order_id"]
    a.entries["AAA"]["fills"][0]["t"] = "2026-12-14T15:00:05Z"
    leg = ca.fill_leg(parent, "limit", 101.30)
    leg["filled_at"] = "2026-12-14T15:20:00Z"
    a.refresh()

    fresh, _c, flog = account(client=ca)
    fresh.entries = dict(a.entries)
    fresh.refresh()
    fresh.adopt_exit_legs()

    closed = [c for c in fresh.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1, "the target that filled under its parent was never booked"
    assert closed[0]["rule"] == "target"
    assert closed[0]["exit"] == pytest.approx(101.30)
    assert "AAA" not in fresh.entries
