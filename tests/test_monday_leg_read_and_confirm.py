"""A failed read is not an absent order, and the confirmation must ask the broker.

Two engine defects of the same shape as the night's others: a failure used as evidence.

  * `cancel_leg` answered `None` for any failed read, and `cancel_exit_legs` dropped the leg as gone.
    `exit_position` then sold the whole position, the sell was refused because the leg still held the
    shares, and the leg was already forgotten - so nothing would try to cancel it before the close.
  * the 15:52 confirmation checked `positions` and `pending`, both the engine's own memory. A leg it
    had forgotten could not appear in either, and `status=open` does not return held legs anyway.
"""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
import test_monday_gr6_live_legs as gr6                            # noqa: E402  account(), at(), CFG

from monday import accounts as accounts_mod                        # noqa: E402
from monday.engine import MondayEngine                             # noqa: E402


def live_orders(client):
    return [o for o in client.orders.values()
            if o.get("status") in ("new", "accepted", "pending_new", "held", "partially_filled")]


# ---------------------------------------------------------------- the unreadable leg
def test_a_leg_whose_read_returns_500_stays_watched_and_no_sell_is_sent():
    a, ca, log = gr6.account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    leg = a.exit_legs[0]["leg_id"]
    real = a.read_order
    a.read_order = lambda oid: (None, 500) if oid == leg else real(oid)
    out = a.exit_position("AAA", "flat before the close", "time")
    a.read_order = real
    assert out is None, "a sell was posted for shares a leg may still be holding"
    assert [r["leg_id"] for r in a.exit_legs] == [leg], "the unreadable leg was dropped"
    assert any(r.get("kind") == "exit_blocked_by_live_legs" for _n, r in log.rows)
    assert not [o for o in ca.posted if o.get("side") == "sell"], ca.posted


def test_a_leg_whose_read_raises_stays_watched_and_no_sell_is_sent():
    a, ca, log = gr6.account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    leg = a.exit_legs[0]["leg_id"]
    real = a.read_order

    def boom(oid):
        if oid == leg:
            raise RuntimeError("connection reset")
        return real(oid)

    a.read_order = boom
    out = a.exit_position("AAA", "flat before the close", "time")
    a.read_order = real
    assert out is None, "a sell was posted for shares a leg may still be holding"
    assert [r["leg_id"] for r in a.exit_legs] == [leg]
    assert any(r.get("event") == "exit_leg_unreadable" for _n, r in log.rows)


def test_a_leg_the_broker_does_not_have_is_still_dropped():
    """The 404 case must keep working: an absent leg holds nothing, so the sell may proceed."""
    a, ca, log = gr6.account()
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    leg = a.exit_legs[0]["leg_id"]
    ca.orders.pop(leg, None)
    real = a.read_order
    a.read_order = lambda oid: (None, 404) if oid == leg else real(oid)
    out = a.exit_position("AAA", "flat before the close", "time")
    a.read_order = real
    a.refresh()
    assert out is not None, "an absent leg blocked the sell"
    assert not a.held()


# ---------------------------------------------------------------- the confirmation
def _engine(tmp_path, client):
    # GR-24's `check_config` refuses a config whose `accounts`, `session`, `rules` or `execution`
    # section is missing OR EMPTY, and this fixture carried `{}` for two of them: the refusal fired
    # on the fixture, not on the confirmation under test. The two sections are filled from
    # monday/config.json, which is the config this engine actually runs with.
    cfg = {"accounts": {"A": {"creds": "creds_a.json"}},
           "log_files": ["system.jsonl", "decisions.jsonl", "fills.jsonl"],
           "rules": dict(gr6.CFG),
           "execution": {"entry_order_type": "limit", "entry_limit_offset_cents": 1,
                         "time_in_force": "day", "extended_hours": False,
                         "commission_per_share": 0.005, "slippage_pct": 0.02,
                         "entry_window_sec": 10, "entry_post_window_sec": 60,
                         "entry_sample_sec": 0.5},
           "session": {"start_capital": 100000.0, "timezone": "America/New_York",
                       "preopen_at": "09:25", "entry_window_start": "09:39",
                       "entry_window_end": "15:30", "flat_by": "15:50", "confirm_by": "15:52",
                       "daily_stop_pct": 2.0},
           "books": {}, "inplay": {}}
    eng = MondayEngine(str(tmp_path), cfg=cfg, clients={"A": client}, clock=gr6.at)
    eng.attach_accounts()
    return eng


def test_a_broker_leg_the_engine_forgot_fails_the_confirmation(tmp_path):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    # a bracket whose parent and legs the engine knows nothing about
    code, resp = client.post("/v2/orders", {"symbol": "AAA", "qty": "5", "side": "buy",
                                            "type": "limit", "limit_price": "100.02",
                                            "order_class": "bracket",
                                            "take_profit": {"limit_price": "101.00"},
                                            "stop_loss": {"stop_price": "99.00"},
                                            "time_in_force": "day"})
    assert code == 200
    eng = _engine(tmp_path, client)
    rec = eng.confirm(gr6.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed", rec
    assert any(p.get("broker_orders") for p in rec["problems"]), rec["problems"]


def test_a_failed_orders_read_fails_the_confirmation(tmp_path):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    real = client.get
    client.get = lambda path, params=None, data=False: ((500, {"error": "boom"})
                                                        if path == "/v2/orders" else real(path, params, data))
    eng = _engine(tmp_path, client)
    rec = eng.confirm(gr6.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed"
    assert any(p.get("error") == "orders_unreadable" for p in rec["problems"]), rec["problems"]


def test_a_failed_positions_read_fails_the_confirmation(tmp_path):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    real = client.get
    client.get = lambda path, params=None, data=False: ((500, {"error": "boom"})
                                                        if path == "/v2/positions" else real(path, params, data))
    eng = _engine(tmp_path, client)
    rec = eng.confirm(gr6.at("15:52"))
    assert rec["kind"] == "close_confirmation_failed"
    assert any(p.get("error") == "positions_unreadable" for p in rec["problems"]), rec["problems"]


def test_a_clean_account_passes_the_confirmation(tmp_path):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    eng = _engine(tmp_path, client)
    rec = eng.confirm(gr6.at("15:52"))
    assert rec["kind"] == "close_confirmed" and not rec["problems"], rec
