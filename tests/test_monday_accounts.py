"""A and B as whole accounts: the orders, the split, the partial fill, the moved stop, the daily stop."""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account, entry_levels, limit_price, split_qty   # noqa: E402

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


def account(name="A", client=None, cfg=None):
    log = Log()
    client = client or fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG, **(cfg or {})), None, log, clock=at), client, log


def test_levels_and_limit_price_come_from_the_decision_ask():
    stop, target = entry_levels(100.0, CFG)
    assert (stop, target) == (99.35, 101.3)
    assert limit_price(100.0, CFG) == 100.02
    from monday.accounts import limit_quote
    assert limit_quote(100.0, CFG)["term"] == "percent"
    assert limit_quote(12.0, CFG)["term"] == "cap"
    assert limit_quote(40.0, CFG)["term"] == "cent_floor"


def test_b_splits_with_the_odd_share_in_the_second_half():
    assert split_qty(195) == (97, 98)
    assert split_qty(2) == (1, 1)


def test_a_sends_one_bracket_and_b_sends_a_bracket_and_a_stop_only_order():
    a, ca, _ = account("A")
    res = a.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=100)
    assert res["ok"] and len(ca.posted) == 1
    body = ca.posted[0]
    assert body["order_class"] == "bracket" and body["type"] == "limit"
    assert body["stop_loss"]["stop_price"] == "99.35" and body["take_profit"]["limit_price"] == "101.3"
    assert body["time_in_force"] == "day" and body["extended_hours"] is False
    b, cb, _ = account("B")
    b.enter("AAA", 100.0, {"cond": {"c1": True}}, qty=101)
    assert len(cb.posted) == 2
    first, second = cb.posted
    assert first["order_class"] == "bracket" and int(first["qty"]) == 50
    assert second["order_class"] == "oto" and int(second["qty"]) == 51
    assert "take_profit" not in second and second["stop_loss"]["stop_price"] == "99.35"


def test_a_partial_buy_is_cancelled_and_an_oco_carries_the_levels_from_the_average_fill():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, ca, log = account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=100)
    order = a.pending[0]["order_id"]
    # GR-8: the broker did not keep the bracket's legs for a partly filled parent, so the filled
    # shares have no stop and the engine must post one. `fill_partial` also puts the shares in the
    # position, which is what makes the OCO's sell legal at the broker.
    ca.fill_partial(order, 40, 100.01, kill_legs=True)
    a.reconcile()
    oco = [o for o in ca.posted if o.get("order_class") == "oco"]
    assert oco, "a partial entry must leave an OCO for what filled"
    assert int(oco[0]["qty"]) == 40
    assert float(oco[0]["stop_loss"]["stop_price"]) == pytest.approx(round(100.01 * 0.9935, 2))
    assert float(oco[0]["take_profit"]["limit_price"]) == pytest.approx(round(100.01 * 1.013, 2))
    kinds = [r.get("kind") for n, r in log.rows]
    assert "entry_partial_settled" in kinds


def test_b_moves_the_second_half_stop_to_the_entry_when_the_first_half_hits_the_target():
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b, cb, log = account("B", client=client)
    b.enter("AAA", 100.0, {}, qty=100)
    first = [p for p in b.pending if p.get("half") == 1][0]
    second = [p for p in b.pending if p.get("half") == 2][0]
    cb.fill_rest(first["order_id"], 50, 100.01)
    cb.fill_rest(second["order_id"], 50, 100.01)
    b.reconcile()
    cb.fill_leg(first["order_id"], "limit", 101.3)
    b.reconcile()
    assert b.entries["AAA"]["halves"][1]["at_target"] is True
    assert b.entries["AAA"]["halves"][2]["stop"] == pytest.approx(b.entries["AAA"]["entry"])
    patched = [p for p in cb.patched if p[1].get("stop_price")]
    assert patched and float(patched[-1][1]["stop_price"]) == pytest.approx(round(b.entries["AAA"]["entry"], 2))
    assert "b_second_half_stop_moved" in [r.get("kind") for n, r in log.rows]


def test_an_engine_exit_cancels_the_working_orders_before_it_sells():
    client = fakes.FakeAccountClient("A", prices={"AAA": (101.0, 101.02)})
    a, ca, _ = account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    leg_ids = set()
    for p in a.pending:
        leg_ids |= {l for l in p.get("legs") or []}
    a.exit_position("AAA", "test", "time")
    cancelled = set(ca.cancelled)
    assert leg_ids <= cancelled, (leg_ids, cancelled)
    assert any(o.get("side") == "sell" for o in ca.posted)


def test_the_daily_stop_is_per_account():
    ca = fakes.FakeAccountClient("A", equity=99000.0, cash=50000.0, prices={"AAA": (100.0, 100.02)})
    cb = fakes.FakeAccountClient("B", equity=97999.0, cash=50000.0, prices={"AAA": (100.0, 100.02)})
    a, _, _ = account("A", client=ca)
    b, _, _ = account("B", client=cb)
    for acc in (a, b):
        acc.refresh()
        acc.set_opening_equity(100000.0)          # both started the day at 100,000, so the floor is 98,000
    assert a.stop_level() == pytest.approx(98000.0) and b.stop_level() == pytest.approx(98000.0)
    assert a.daily_stop() is False and a.halted is False
    assert b.daily_stop() is True and b.halted is True


def test_a_fixed_stop_level_is_never_read_and_a_missing_percent_is_loud():
    """The percent is the rule; a level key is not a fallback for it.

    v04's $98,000 is 2% below a 100,000 start, not a second rule. If the percent is missing the
    session must fail rather than quietly use a level that means something else on a compounded
    account.
    """
    cfg = dict(CFG)
    cfg.pop("daily_stop_pct")
    cfg["daily_stop_level"] = 98000.0
    acc = Account("A", fakes.FakeAccountClient("A"), cfg, None, lambda n, r: None, clock=at)
    with pytest.raises(ValueError):
        acc.set_opening_equity(150000.0)
    with pytest.raises(ValueError):
        acc.stop_level()


def test_b_with_one_share_is_held_whole_under_as_rule():
    rows = []
    cfg = dict(CFG)
    client = fakes.FakeAccountClient("B", fill_mode="accepted")
    acc = Account("B", client, cfg, None, lambda name, rec: rows.append(rec))
    res = acc.enter("AAA", 100.0, {"rank": 1}, qty=1)
    assert res["ok"] is True
    orders = [o for o in client.posted if o["symbol"] == "AAA"]
    assert len(orders) == 1, "one share cannot be split into two orders"
    assert orders[0]["order_class"] == "bracket" and int(orders[0]["qty"]) == 1
    assert orders[0]["take_profit"]["limit_price"] and orders[0]["stop_loss"]["stop_price"]
    assert any(r.get("kind") == "b_single_share_held_whole" for r in rows)


def test_a_stop_alpaca_rejects_with_422_is_sold_at_once_and_logged_with_its_prices():
    rows = []
    cfg = dict(CFG)
    client = fakes.FakeAccountClient("B", fill_mode="accepted")
    client.patch_response = (422, {"message": "stop price must be below current price"})
    acc = Account("B", client, cfg, None, lambda name, rec: rows.append(rec))
    market = type("M", (), {"snapshot": lambda self, sym: {"bid": 99.5, "ask": 99.52, "last": 99.51}})()
    acc.market = market
    half = {"symbol": "AAA", "qty": 10, "stop": 90.0, "stop_leg": "leg-1"}
    assert acc.move_stop(half, 120.0) is False
    sells = [o for o in client.posted if o["side"] == "sell"]
    assert sells and sells[-1]["type"] == "market" and int(sells[-1]["qty"]) == 10
    rec = [r for r in rows if r.get("kind") == "stop_rejected_422"][-1]
    assert rec["stop_price"] == 120.0 and rec["bid"] == 99.5 and rec["ask"] == 99.52 and rec["last"] == 99.51


def test_the_live_daily_stop_is_two_percent_below_the_opening_equity():
    rows = []
    cfg = dict(CFG, daily_stop_pct=2.0)
    client = fakes.FakeAccountClient("A", equity=120000.0, cash=120000.0)
    acc = Account("A", client, cfg, None, lambda name, rec: rows.append(rec))
    level = acc.set_opening_equity(120000.0)
    assert level == pytest.approx(117600.0), "2% below the opening equity, not a fixed 98,000"
    assert acc.stop_level() == pytest.approx(117600.0)
    rec = [r for r in rows if r.get("kind") == "daily_stop_set"][-1]
    assert rec["opening_equity"] == 120000.0 and rec["pct"] == 2.0 and rec["level"] == 117600.0
    # the same rule at the replay's starting equity is the old 98,000, unchanged
    acc2 = Account("B", fakes.FakeAccountClient("B"), cfg, None, lambda n, r: None)
    assert acc2.set_opening_equity(100000.0) == pytest.approx(98000.0)


# ---------------------------------------------------------------- the five live defects
def test_a_stop_that_fills_at_the_broker_is_recorded_and_bans_re_entry():
    """A's bracket closes at the broker. Nothing in the engine saw that fill, so the trade was missing
    from fills.jsonl and from every report, the cooldown never started and the name could be bought
    again on the next signal."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    order = [p for p in a.pending if p.get("side") == "buy"][0]
    client.fill_rest(order["order_id"], 10, 100.01)
    a.reconcile()
    assert "AAA" in a.entries and a.entries["AAA"]["qty"] == 10

    client.fill_leg(order["order_id"], "stop", 99.36)
    a.reconcile()

    closed = [c for c in a.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1, a.closed
    assert closed[0]["rule"] == "stop" and closed[0]["exit"] == pytest.approx(99.36)
    assert closed[0]["qty"] == 10 and closed[0]["pnl"] < 0
    fills = [r for n, r in rows if n == "fills.jsonl" and r.get("leg") == "stop"]
    assert fills and fills[0]["symbol"] == "AAA" and fills[0]["fill"] == pytest.approx(99.36)
    assert "AAA" in a.stopped, "a stop at the broker is a stop: no re-entry on that name today"
    assert a.blocked.get("AAA"), "and the 30-minute cooldown starts from it"
    assert a.entries.get("AAA") is None, "the position is closed, so its entry state goes with it"
    assert any(r.get("kind") == "exit_leg_filled" for n, r in rows)


def test_a_target_that_fills_at_the_broker_is_recorded_as_a_target():
    """The same read covers the winning side: A's target leg filling at the broker was also invisible."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]
    client.fill_rest(order["order_id"], 10, 100.01)
    a.reconcile()
    client.fill_leg(order["order_id"], "limit", 101.31)
    a.reconcile()
    closed = [c for c in a.closed if c["symbol"] == "AAA"]
    assert len(closed) == 1 and closed[0]["rule"] == "target" and closed[0]["pnl"] > 0
    assert a.stopped == [], "a target is not a stop"
    assert a.blocked.get("AAA")


def test_the_levels_come_from_the_fill_and_the_bracket_legs_are_moved_to_them():
    """the owner's rule, 2026-12-12: the stop and target are the fill price's, not the decision ask's, so R
    is exactly 0.65% of what the position actually paid. The bracket is posted from the ask because
    its legs must exist before the fill is known, and the legs are moved when the fill is read."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.00, {}, qty=10)
    order = a.pending[0]
    ask_stop, ask_target = order["stop"], order["target"]
    client.fill_rest(order["order_id"], 10, 100.01)          # the fill is a cent above the ask
    a.reconcile()

    stop, target = entry_levels(100.01, CFG)
    assert stop != ask_stop and target != ask_target
    assert a.entries["AAA"]["stop"] == pytest.approx(stop)
    assert a.entries["AAA"]["target"] == pytest.approx(target)
    assert float(client.orders[order["stop_leg"]]["stop_price"]) == pytest.approx(stop)
    assert float(client.orders[order["target_leg"]]["limit_price"]) == pytest.approx(target)
    filled = [r for n, r in rows if r.get("kind") == "entry_filled"][-1]
    assert filled["fill_minus_ask_cents"] == pytest.approx(1.0)
    assert filled["levels_from"].startswith("the fill price")
    rec = [r for n, r in rows if r.get("kind") == "entry_levels_from_fill"][-1]
    assert rec["decision_ask"] == pytest.approx(100.0) and rec["fill"] == pytest.approx(100.01)
    assert rec["from_stop"] == pytest.approx(ask_stop) and rec["stop"] == pytest.approx(stop)


def test_a_partial_fill_anchors_the_levels_on_the_average_fill():
    """The one exception in the export: a partially filled buy anchors on the average fill price of
    what was actually bought."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.00, {}, qty=10)
    order = a.pending[0]["order_id"]
    ask_stop, ask_target = a.pending[0]["stop"], a.pending[0]["target"]
    client.fill_partial(order, 4, 100.01, kill_legs=True)
    a.reconcile()                                            # remainder cancelled, OCO for what filled

    oco = [o for o in client.posted if o.get("order_class") == "oco"][-1]
    stop = float(oco["stop_loss"]["stop_price"])
    target = float(oco["take_profit"]["limit_price"])
    assert stop == pytest.approx(round(100.01 * (1 - 0.0065), 2))
    assert target == pytest.approx(round(100.01 * 1.013, 2))
    assert stop != pytest.approx(ask_stop) and target != pytest.approx(ask_target)
    assert a.entries["AAA"]["stop"] == pytest.approx(stop)
    assert a.entries["AAA"]["target"] == pytest.approx(target)
    rec = [r for n, r in rows if r.get("kind") == "entry_partial_settled"][-1]
    assert rec["avg_fill"] == pytest.approx(100.01)


def test_seconds_to_fill_does_not_mix_the_et_stamp_with_the_utc_fill():
    """decision_ts is ET wall clock and the broker's filled_at is UTC. Subtracting them naive put
    about five hours into decisions.jsonl as evidence."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]
    client.fill_rest(order["order_id"], 10, 100.01)
    client.orders[order["order_id"]]["filled_at"] = "2026-12-14T15:00:02Z"     # 10:00:02 ET
    a.reconcile()
    rec = [r for n, r in rows if r.get("kind") == "entry_fill_measure"][-1]
    assert rec["seconds_to_fill"] == pytest.approx(2.0, abs=0.1)


def test_b_runner_stopped_at_its_entry_is_recorded_but_does_not_ban_re_entry():
    """The runner's stop sits at the entry price after the target, so a fill there is breakeven,
    the same exit the replay records, and it is not the -0.65% stop that bans re-entry for the day."""
    rows = []
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    b = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    b.enter("AAA", 100.0, {}, qty=100)
    first = [p for p in b.pending if p.get("half") == 1][0]
    second = [p for p in b.pending if p.get("half") == 2][0]
    client.fill_rest(first["order_id"], 50, 100.01)
    client.fill_rest(second["order_id"], 50, 100.01)
    b.reconcile()
    client.fill_leg(first["order_id"], "limit", 101.31)          # the target: the runner is born
    b.reconcile()
    assert b.entries["AAA"]["halves"][2]["at_target"] is True
    client.fill_leg(second["order_id"], "stop", 100.01)          # the runner stops at its entry
    b.reconcile()
    runner = [c for c in b.closed if c.get("half") == 2]
    assert runner and runner[0]["rule"] == "breakeven", runner
    assert b.stopped == [], "breakeven is not a stop-out: the name is not banned for the day"
    assert b.blocked.get("AAA"), "but the cooldown still starts"


class _Market:
    """Just enough market to answer the snapshot the rejection record carries."""

    def __init__(self, bid, ask, last):
        self.q = {"AAA": {"bid": bid, "ask": ask, "last": last}}

    def snapshot(self, sym):
        return self.q.get(sym)


def _entered_filled(patch_fail_times):
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at,
                sleep=lambda s: None)
    a.market = _Market(99.98, 100.01, 100.00)
    client.patch_fail_times = patch_fail_times
    a.enter("AAA", 100.00, {}, qty=10)
    order = a.pending[0]
    client.fill_rest(order["order_id"], 10, 100.01)
    a.reconcile()
    return a, client, rows, order


def test_a_rejected_replace_is_retried_once_and_the_retry_carries_the_fill_levels():
    """CL-9, approved by him 2026-12-12: if the replace is rejected, the old levels stay in force and
    the rejection is logged with the stop, the bid, the ask and the last trade. It is retried once; a
    retry that succeeds still lands the fill's levels."""
    a, client, rows, order = _entered_filled(patch_fail_times=1)
    stop, target = entry_levels(100.01, CFG)
    assert a.entries["AAA"]["stop"] == pytest.approx(stop)
    assert float(client.orders[order["stop_leg"]]["stop_price"]) == pytest.approx(stop)
    rej = [r for n, r in rows if r.get("kind") == "levels_adjustment_rejected"]
    assert len(rej) == 1 and rej[0]["http"] == 422 and rej[0]["attempt"] == 1
    assert rej[0]["bid"] == 99.98 and rej[0]["ask"] == 100.01 and rej[0]["last"] == 100.00
    assert rej[0]["wanted_level"] == pytest.approx(stop)
    assert rej[0]["kept_level"] != rej[0]["wanted_level"]
    assert not [r for n, r in rows if r.get("kind") == "levels_adjustment_failed"]
    assert not a.levels_unadjusted


def test_a_replace_rejected_twice_keeps_the_ask_legs_flags_the_trade_and_does_not_sell():
    """Two rejections: the position keeps the ask-based legs, which still protect it. It is flagged for
    the report and the position is NOT sold: his condition says an immediate sell is wrong."""
    a, client, rows, order = _entered_filled(patch_fail_times=2)
    ask_stop, ask_target = order["stop"], order["target"]
    assert a.entries["AAA"]["stop"] == pytest.approx(ask_stop)
    assert a.entries["AAA"]["target"] == pytest.approx(ask_target)
    assert float(client.orders[order["stop_leg"]]["stop_price"]) == pytest.approx(ask_stop)
    rej = [r for n, r in rows if r.get("kind") == "levels_adjustment_rejected"]
    assert [r["attempt"] for r in rej] == [1, 2]
    failed = [r for n, r in rows if r.get("kind") == "levels_adjustment_failed"]
    assert failed and failed[0]["http"] == [422, 422]
    assert a.levels_unadjusted and a.levels_unadjusted[0]["symbol"] == "AAA"
    assert not [c for c in client.calls if c[0] == "post" and (c[1] or {}).get("side") == "sell"], \
        "a rejected replace must never turn into a sell"
    assert a.entries["AAA"]["qty"] == 10, "the position is still tracked, not closed"
