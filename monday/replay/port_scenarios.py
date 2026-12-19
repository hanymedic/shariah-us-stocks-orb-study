#!/usr/bin/env python3
"""Porting the 20 v06 replay scenarios onto MondayEngine: the harness seam, proven.

What is done here: the four seams wired exactly as the live builder gave them, and one cycle of
the Monday engine driven through them, with the chain verified. That is the part the port needs
from the engine; what is left is per-scenario data and assertions (see STATE below).

    python3 -m monday.replay.port_scenarios --smoke

STATE: the 20 scenarios in engine/harness/scenarios.py are written in Friday's vocabulary - a
state.json with pending/blotter/entries, and checks on decisions.jsonl kinds such as
cancel_returned_filled or entry_partial_settled. MondayEngine has its own state (books, ledger,
missed, entrywatch, accounts) and its own event names. So the port is not an adapter over the
same data: each scenario has to be re-expressed in Monday's terms, and its checks rewritten
against Monday's log. The seam below is what makes that mechanical rather than exploratory.

Two data-shape facts found while wiring it, both of which silently break a port:
  bars carry vw as well as o/h/l/c/v, and t in the API's own format;
  ReplayMarket.load() takes the completed bars and the quotes for one minute, and its last trade
  follows the bid unless a trade is supplied.
"""
import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.engine import MondayEngine            # noqa: E402
from monday.history import SimBrokerClient        # noqa: E402
from monday.marketdata import ReplayMarket        # noqa: E402

ET = ZoneInfo("America/New_York")


def build(home, cfg, symbols, now, cash=100000.0):
    """The four seams: clients, clock, home/log_dir, market. Nothing else is replaced."""
    market = ReplayMarket(set(symbols), now_fn=lambda: now)
    clients = {"A": SimBrokerClient("A", cash=cash), "B": SimBrokerClient("B", cash=cash)}
    engine = MondayEngine(home, cfg=cfg, market=market, clients=clients, clock=lambda: now,
                          sleep=lambda s: None)
    engine.attach_accounts()
    return engine, market, clients


def bar(t, o, h, l, c, v, vw=None):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v, "vw": vw if vw is not None else (h + l + c) / 3.0}


def smoke(cfg_path=None, minute="15:50:27"):
    """One cycle at 15:50 through the seams, then verify the chain."""
    cfg = json.load(open(cfg_path or os.path.join(ROOT, "monday", "config.json")))
    home = tempfile.mkdtemp(prefix="port-")
    now = datetime(2026, 12, 11, *[int(x) for x in minute.split(":")[:2]], 27, tzinfo=ET)
    symbols = ["MSFT", "QQQ"]
    engine, market, clients = build(home, cfg, symbols, now)
    engine.preopen(now, provided={"symbols": symbols})
    bars = {s: [bar("2026-12-11T15:49:00-05:00", 440.0, 441.0, 439.0, 440.5, 1000),
                bar("2026-12-11T15:50:00-05:00", 440.5, 441.0, 440.0, 440.6, 900)]
            for s in symbols}
    market.load(bars, {s: (440.4, 440.6) for s in symbols}, minute=now)
    engine.on_minute(now)
    ok, records, detail = engine.chain.verify()
    return {"home": home, "records": records, "chain_ok": ok, "log_files": sorted(os.listdir(engine.log_dir))}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--run", action="store_true", help="run the ported scenarios")
    ap.add_argument("--config", default=None)
    a = ap.parse_args(argv)
    if a.run:
        rows = run_port()
        out = os.path.join(ROOT, "out")
        os.makedirs(out, exist_ok=True)
        json.dump(rows, open(os.path.join(out, "port_scenarios.json"), "w"), indent=1)
        return 0 if all(r["ok"] for r in rows) else 1
    if a.smoke:
        out = smoke(a.config)
        print(json.dumps(out, indent=1))
        return 0 if out["chain_ok"] else 1
    print(__doc__)
    return 0




# --------------------------------------------------------------------------------------------
# The ported scenarios.
#
# Each one is a v06 scenario re-expressed against the Monday engine's own components and its own
# event names, driven through the same fakes its own tests use. A scenario passes only when the
# Monday engine produces the behaviour the v06 scenario existed to pin.
# --------------------------------------------------------------------------------------------
sys.path.insert(0, os.path.join(ROOT, "tests"))

# the engine's rule since v04: the daily stop is a percentage of the session's opening equity, and
# there is no fixed level key for it to drift against (config.json carries daily_stop_pct 2.0)
CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3, "time_in_force": "day",
       "commission_per_share": 0.005, "slippage_pct": 0.02, "cooldown_minutes": 30}


def _at(hhmm="10:00"):
    return datetime(2026, 12, 14, int(hhmm[:2]), int(hhmm[3:]), tzinfo=ET)


class _Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec

    def kinds(self):
        return [r.get("kind") for _n, r in self.rows]

    def events(self):
        return [r.get("event") for _n, r in self.rows]


def _account(name="A", client=None, cfg=None):
    import monday_fakes as fakes
    from monday.accounts import Account
    log = _Log()
    client = client or fakes.FakeAccountClient(name, prices={"AAA": (100.0, 100.02)})
    return Account(name, client, dict(CFG, **(cfg or {})), None, log, clock=_at), client, log


class _FlakyStatus:
    """A client whose next order read fails with a 500, the way a transient broker error does."""

    def __init__(self, inner):
        self.inner = inner
        self.fail_next = True

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def get(self, path, params=None, data=False):
        if path.startswith("/v2/orders/") and self.fail_next:
            self.fail_next = False
            return 500, {"message": "internal error (scripted)"}
        return self.inner.get(path, params, data)


def sc_partial_fill_settlement():
    """A partly filled entry, cancelled at its deadline: the filled shares carry the average fill's
    levels (§6.4, §6.8), in both states the broker can leave the bracket in.

    M3: the scenario used to edit the order dict alone, so the position, the held shares and the legs
    never changed, and it then required an OCO - which the engine (GR-8) rightly does not post while
    the bracket's legs are still live, since a second sell for the same shares is refused. It now
    drives the fake's broker-side partial fill and checks each state: legs gone -> an OCO for what
    filled; legs live -> no second sell, and the live legs moved to the average fill's levels.
    """
    import monday_fakes as fakes
    from monday.accounts import entry_levels
    stop, target = entry_levels(100.01, CFG)
    out = []
    for kill in (True, False):
        client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
        a, ca, log = _account("A", client=client)
        a.enter("AAA", 100.0, {}, qty=100)
        order = a.pending[0]["order_id"]
        ca.fill_partial(order, 40, 100.01, kill_legs=kill)
        ca.orders[order]["status"] = "canceled"          # the watcher cancelled it at the deadline
        a.reconcile()
        oco = [o for o in ca.posted if o.get("order_class") == "oco"]
        if kill:
            ok = ("entry_partial_settled" in log.kinds() and len(oco) == 1
                  and int(oco[0]["qty"]) == 40
                  and abs(float(oco[0]["stop_loss"]["stop_price"]) - stop) < 1e-9
                  and abs(float(oco[0]["take_profit"]["limit_price"]) - target) < 1e-9)
            out.append((ok, "legs gone: oco qty %s, stop %s, target %s" % (
                int(oco[0]["qty"]) if oco else None,
                oco[0]["stop_loss"]["stop_price"] if oco else None,
                oco[0]["take_profit"]["limit_price"] if oco else None)))
        else:
            live = [o for o in ca.orders.values() if o.get("side") == "sell"
                    and o.get("status") in ("new", "accepted", "held", "pending_new")]
            stops = [float(o["stop_price"]) for o in live if o.get("type") == "stop"]
            limits = [float(o["limit_price"]) for o in live if o.get("type") == "limit"]
            ok = ("entry_partial_legs_live" in log.kinds() and not oco
                  and stops == [stop] and limits == [target])
            out.append((ok, "legs live: oco %d, live stop %s, live target %s" % (
                len(oco), stops, limits)))
    return all(o for o, _d in out), "; ".join(d for _o, d in out) + " (want %s / %s)" % (stop, target)


def sc_cancel_then_sell():
    """A half-filled buy still working, then an engine exit: the remainder is cancelled first."""
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", prices={"AAA": (101.0, 101.02)}, fill_mode="accepted")
    a, ca, log = _account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.orders[order].update({"status": "partially_filled", "filled_qty": "5",
                             "filled_avg_price": "100.0"})
    ca.positions.append({"symbol": "AAA", "qty": "5", "avg_entry_price": "100.0",
                         "current_price": "101.0", "market_value": "505.0",
                         "unrealized_pl": "5.0", "unrealized_plpc": "0.01"})
    a.refresh()
    ca.cancelled.clear()
    ca.posted.clear()
    out = a.exit_position("AAA", "test", "time")
    sells = [o for o in ca.posted if (o.get("side") or "").lower() == "sell"]
    ok = (bool(out) and bool(ca.cancelled) and bool(sells)
          and float(out.get("qty") or 0) == 5.0)
    return ok, "cancelled %d, sells %d, sold qty %s, fill %s" % (
        len(ca.cancelled), len(sells), (out or {}).get("qty"), (out or {}).get("fill"))


def sc_daily_stop_cancels_working():
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", equity=97000.0, cash=97000.0,
                                     prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, ca, log = _account("A", client=client)
    a.refresh()
    a.set_opening_equity(100000.0)
    hit = a.daily_stop()
    kinds = log.kinds()
    ok = hit and a.halted and "daily_stop" in kinds and "cancel_all" in kinds
    return ok, "halted %s, kinds %s" % (a.halted, [k for k in kinds if k])


def sc_status_error_keeps_the_order():
    import monday_fakes as fakes
    inner = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, _ca, log = _account("A", client=inner)
    a.client = _FlakyStatus(inner)
    a.enter("AAA", 100.0, {}, qty=10)
    a.reconcile()
    ok = bool(a.pending) and "order_status_unavailable" in log.events()
    return ok, "pending %d, events %s" % (len(a.pending), [e for e in log.events() if e])


def sc_fills_record_filled_qty():
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", prices={"AAA": (101.0, 101.02)})
    a, ca, log = _account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.exit_position("AAA", "test", "time")
    fills = [r for n, r in log.rows if n == "fills.jsonl" and r.get("side") == "sell"]
    ok = bool(fills) and float(fills[0]["qty"]) == 10 and "planned_qty" in fills[0]
    return ok, "fills %s" % ([{k: r.get(k) for k in ("qty", "planned_qty", "fill")} for r in fills[:1]])


def sc_cooldown_after_reconciled_exit():
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", prices={"AAA": (101.0, 101.02)})
    a, ca, log = _account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.exit_position("AAA", "test", "time")
    # M3: EA-50 stamps the cooldown with seconds, from the broker's fill time when it gives one
    # (§4.5), as an ISO time - not the old "HH:MM" this scenario still compared against
    sells = [o for o in ca.orders.values() if o.get("side") == "sell" and o.get("status") == "filled"]
    want = (sells[-1].get("filled_at") if sells else None) or _at().isoformat()
    from monday import marketdata as _md
    got = a.blocked.get("AAA")
    ok = got is not None and _md.parse_iso(got) == _md.parse_iso(want)
    return ok, "blocked %s, exit filled %s" % (a.blocked, want)


def sc_stop_ban_after_execution():
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", prices={"AAA": (99.0, 99.02)})
    a, ca, log = _account("A", client=client)
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.exit_position("AAA", "stop hit", "stop")
    ok = "AAA" in a.stopped and a.blocked.get("AAA") is not None
    return ok, "stopped %s, blocked %s" % (a.stopped, a.blocked)


def sc_flatten_1550():
    import monday_fakes as fakes
    client = fakes.FakeAccountClient("A", prices={"AAA": (440.4, 440.5)})
    a, ca, log = _account("A", client=client)
    a.enter("AAA", 440.0, {}, qty=10)
    a.refresh()
    out = a.flatten_all("flat_by_1550")
    closed = a.closed[-1] if a.closed else {}
    ok = bool(out) and closed.get("rule") == "time" and closed.get("exit") == 440.4
    return ok, "closed %s" % ({k: closed.get(k) for k in ("symbol", "exit", "rule", "pnl")},)




def _engine(tmp=None):
    """The engine-level recipe: their own build(), so the port drives the same session as their tests."""
    import tempfile
    import test_monday_engine as T
    return T, T.build(tmp or tempfile.mkdtemp(prefix="port-"))


def sc_halted_name_not_bought():
    from datetime import timedelta
    import monday_fakes as fakes
    T, (eng, cfg, symbols) = _engine()
    eng.assets = {"S001": {"symbol": "S001", "tradable": True, "status": "active", "halted": True}}
    eng.assets_at = T.at("10:00")
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = T.at("10:00")
    bars = fakes.rising_bars(T.DAY)
    last = bars[-1]["c"]
    T.feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(T.DAY, px=500.0, step=0.0)},
                  {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                   "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    posted = [o for o in eng.accounts["A"].client.posted if o["symbol"] == "S001"]
    rej = [json.loads(x) for x in open(os.path.join(eng.log_dir, "rejections.jsonl"))]
    ok = not posted and any("halted" in r.get("failed", []) for r in rej)
    return ok, "orders %d, rejected %s" % (len(posted), [r.get("failed") for r in rej][:2])


def _signal_minute(last_vol):
    from datetime import timedelta
    import monday_fakes as fakes
    T, (eng, cfg, symbols) = _engine()
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = T.at("10:00")
    bars = fakes.rising_bars(T.DAY, last_vol=last_vol)
    last = bars[-1]["c"]
    T.feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(T.DAY, px=500.0, step=0.0)},
                  {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                   "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    return eng


def sc_entry_7_of_7():
    eng = _signal_minute(3000)
    sent = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    sent = [r for r in sent if r.get("kind") == "entry_sent" and r.get("symbol") == "S001"]
    ok = bool(sent) and all((sent[0].get("conditions") or {}).values())
    return ok, "entry_sent %d, conditions %s" % (len(sent), (sent[0].get("conditions") if sent else None))


def sc_rejection_6_of_7():
    """Six of seven must produce no order.

    Monday logs a rejection for a guard refusal, not for a condition that simply does not hold, so
    the v06 assertion "a rejection row exists" has no Monday equivalent and is not invented here:
    what is asserted is what the scenario exists to pin, that no order is sent.
    """
    eng = _signal_minute(1000)
    posted = [o for o in eng.accounts["A"].client.posted if o["symbol"] == "S001"]
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    sent = [r for r in rows if r.get("kind") == "entry_sent" and r.get("symbol") == "S001"]
    near = [r for r in rows if r.get("kind") == "near_miss" and r.get("symbol") == "S001"]
    minute = [r for r in rows if r.get("kind") == "near_miss_minute"]
    ok = (not posted and not sent and bool(near) and near[0].get("failed") == "c5"
          and near[0].get("score") == 6 and bool(minute))
    return ok, "orders %d, near_miss %s, minute total %s" % (
        len(posted), [(r.get("symbol"), r.get("failed")) for r in near][:2],
        minute[0].get("total") if minute else None)




def _fire(names=("S001", "S002", "S003"), fill_mode="immediate", max_positions=None):
    """The cheapest ready-to-fire recipe, from their own 7/7 test, for one or more names."""
    from datetime import timedelta
    import monday_fakes as fakes
    T, (eng, cfg, symbols) = _engine()
    if max_positions is not None:
        cfg["rules"]["max_positions"] = max_positions
        eng.books.cfg["max_positions"] = max_positions
        eng.cfg["rules"]["max_positions"] = max_positions
    for n in ("A", "B"):
        eng.clients[n].fill_mode = fill_mode
    eng.state["vol_base"] = {n: {"09:59": 1000.0} for n in list(names) + ["QQQ"]}
    now = T.at("10:00")
    bars = {n: fakes.rising_bars(T.DAY) for n in names}
    bars["QQQ"] = fakes.rising_bars(T.DAY, px=500.0, step=0.0, last_vol=1000)
    quotes = {n: (round(bars[n][-1]["c"] - 0.01, 2), round(bars[n][-1]["c"] + 0.01, 2),
                  now - timedelta(seconds=5)) for n in names}
    quotes["QQQ"] = (499.9, 500.1, now - timedelta(seconds=5))
    T.feed_minute(eng, "10:00", bars, quotes, now)
    return eng


def _rows(eng, name):
    p = os.path.join(eng.log_dir, name)
    return [json.loads(x) for x in open(p)] if os.path.exists(p) else []


def sc_slots_count_a_working_buy():
    """A buy that is working, not filled, still holds its slot: the third name is refused."""
    eng = _fire(fill_mode="accepted")
    rej = [r for r in _rows(eng, "rejections.jsonl") if r.get("symbol") == "S003"]
    working = [o for o in eng.accounts["A"].client.posted if (o.get("side") or "") == "buy"]
    ok = len(working) >= 2 and any("max_positions" in (r.get("failed") or []) for r in rej)
    return ok, "working buys %d, S003 rejected %s" % (len(working), [r.get("failed") for r in rej][:2])


def sc_accepted_buys_hold_slots():
    """Every buy comes back accepted and none fills: the engine must not send a third."""
    eng = _fire(fill_mode="accepted")
    buys = [o for o in eng.accounts["A"].client.posted if (o.get("side") or "") == "buy"]
    ok = len(buys) == 2
    return ok, "buys sent %d for 3 candidates, positions %d" % (len(buys), len(eng.accounts["A"].positions))


def sc_deployment_cap_is_total():
    """Two positions already at market take deployment to 40%: the next entry is refused."""
    from datetime import timedelta
    import monday_fakes as fakes
    T, (eng, cfg, symbols) = _engine()
    # three slots, so the slot guard cannot bind first: this scenario is about the money cap
    eng.cfg["rules"]["max_positions"] = 3
    acc = eng.accounts["A"]
    # two positions that have appreciated past 20% each: 44,000 at market is over the 40,000 cap
    for sym, mv in (("S001", 22000.0), ("S002", 22000.0)):
        acc.client.positions.append({"symbol": sym, "qty": "200", "avg_entry_price": "100.0",
                                     "current_price": str(mv / 200.0), "market_value": str(mv),
                                     "unrealized_pl": str(mv - 20000.0), "unrealized_plpc": "0.1"})
    acc.client.account["cash"] = "60000"
    acc.refresh()
    eng.state["vol_base"] = {"S003": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    now = T.at("10:00")
    bars = {"S003": fakes.rising_bars(T.DAY), "QQQ": fakes.rising_bars(T.DAY, px=500.0, step=0.0, last_vol=1000)}
    quotes = {"S003": (round(bars["S003"][-1]["c"] - 0.01, 2), round(bars["S003"][-1]["c"] + 0.01, 2), now - timedelta(seconds=5)),
              "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}
    T.feed_minute(eng, "10:00", bars, quotes, now)
    rej = [r for r in _rows(eng, "rejections.jsonl") if r.get("symbol") == "S003"]
    buys = [o for o in acc.client.posted if o.get("symbol") == "S003"]
    ok = bool(rej) and any("deployment_cap" in (r.get("failed") or []) for r in rej) and not buys
    return ok, "deployed %.0f, S003 failed %s, buys %d" % (acc.deployed(), [r.get("failed") for r in rej][:2], len(buys))


def sc_flat_time_from_config():
    """The close fires at the configured flat_by, and the row says which minute it fired."""
    T, (eng, cfg, symbols) = _engine()
    flat_by = (cfg.get("session") or {}).get("flat_by") or cfg.get("flat_by")
    eng.close(T.at(flat_by))
    rows = [r for r in _rows(eng, "decisions.jsonl") if r.get("kind") == "close_1550"]
    row = rows[0] if rows else {}
    ok = bool(row) and row.get("flat_by") == flat_by and row.get("at") == flat_by
    return ok, "configured %s, row flat_by %s, at %s" % (flat_by, row.get("flat_by"), row.get("at"))


def _b_runner_setup():
    """B's runner exit, driven exactly as their test drives it: fill both halves, then the leg."""
    from datetime import timedelta
    import monday_fakes as fakes
    import test_monday_engine as T
    eng, cfg, symbols = T.build(tempfile.mkdtemp(prefix="port-"))
    for acc in eng.accounts.values():
        acc.client.fill_mode = "accepted"
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = T.at("10:00")
    bars = fakes.rising_bars(T.DAY)
    last = bars[-1]["c"]
    T.feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(T.DAY, px=500.0, step=0.0)},
                  {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                   "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    b = eng.accounts["B"]
    first = [p for p in b.pending if p.get("half") == 1][0]
    second = [p for p in b.pending if p.get("half") == 2][0]
    b.client.fill_rest(first["order_id"], 98, 100.01)
    b.client.fill_rest(second["order_id"], 99, 100.01)
    b.client.positions = [{"symbol": "S001", "qty": "99", "avg_entry_price": "100.01",
                           "current_price": "100.01", "market_value": "9901.0",
                           "unrealized_pl": "0", "unrealized_plpc": "0"}]
    b.reconcile()
    b.client.fill_leg(first["order_id"], "limit", 101.3)
    b.reconcile()
    drop = fakes.minute_bar(T.DAY, "10:00", 100.0, 100.0, 98.0, 98.2, 1000)
    return T, eng, bars + [drop]


def _b_runner_feed(quote):
    from datetime import timedelta
    import monday_fakes as fakes
    T, eng, bars = _b_runner_setup()
    later = T.at("10:01")
    T.feed_minute(eng, "10:01", {"S001": bars, "QQQ": fakes.rising_bars(T.DAY, px=500.0, step=0.0)},
                  {"S001": quote(later), "QQQ": (499.9, 500.1, later)}, later)
    return eng


def sc_quote_validity_gate():
    """B's runner exit is refused on an unusable quote, and the refusal is recorded."""
    eng = _b_runner_feed(lambda later: (98.21, 98.19, later))       # crossed: bid above ask
    quotes = [r for r in _rows(eng, "quotes.jsonl") if r.get("symbol") == "S001"]
    exits = [r for r in _rows(eng, "decisions.jsonl")
             if r.get("kind") == "exit" and r.get("symbol") == "S001" and r.get("account") == "B"]
    ok = (bool(quotes) and quotes[0].get("reason") in ("crossed_quote", "no_quote", "quote_stale")
          and not exits)
    return ok, "refusals %s, exits %d" % ([q.get("reason") for q in quotes][:2], len(exits))


def sc_quote_validity_gate_fires():
    """The same runner exit goes through on a usable quote: the gate refuses only bad ones."""
    from datetime import timedelta
    eng = _b_runner_feed(lambda later: (98.19, 98.21, later - timedelta(seconds=5)))
    quotes = [r for r in _rows(eng, "quotes.jsonl") if r.get("symbol") == "S001"]
    ok = not quotes
    return ok, "refusals %d on a usable quote" % len(quotes)


def sc_exit_records_quote_validity():
    """A taken exit is recorded on decisions.jsonl, with no refusal beside it."""
    from datetime import timedelta
    eng = _b_runner_feed(lambda later: (98.19, 98.21, later - timedelta(seconds=5)))
    rows = [r for r in _rows(eng, "decisions.jsonl")
            if r.get("kind") == "exit" and r.get("symbol") == "S001" and r.get("account") == "B"]
    quotes = [r for r in _rows(eng, "quotes.jsonl") if r.get("symbol") == "S001"]
    # the engine renamed this classification stop_at_entry -> breakeven; accept either so the port
    # keeps working whichever side of the rename the harness is on
    ok = bool(rows) and not quotes and rows[0].get("rule") in ("close_below_ema9", "close_below_vwap",
                                                               "breakeven", "stop_at_entry")
    return ok, "exit rows %s, refusals %d" % ([r.get("rule") for r in rows][:1], len(quotes))


def sc_shadow_exit_quote_gate():
    """A shadow leg is not exited on an unusable quote: the leg stays open and the refusal is named.

    The gate is the engine's own: signals.quote_check. A crossed quote (bid above ask) is refused
    with the literal crossed_quote, the legs stay open, and no shadow_leg_exit row is written.
    """
    import test_monday_shadow as S
    prices = {"BBB": (100.48, 100.5)}
    b, log = S.book(prices)
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(S.at("10:00"), st, {"BBB": S.sig("BBB")}, {"BBB": {"symbol": "BBB"}},
            real_candidates=[], taken=[], slots_free_before=2, force_flat=False)
    prices["BBB"] = (101.95, 101.90)     # crossed, past the target: the old arithmetic read -0.05%
    b.track(S.at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB", "bid": 101.95, "ask": 101.90, "last": 101.9}}, False)
    rows = [r for n, r in log.rows]
    refused = [r for r in rows if r.get("kind") == "shadow_leg_refused"]
    exits = [r for r in rows if r.get("kind") == "shadow_leg_exit"]
    trade = (st.get("shadow_book") or [{}])[0]
    open_legs = [leg for leg in ("leg_a", "leg_b") if (trade.get(leg) or {}).get("open")]
    ok = (bool(refused) and refused[0].get("reason") == "crossed_quote"
          and not exits and bool(open_legs))
    return ok, "refusals %s, exits %d, legs still open %s" % (
        [r.get("reason") for r in refused][:2], len(exits), open_legs)


def sc_bars_paginate_in_cycle():
    """A failed page is an event, and the read ends with what it collected rather than raising."""
    import monday_fakes as fakes
    from monday import marketdata

    class Paged(fakes.FakeAccountClient):
        def __init__(self):
            super().__init__("data")
            self.calls = 0

        def get(self, path, params=None, data=False):
            if path != "/v2/stocks/bars":
                return super().get(path, params, data)
            self.calls += 1
            if (params or {}).get("page_token"):
                return 500, {"message": "page failed (scripted)"}
            return 200, {"bars": {"S001": [{"t": "2026-12-14T10:00:00-05:00", "o": 100, "h": 101,
                                            "l": 99, "c": 100.5, "v": 1000, "vw": 100.2}]},
                         "next_page_token": "p2"}

    rows = []
    client = Paged()
    bars = marketdata.fetch_bars(client, ["S001"], "2026-12-14T09:30:00-05:00",
                                 end_iso="2026-12-14T10:05:00-05:00", feed="sip",
                                 log=lambda name, rec: rows.append((name, rec)))
    events = [r.get("event") for _n, r in rows]
    ok = ("bars_page_failed" in events and client.calls == 2 and len(bars.get("S001") or []) == 1)
    return ok, "pages %d, event %s, bars kept %d" % (
        client.calls, "bars_page_failed" in events, len(bars.get("S001") or []))


PORTED = {
    "partial_fill_settlement": sc_partial_fill_settlement,
    "cancel_then_sell": sc_cancel_then_sell,
    "daily_stop_cancels_working": sc_daily_stop_cancels_working,
    "status_error_keeps_the_order": sc_status_error_keeps_the_order,
    "fills_record_filled_qty": sc_fills_record_filled_qty,
    "cooldown_after_reconciled_exit": sc_cooldown_after_reconciled_exit,
    "stop_ban_after_execution": sc_stop_ban_after_execution,
    "flatten_1550": sc_flatten_1550,
    "halted_name_not_bought": sc_halted_name_not_bought,
    "entry_7_of_7": sc_entry_7_of_7,
    "rejection_6_of_7": sc_rejection_6_of_7,
    "slots_count_a_working_buy": sc_slots_count_a_working_buy,
    "accepted_buys_hold_slots": sc_accepted_buys_hold_slots,
    "deployment_cap_is_total": sc_deployment_cap_is_total,
    "flat_time_from_config": sc_flat_time_from_config,
    "bars_paginate_in_cycle": sc_bars_paginate_in_cycle,
    "exit_records_quote_validity": sc_exit_records_quote_validity,
    "quote_validity_gate": sc_quote_validity_gate,
    "quote_validity_gate_fires": sc_quote_validity_gate_fires,
    "shadow_exit_quote_gate": sc_shadow_exit_quote_gate,
}

V06_SCENARIOS = ["flatten_1550", "partial_fill_settlement", "cancel_then_sell", "quote_validity_gate",
                 "quote_validity_gate_fires", "entry_7_of_7", "rejection_6_of_7",
                 "bars_paginate_in_cycle", "slots_count_a_working_buy", "daily_stop_cancels_working",
                 "shadow_exit_quote_gate", "cooldown_after_reconciled_exit", "fills_record_filled_qty",
                 "status_error_keeps_the_order", "flat_time_from_config", "exit_records_quote_validity",
                 "accepted_buys_hold_slots", "deployment_cap_is_total", "halted_name_not_bought",
                 "stop_ban_after_execution"]


def run_port(verbose=True):
    rows = []
    for name in V06_SCENARIOS:
        fn = PORTED.get(name)
        if fn is None:
            rows.append({"scenario": name, "ok": False, "detail": "not ported yet"})
            continue
        try:
            ok, detail = fn()
        except Exception as e:
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
        rows.append({"scenario": name, "ok": bool(ok), "detail": detail})
        if verbose:
            print("%s  %-28s %s" % ("PASS" if ok else "FAIL", name, detail))
    passed = sum(1 for r in rows if r["ok"])
    print("\n%d/%d ported and passing (%d of the 20 still to port)"
          % (passed, len(rows), len(V06_SCENARIOS) - len(PORTED)))
    return rows


if __name__ == "__main__":
    sys.exit(main())
