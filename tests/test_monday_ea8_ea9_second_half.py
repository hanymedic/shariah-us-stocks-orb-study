"""EA-8 and EA-9: the second half's 422 path sold shares that did not exist, without a symbol.

`enter` posts B's second half as a stop-only BUY, and on a 422 it called
`_unprotected(sym, second, stop, ...)` - which posts a MARKET SELL for the second half's quantity.
Those shares were never bought: the buy is the order that was refused. And the halves built in
`reconcile` carried no `symbol`, so `move_stop`'s protective call posted `{"symbol": null}`.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 60, "cooldown_minutes": 30, "time_in_force": "day"}


def at(hhmm="10:00"):
    from datetime import datetime
    return datetime.fromisoformat("2026-12-14T%s:00-05:00" % hhmm)


def test_a_refused_second_half_buy_posts_no_sell(tmp_path):
    rows = []
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    # the second post is the stop-only second half: refuse it
    real_post = client.post
    calls = {"n": 0}

    def post(path, body):
        calls["n"] += 1
        if calls["n"] == 2:
            return 422, {"error": "insufficient buying power"}
        return real_post(path, body)
    client.post = post
    b.enter("AAA", 100.0, {}, qty=100)
    # the bracket's stop legs are sells too; the defect is a MARKET sell posted for shares that
    # were never bought
    sells = [o for o in client.orders.values()
             if o.get("side") == "sell" and o.get("type") == "market"]
    assert sells == [], "a sell was posted for shares that were never bought: %r" % (
        [(o.get("symbol"), o.get("qty")) for o in sells],)
    events = [r for n, r in rows if r.get("kind") == "second_half_refused"]
    assert events, [r.get("kind") for n, r in rows]


def test_the_halves_carry_their_symbol(tmp_path):
    rows = []
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    b.enter("AAA", 100.0, {}, qty=100)
    second = [p for p in b.pending if p.get("half") == 2][0]
    client.fill_rest(second["order_id"], 50, 100.01)
    b.reconcile()
    half = b.entries["AAA"]["halves"][2]
    assert half.get("symbol") == "AAA", half


def test_a_protective_sell_without_a_symbol_is_refused_by_the_engine(tmp_path):
    rows = []
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    before = len(client.posted)
    assert b._unprotected(None, 50, 99.0, "test") is False
    assert len(client.posted) == before, "a sell with no symbol reached the broker"
    assert [r for n, r in rows if r.get("event") == "unprotected_without_symbol"]
