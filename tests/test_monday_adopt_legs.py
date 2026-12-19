"""2026-12-14: adopting the broker's exit legs, refusing to cancel protection it cannot replace,
and keeping B's halves apart when a position is re-protected.

What happened live: `exit_legs` starts empty in a new process, so the guard read a protected position
as unprotected, posted a second sell for shares an order already held, and took a 403 every minute
while the portal published no target. And `_reprotect` posted one OCO for the whole position, which
collapsed B's split - B's PEP sold all 146 shares at the first target and the runner never existed.
SPEC v08 section 7: the entry is split in two, an odd share goes to the second half, the first half
exits at the target, the second half runs on its stop, a 1-minute close below EMA9 or VWAP, or 15:50.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account, split_qty                   # noqa: E402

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


class FilledVisibleClient(fakes.FakeAccountClient):
    """The paper broker returns filled orders on status=all; this fake filters them out, so a test
    that needs a fill the engine never watched adds it back here rather than changing the shared fake."""

    def get(self, path, params=None, data=False):
        code, body = super().get(path, params, data)
        if path == "/v2/orders" and str((params or {}).get("status") or "").lower() == "all":
            seen = {o.get("id") for o in body}
            extra = [dict(o) for o in self.orders.values()
                     if str(o.get("status") or "").lower() == "filled" and o.get("id") not in seen]
            body = list(body) + extra
        return code, body


def account(name="A", client=None, cfg=None):
    log = Log()
    client = client or fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG, **(cfg or {})), None, log, clock=at), client, log


# ---------------------------------------------------------------- adoption
def test_a_fresh_process_adopts_the_brokers_legs_and_posts_nothing():
    """The live defect: a new process knew no leg ids, so the guard posted a second sell for shares
    the broker had already reserved and took a 403 every minute."""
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
    assert "exit_legs_adopted" in flog.kinds()
    assert "reprotect" not in flog.kinds()
    assert "position_unprotected" not in flog.kinds()
    assert len(ca.posted) == before, "a fresh process posted an order it should not have"
    assert fresh.entries["AAA"]["target"] > 0, "the adopted target is not in the book the portal reads"


def test_reprotect_refuses_when_the_shares_are_held_by_an_order_it_cannot_see():
    a, ca, log = account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    # the broker always reports qty_available; with the bracket live it is zero
    ca.positions[0]["qty_available"] = "0"
    before = len(ca.posted)

    fresh, _c, flog = account(client=ca)
    fresh.refresh()
    fresh.adopt_exit_legs = lambda only=None: 0        # the broker list is unreadable this cycle
    ok = fresh._reprotect("AAA")

    assert ok is False
    assert "reprotect_refused_shares_held" in flog.kinds()
    assert len(ca.posted) == before, "it cancelled and re-posted protection it could not replace"


# ---------------------------------------------------------------- B's halves
def b_with_halves(client, qty=85, entry=100.0, stop=99.35, target=101.30):
    """B holding one position as two halves, as the entry path records them."""
    b, cb, log = account("B", client=client)
    first, second = split_qty(qty)
    cb.positions = [{"symbol": "AAA", "qty": str(qty), "avg_entry_price": str(entry),
                     "qty_available": str(qty), "market_value": str(qty * entry)}]
    b.refresh()
    b.entries["AAA"] = {"symbol": "AAA", "entry": entry, "qty": qty, "stop": stop, "target": target,
                        "halves": {1: {"symbol": "AAA", "qty": first, "entry": entry, "stop": stop,
                                       "target": target, "open": True, "at_target": False,
                                       "stop_leg": None, "target_leg": None},
                                   2: {"symbol": "AAA", "qty": second, "entry": entry, "stop": stop,
                                       "target": target, "open": True, "at_target": False,
                                       "stop_leg": None, "target_leg": None}}}
    return b, cb, log


def test_the_odd_share_goes_to_the_second_half():
    assert split_qty(85) == (42, 43)
    assert split_qty(146) == (73, 73)


def test_reprotect_keeps_b_halves_apart():
    b, cb, log = b_with_halves(fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.adopt_exit_legs = lambda only=None: 0
    ok = b._reprotect("AAA")

    assert ok is True
    posted = [p for p in cb.posted if p.get("side") == "sell"]
    assert len(posted) == 2, posted
    first, second = split_qty(85)
    oco = [p for p in posted if p.get("order_class") == "oco"]
    stops = [p for p in posted if p.get("order_class") != "oco"]
    assert len(oco) == 1 and len(stops) == 1, posted
    assert float(oco[0]["qty"]) == first, "the first half is the one that exits at the target"
    assert "take_profit" in oco[0] and "stop_loss" in oco[0]
    assert float(stops[0]["qty"]) == second, "the odd share belongs to the runner"
    assert "take_profit" not in stops[0] and stops[0].get("type") == "stop"
    assert stops[0].get("stop_price") == "%.2f" % 99.35
    # the halves carry their new leg ids, so a fill on the first half's target can still be tied to
    # the runner and move its stop to the entry
    assert b.entries["AAA"]["halves"][1]["target_leg"]
    assert b.entries["AAA"]["halves"][2]["stop_leg"]
    assert b.entries["AAA"]["halves"][2]["target_leg"] is None


def test_the_guard_asks_a_runner_only_for_its_stop():
    b, cb, log = b_with_halves(fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.entries["AAA"]["halves"][1]["open"] = False
    b.entries["AAA"]["halves"][1]["at_target"] = True
    b.entries["AAA"]["halves"][2]["at_target"] = True
    b.exit_legs = [{"symbol": "AAA", "leg_id": "leg-1", "kind": "stop", "qty": 43, "half": 2}]
    b.adopt_exit_legs = lambda only=None: 0
    b.read_order = lambda leg_id: ({"id": leg_id, "status": "new", "type": "stop"}, 200)
    before = len(cb.posted)
    b.ensure_protected()
    assert len(cb.posted) == before, "the guard put a target back on a runner"


# ---------------------------------------------------------------- exits the engine did not see
def test_a_filled_sell_the_engine_never_watched_is_recorded():
    a, ca, log = account(client=FilledVisibleClient("A", prices={"AAA": (100.0, 100.02)}))
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    # F3: the broker stamps every fill, and an unwatched sell is this position's exit only when it
    # filled in today's session after the entry did. The fake stamps neither, so the test does.
    a.entries["AAA"]["fills"][0]["t"] = "2026-12-14T15:00:05Z"
    ca.orders["sell-1"] = {"id": "sell-1", "symbol": "AAA", "side": "sell", "type": "limit",
                           "qty": "10", "filled_qty": "10", "filled_avg_price": "101.30",
                           "filled_at": "2026-12-14T15:20:00Z",
                           "status": "filled", "order_class": "oco", "legs": []}
    ca.positions = []
    a.refresh()

    fresh, _c, flog = account(client=ca)
    fresh.entries = dict(a.entries)
    fresh.refresh()
    fresh.adopt_exit_legs()

    assert "AAA" not in fresh.entries, "a closed position stayed in the engine's own book"
    closed = [c for c in fresh.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1
    assert closed[0]["rule"] == "target"
    assert closed[0]["exit"] == pytest.approx(101.30)
    assert fresh.realized == pytest.approx((101.30 - closed[0]["entry"]) * 10)
