"""EA-14: an exit sold while a working buy's cancel was unconfirmed.

`exit_position` cancelled the symbol's working buys, read them once if the cancel was refused, and
dropped them from `pending` whether or not anything answered - then sold the position. A buy that may
still fill plus a sell is how an account goes short. The bracket legs it cancelled were not checked at
all. `cancel_exit_legs` in the same file already blocks the sell on an unconfirmed leg.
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


def test_no_sell_while_a_working_buy_cannot_be_confirmed_cancelled():
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    order = [p for p in a.pending if p.get("side") == "buy"][0]
    # the cancel is refused and the read that follows fails: nothing confirms the order is terminal
    client.delete = lambda path: (500, {"error": "boom"})
    client.get = lambda path, params=None, data=False: (500, {"error": "boom"})
    out = a.exit_position("AAA", "stop", "stop")
    assert out is None, out
    assert [p for p in a.pending if p.get("order_id") == order["order_id"]], \
        "the unconfirmed buy was forgotten"
    markets = [o for o in client.orders.values()
               if o.get("side") == "sell" and o.get("type") == "market"]
    assert markets == [], "a sell was sent around a buy that may still fill"
    assert [r for n, r in rows if r.get("kind") == "exit_blocked_by_unconfirmed_orders"]


def _blocked_account(rows, held=False):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    if held:
        # the position first, while the broker still answers: a refresh AFTER the failures would
        # leave `positions` empty, and the test would prove nothing about the sell
        client.positions = [{"symbol": "AAA", "qty": "10", "avg_entry_price": "100.0"}]
        a.refresh()
    client.delete = lambda path: (500, {"error": "boom"})
    client.get = lambda path, params=None, data=False: (500, {"error": "boom"})
    return a, client


def test_before_the_deadline_the_block_stands():
    rows = []
    a, client = _blocked_account(rows)
    assert a.exit_position("AAA", "stop", "stop") is None
    markets = [o for o in client.orders.values() if o.get("side") == "sell" and o.get("type") == "market"]
    assert markets == [], "a sell went out before the deadline around a buy that may still fill"


def test_at_the_deadline_the_sell_is_forced_and_recorded():
    """`run_session` attempts the flatten once: blocking there holds the position overnight."""
    rows = []
    # the position is held AND a working buy for it cannot be cancelled: the case that blocks
    a, client = _blocked_account(rows, held=True)
    a.exit_position("AAA", "flat before the close", "time", qty=10, force=True)
    forced = [r for n, r in rows if r.get("kind") == "forced_flatten_over_unconfirmed"]
    assert forced, [r.get("kind") for n, r in rows]
    assert forced[0]["orders_unconfirmed"], forced[0]
    markets = [o for o in client.orders.values() if o.get("side") == "sell" and o.get("type") == "market"]
    assert markets, "the flatten did not sell: the position is held overnight with no stop"


def test_the_session_clock_decides_it_blocked_at_1549_forced_at_1551(tmp_path):
    """The deadline is the engine's, not the caller's opinion: the same held position, two minutes.

    `run_session` flattens when `hhmm >= flat_by` and not before, so the account-side flag is only
    half the rule. Driven through the session clock, 15:49 must still block and 15:51 must sell.
    """
    import test_monday_engine as base
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    # a buy that is still working at the broker, and the shares it has already filled
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    assert a.pending, "the fixture has no working buy, so nothing could block"
    a.client.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0"}]
    a.refresh()
    a.client.delete = lambda path: (500, {"error": "boom"})
    a.client.get = lambda path, params=None, data=False: (500, {"error": "boom"})
    rows = []
    orig = a.log
    a.log = lambda name, rec: (rows.append((name, rec)), orig(name, rec))[1]

    def sells():
        return [o for o in a.client.orders.values()
                if o.get("side") == "sell" and o.get("type") == "market"]

    # 15:49: the session has not reached its flatten, so the engine does not sell this position at all
    a.clock = lambda: base.at("15:49")
    eng.on_minute(base.at("15:49"))
    kinds = [r.get("kind") for n, r in rows]
    assert sells() == [], "a sell went out before the session's flatten time: %r" % (sells(),)
    assert "forced_flatten_over_unconfirmed" not in kinds, kinds
    # and an exit that does try at 15:49 - a stop - still blocks rather than selling around the buy
    assert a.exit_position("S001", "stop", "stop") is None
    kinds = [r.get("kind") for n, r in rows]
    assert "exit_blocked_by_unconfirmed_orders" in kinds, kinds
    assert sells() == [], "the stop sold around a buy that may still fill"

    # 15:51: the flatten deadline. The forced attempt goes out around the unconfirmed buy, and then the
    # shares cannot be freed - the bracket's own legs are unconfirmed and this fixture's broker answers
    # 500 to every read, including /v2/positions, so no free quantity can be measured - and FL-2 sells
    # nothing and escalates with an alert.
    #
    # Changed 2026-12-14: this block used to assert that a sell went out at 15:51. FL-2, installed in
    # accounts.py 44d8e69f (b42b61b, on the host at 23:52), replaced the blind sell at the deadline with
    # "sell the shares the broker itself says are free", and answers zero when there is no measurement,
    # because the only size the engine could pick without one is the whole position - the oversell.
    # The sell-what-is-free case is pinned in
    # tests/test_monday_fl_flatten_under_live_legs.py::test_the_flatten_sells_only_the_shares_the_broker_says_are_free.
    # What this file pins is the deadline: the attempt is made and recorded, not silently skipped.
    a.clock = lambda: base.at("15:51")
    eng.on_minute(base.at("15:51"))
    forced = [r for n, r in rows if r.get("kind") == "forced_flatten_over_unconfirmed"]
    assert forced and forced[0]["orders_unconfirmed"], forced
    blocked = [r for n, r in rows if r.get("kind") == "exit_blocked_by_live_legs"]
    assert blocked and blocked[-1]["alert"] is True and blocked[-1]["free_to_sell"] == 0, blocked
    assert sells() == [], "no free quantity: a sell here would be sized by the engine, not the broker"
