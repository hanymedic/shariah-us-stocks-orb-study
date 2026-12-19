"""F5 (SPEC v10 §7.14): a leg the broker cancelled because its OCO partner filled is not a lost leg.

A bracket's stop and target are one-cancels-other. When the target fills, the broker cancels the stop.
`_check_exit_legs` reads the watched legs in order - the stop first - so it found the stop `canceled`
with no cancel of the engine's own, raised `leg_lost_unattributed` with an alert, and re-protected a
position that had just exited normally. The cancelled sibling of a filled leg is the fill, not a loss:
the fill is booked and no alert is raised.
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


def account(name):
    log = Log()
    client = fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG), None, log, clock=at), client, log


def test_a_target_fill_on_a_whole_bracket_raises_no_lost_leg():
    a, ca, log = account("A")
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    parent = a.entries["AAA"]["fills"][0]["order_id"]
    ca.fill_leg(parent, "limit", 101.30)          # the target fills, the broker cancels the stop
    a.refresh()
    a.adopt_exit_legs = lambda only=None: 0       # the list read adds nothing this cycle
    posted = len(ca.posted)
    a._check_exit_legs()

    assert "leg_lost_unattributed" not in log.kinds(), "a normal target exit raised a lost-leg alert"
    closed = [c for c in a.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1 and closed[0]["rule"] == "target"
    assert closed[0]["exit"] == pytest.approx(101.30)
    assert len(ca.posted) == posted, "a position that exited normally was re-protected"


def test_b_first_half_target_fill_raises_no_lost_leg_and_arms_the_runner():
    b, cb, log = account("B")
    b.enter("AAA", 100.0, {}, qty=10)
    b.refresh()
    h1 = b.entries["AAA"]["halves"][1]
    cb.fill_leg(h1["order_id"], "limit", 101.30)  # half 1 out at its target; half 2 still held
    b.refresh()
    assert b.held().get("AAA"), "the runner should still be held"
    b._check_exit_legs()

    assert "leg_lost_unattributed" not in log.kinds(), "half 1's normal target exit raised a lost-leg alert"
    assert "reprotect" not in log.kinds()
    assert b.entries["AAA"]["halves"][2]["at_target"] is True, "the runner was not armed"
    assert [c["rule"] for c in b.closed if c["symbol"] == "AAA"] == ["target"]


def test_a_cancel_with_no_filled_partner_is_still_a_lost_leg():
    """The alert stays for what it is for: a leg taken by something other than the engine or its OCO."""
    a, ca, log = account("A")
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    stop_leg = next(r["leg_id"] for r in a.exit_legs if r["kind"] == "stop")
    ca.orders[stop_leg]["status"] = "canceled"    # cancelled at the broker; the target is still live
    a.adopt_exit_legs = lambda only=None: 0
    a._check_exit_legs()
    assert "leg_lost_unattributed" in log.kinds()
