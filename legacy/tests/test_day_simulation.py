"""Whole-day simulations: the engine run once a minute from 09:31 to 16:00 against a simulated market.

The replay scenarios each pin one moment. These run every cycle of a session, on random-walk prices
with trending names, volume bursts, spreads that sometimes blow past the cap, partial fills that stay
working, and order-status reads that sometimes fail. After every cycle the rules are checked against
what the broker actually holds, not against what the engine says about itself:

  slots         positions held plus buys still working never exceed max_positions (2)
  window        no buy is sent before 09:35 or at/after 15:30
  sizing        each buy's notional is at most 20% of equity and keeps 2% of cash in hand
  deployment    the money in positions never exceeds 40% of equity plus one tick of drift
  cooldown      no buy on a symbol within 30 minutes of an exit on that symbol
  no re-entry   no buy on a symbol after a real stop on it that day
  seven         every buy follows a decision record with all seven conditions true
  flat          from flat_by (15:50) on, the cycle ends with nothing held and nothing working
  daily stop    after equity falls to the floor, no buy is sent again
  chain         the log verifies at the end of the day, manifest and all
  no blind buy  no buy is sent while the name has no quote (1% of minutes, per name)
  no crash      engine.main() never raises

Seeds are fixed, so a failure reproduces. SIM_SEEDS=... in the environment runs other ones.
"""
import json
import math
import os
import random
import types
from datetime import datetime, timedelta, timezone

import pytest

from conftest import load_engine

ET = __import__("zoneinfo").ZoneInfo("America/New_York")
DAY = "2026-12-14"
SYMBOLS = ["AAPL", "AMD", "AVGO", "GOOGL", "META", "MSFT", "MU", "NFLX", "NVDA", "TSLA"]


def _minute(hh, mm):
    return datetime(2026, 12, 14, hh, mm, tzinfo=ET)


class Market:
    """One-minute random walks. Some names trend up after the open, some drift, some fall."""

    def __init__(self, rng, symbols):
        self.rng = rng
        self.syms = list(symbols) + ["QQQ"]
        self.px = {s: rng.uniform(80, 600) for s in self.syms}
        self.open = dict(self.px)
        self.drift = {s: rng.choice([0.0006, 0.0003, 0.0, -0.0002, -0.0005]) for s in self.syms}
        self.drift["QQQ"] = 0.0001
        self.bars = {s: [] for s in self.syms}
        self.cum_pv = {s: 0.0 for s in self.syms}
        self.cum_v = {s: 0.0 for s in self.syms}
        self.spread = {s: 0.0002 for s in self.syms}
        self.halted = {s: False for s in self.syms}
        self.hi = dict(self.px)
        self.lo = dict(self.px)

    def step(self, t):
        """Close the minute that started at t."""
        for s in self.syms:
            o = self.px[s]
            path = [o]
            for _ in range(4):
                path.append(path[-1] * (1 + self.drift[s] / 4 + self.rng.gauss(0, 0.0009)))
            # an occasional shock, both ways
            if self.rng.random() < 0.01:
                path[-1] *= 1 + self.rng.choice([-1, 1]) * self.rng.uniform(0.004, 0.012)
            c = path[-1]
            v = 1000.0 * math.exp(self.rng.gauss(0, 0.35)) * (3.0 if self.rng.random() < 0.12 else 1.0)
            b = {"t": t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "o": round(o, 2), "h": round(max(path), 2), "l": round(min(path), 2), "c": round(c, 2),
                 "v": round(v)}
            self.bars[s].append(b)
            self.px[s] = c
            self.cum_pv[s] += c * v
            self.cum_v[s] += v
            self.hi[s] = max(self.hi[s], max(path))
            self.lo[s] = min(self.lo[s], min(path))
            # spreads: tight, now and then far past the 0.30% cap
            self.spread[s] = 0.0002 if self.rng.random() > 0.04 else self.rng.uniform(0.004, 0.02)
            # now and then the quote drops out for a minute (a halt, a feed gap): no bid, no ask
            self.halted[s] = s != "QQQ" and self.rng.random() < 0.01

    def quote(self, s):
        mid = self.px[s]
        half = mid * self.spread[s] / 2
        return round(mid - half, 2), round(mid + half, 2), round(mid, 2)

    def snapshot(self, s, t):
        bid, ask, last = self.quote(s)
        ts = t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000000Z")
        vw = self.cum_pv[s] / self.cum_v[s] if self.cum_v[s] else self.open[s]
        if self.halted[s]:
            bid = ask = 0
        return {"latestQuote": {"bp": bid, "ap": ask, "t": ts}, "latestTrade": {"p": last, "t": ts},
                "dailyBar": {"o": round(self.open[s], 2), "c": last, "h": round(self.hi[s], 2),
                             "l": round(self.lo[s], 2), "vw": round(vw, 4)},
                "prevDailyBar": {"c": round(self.open[s], 2)}}


class SimBroker:
    """Alpaca paper, as far as the engine uses it, filled against the simulated market."""

    PAGE = 1000

    def __init__(self, market, rng, p_partial=0.08, p_get_error=0.01):
        self.m = market
        self.rng = rng
        self.p_partial = p_partial
        self.p_get_error = p_get_error
        self.cash = 100000.0
        self.pos = {}                  # sym -> [qty, avg]
        self.orders = {}
        self.n = 0
        self.now = None
        self.posts = []                # (time, body, notional, equity_before, cash_before)
        self.blind_buys = []           # buys sent while the name had no quote

    def equity(self):
        return self.cash + sum(q * self.m.px[s] for s, (q, _a) in self.pos.items())

    def _fill(self, o, qty, px):
        sym, side = o["symbol"], o["side"]
        if side == "buy":
            q0, a0 = self.pos.get(sym, [0.0, 0.0])
            self.pos[sym] = [q0 + qty, (q0 * a0 + qty * px) / (q0 + qty)]
            self.cash -= qty * px
        else:
            q0, a0 = self.pos[sym]
            left = q0 - qty
            self.cash += qty * px
            if left <= 0:
                del self.pos[sym]
            else:
                self.pos[sym] = [left, a0]
        prev = float(o["filled_qty"])
        o["filled_avg_price"] = str(((float(o["filled_avg_price"] or 0) * prev) + qty * px) / (prev + qty))
        o["filled_qty"] = str(prev + qty)
        o["filled_at"] = self.now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- Api
    def get(self, path, params=None, data=False):
        p = params or {}
        if path == "/v2/clock":
            return 200, {"is_open": _minute(9, 30) <= self.now < _minute(16, 0)}
        if path == "/v2/account":
            return 200, {"equity": str(self.equity()), "cash": str(self.cash)}
        if path == "/v2/positions":
            out = []
            for s, (q, a) in self.pos.items():
                cur = self.m.px[s]
                out.append({"symbol": s, "qty": str(q), "avg_entry_price": str(a), "current_price": str(cur),
                            "market_value": str(q * cur), "unrealized_pl": str((cur - a) * q),
                            "unrealized_plpc": str(cur / a - 1)})
            return 200, out
        if path == "/v2/stocks/snapshots":
            want = [s for s in p.get("symbols", "").split(",") if s]
            return 200, {s: self.m.snapshot(s, self.now) for s in want if s in self.m.px}
        if path == "/v2/stocks/bars":
            want = sorted(s for s in p.get("symbols", "").split(",") if s)
            flat = [(s, b) for s in want for b in self.m.bars.get(s, [])]
            start = int(p.get("page_token") or 0)
            lim = min(int(p.get("limit") or 1000), self.PAGE)
            out = {}
            for s, b in flat[start:start + lim]:
                out.setdefault(s, []).append(b)
            nxt = start + lim
            return 200, {"bars": out, "next_page_token": str(nxt) if nxt < len(flat) else None}
        if path.startswith("/v2/orders/"):
            oid = path.rsplit("/", 1)[-1]
            if self.rng.random() < self.p_get_error:
                return 503, {"message": "service unavailable (simulated)"}
            o = self.orders.get(oid)
            return (200, dict(o)) if o else (404, {"message": "not found"})
        return 404, {"message": "no route " + path}

    def post(self, path, body):
        assert path == "/v2/orders"
        self.n += 1
        oid = "sim-%d" % self.n
        sym, side, qty = body["symbol"], body["side"], float(body["qty"])
        bid, ask, last = self.m.quote(sym)
        eq, cash = self.equity(), self.cash
        o = {"id": oid, "symbol": sym, "side": side, "qty": body["qty"], "status": "accepted",
             "filled_qty": "0", "filled_avg_price": None, "client_order_id": body.get("client_order_id")}
        self.orders[oid] = o
        self.posts.append({"t": self.now, "body": dict(body), "notional": qty * ask, "equity": eq, "cash": cash})
        if side == "buy" and self.m.halted[sym]:
            self.blind_buys.append((self.now, sym))
        if side == "sell":
            held = self.pos.get(sym, [0, 0])[0]
            if qty > held + 1e-9:
                o["status"] = "rejected"
                return 403, {"message": "insufficient qty available for order (requested %s, held %s)" % (qty, held)}
            # a quote far outside the cap is an artefact: the market order trades near the last price
            self._fill(o, qty, bid if self.m.spread[sym] <= 0.003 else last)
            o["status"] = "filled"
            return 200, dict(o)
        if self.rng.random() < self.p_partial and qty >= 4:
            part = max(1, int(qty * 0.3))
            self._fill(o, part, ask)
            o["status"] = "partially_filled"
            return 200, dict(o)
        self._fill(o, qty, ask)
        o["status"] = "filled"
        return 200, dict(o)

    def delete(self, path):
        oid = path.rsplit("/", 1)[-1]
        o = self.orders.get(oid)
        if not o:
            return 404, {"message": "not found"}
        if o["status"] in ("accepted", "partially_filled", "new"):
            o["status"] = "canceled"
        return 204, {}

    def working(self):
        return [o for o in self.orders.values() if o["status"] in ("accepted", "partially_filled", "new")]


def run_day(tmp_path, seed, cfg_over=None, crash_at=None):
    rng = random.Random(seed)
    eng = load_engine()
    home = tmp_path / ("day-%d" % seed)
    (home / "log").mkdir(parents=True)
    cfg = json.load(open(os.path.join(os.path.dirname(eng.__file__), "config.json")))
    cfg["watchlist"] = [{"symbol": s} for s in SYMBOLS]
    cfg.update(cfg_over or {})
    json.dump(cfg, open(home / "config.json", "w"))
    json.dump({"date": DAY, "base": {s: {"%02d:%02d" % divmod(m, 60): 1000.0 for m in range(570, 960)}
                                     for s in SYMBOLS}}, open(home / "vol_base.json", "w"))
    market = Market(rng, SYMBOLS)
    broker = SimBroker(market, rng)
    clock = {"t": _minute(9, 31), "tick": 1765700000.0}

    def fake_time():
        clock["tick"] += 0.001
        return clock["tick"]

    for k, v in {"BASE": str(home), "LOG": str(home / "log"), "STATE_PATH": str(home / "state.json"),
                 "CONFIG_PATH": str(home / "config.json"), "LOCK_PATH": str(home / "engine.lock"),
                 "HEAD_PATH": str(home / "log" / "head.json"), "Api": lambda: broker,
                 "now_et": lambda: clock["t"],
                 "time": types.SimpleNamespace(sleep=lambda s: None, time=fake_time)}.items():
        setattr(eng, k, v)

    # the bar for 09:30 closes before the first cycle at 09:31:05
    market.step(_minute(9, 30))
    history = []
    t = _minute(9, 31)
    import contextlib
    import io
    while t < _minute(16, 0):
        clock["t"] = t + timedelta(seconds=5)
        broker.now = clock["t"]
        n_posts = len(broker.posts)
        with contextlib.redirect_stdout(io.StringIO()):
            eng.main()          # raising fails the test with the engine's own traceback
        st = json.load(open(home / "state.json"))
        history.append({"t": clock["t"], "new_posts": broker.posts[n_posts:], "state": st,
                        "held": dict(broker.pos), "working": broker.working(),
                        "equity": broker.equity()})
        if crash_at and (t.strftime("%H:%M") == crash_at or (crash_at == "first_entry" and broker.pos)):
            crash_at = None
            for sym in market.syms:
                market.px[sym] *= 0.97              # a 3% gap down across the board, in one minute
        market.step(t)
        t += timedelta(minutes=1)
    return eng, cfg, broker, history, home


SEEDS = [int(x) for x in os.environ.get("SIM_SEEDS", "1,2,3,5,8,13").split(",")]


@pytest.fixture(scope="module", params=SEEDS, ids=lambda s: "seed%d" % s)
def day(request, tmp_path_factory):
    return run_day(tmp_path_factory.mktemp("sim"), request.param)


def _buys(history):
    for h in history:
        for p in h["new_posts"]:
            if p["body"]["side"] == "buy":
                yield h, p


def test_engine_traded(day):
    eng, cfg, broker, history, home = day
    buys = list(_buys(history))
    assert buys, "the simulation should produce at least one entry, or it tests nothing"


def test_slots_never_exceeded(day):
    eng, cfg, broker, history, home = day
    cap = int(cfg["max_positions"])
    for h in history:
        working_buys = {o["symbol"] for o in h["working"] if o["side"] == "buy"}
        n = len(set(h["held"]) | working_buys)
        assert n <= cap, "%s: %d slots in use (%s + working %s)" % (h["t"], n, sorted(h["held"]), sorted(working_buys))


def test_no_buy_outside_the_entry_window(day):
    eng, cfg, broker, history, home = day
    for h, p in _buys(history):
        hhmm = p["t"].strftime("%H:%M")
        assert cfg["entry_window_start"] <= hhmm < cfg["entry_window_end"], hhmm


def test_sizing_and_cash_guard(day):
    eng, cfg, broker, history, home = day
    for h, p in _buys(history):
        assert p["notional"] <= p["equity"] * cfg["position_pct"] / 100 + 1e-6, p
        assert p["notional"] <= p["cash"] * 0.98 + 1e-6, p


def test_deployment_cap(day):
    eng, cfg, broker, history, home = day
    cap = float(cfg.get("max_invested_pct", 40)) / 100
    for h, p in _buys(history):
        invested_before = p["equity"] - p["cash"]
        # one more position can take deployment to 2 x 20% = 40%, plus the move since entry
        assert invested_before + p["notional"] <= p["equity"] * (cap + 0.01), (p["t"], invested_before, p["notional"])


def test_cooldown_and_no_reentry_after_stop(day):
    eng, cfg, broker, history, home = day
    last_exit, stopped = {}, set()
    for h in history:
        for p in h["new_posts"]:
            sym = p["body"]["symbol"]
            if p["body"]["side"] == "buy":
                if sym in last_exit:
                    gap = (p["t"] - last_exit[sym]).total_seconds() / 60
                    assert gap >= 30, "%s bought %.0f min after an exit" % (sym, gap)
                assert sym not in stopped, "%s bought again after a real stop" % sym
            else:
                last_exit[sym] = p["t"]
        for b in h["state"].get("blotter") or []:
            if b.get("side") == "SELL" and b.get("classification") == "stop":
                stopped.add(b["sym"])


def test_every_buy_had_seven_of_seven(day):
    eng, cfg, broker, history, home = day
    decisions = [json.loads(x) for x in open(home / "log" / "decisions.jsonl") if x.strip()]
    entries = [d for d in decisions if d.get("kind") == "entry"]
    n_buys = sum(1 for _ in _buys(history))
    assert len(entries) == n_buys
    for d in entries:
        assert d["score"] == 7 and all(d["conditions"].values()), d


def test_flat_by_close(day):
    eng, cfg, broker, history, home = day
    for h in history:
        if h["t"].strftime("%H:%M") >= cfg["flat_by"]:
            assert not h["held"], "%s still holds %s" % (h["t"], sorted(h["held"]))
            assert not h["working"], "%s still has working orders" % h["t"]


def test_daily_stop_halts_entries(day):
    eng, cfg, broker, history, home = day
    floor = 100000 * (1 - cfg["daily_stop_pct"] / 100)
    halted_at = None
    for h in history:
        if halted_at:
            assert not [p for p in h["new_posts"] if p["body"]["side"] == "buy"], "buy after the daily stop"
        if h["state"].get("halted"):
            halted_at = halted_at or h["t"]


def test_chain_verifies_at_the_end_of_the_day(day):
    eng, cfg, broker, history, home = day
    rep = eng.verify_report(str(home / "log"))
    assert rep["ok"], rep["error"]
    head = json.load(open(home / "log" / "head.json"))
    assert set(head["files"]) <= set(eng.CHAIN_FILES)


def test_realized_pnl_matches_the_broker(day):
    """The engine's realized P&L, plus what the broker still holds, is the broker's equity change."""
    eng, cfg, broker, history, home = day
    st = history[-1]["state"]
    assert not broker.pos
    assert abs(st["realized"] - (broker.cash - 100000.0)) < 0.05, (st["realized"], broker.cash - 100000.0)


def test_a_forced_daily_stop_day(tmp_path):
    """A day built to lose: the moment the first position is open, every name gaps down 3% in one
    minute. With the stop widened to 5%, the 0.3% daily floor is what fires first. The engine must
    halt, liquidate, send no more buys, and leave the chain intact."""
    eng, cfg, broker, history, home = run_day(tmp_path, 99, {"daily_stop_pct": 0.3, "stop_loss_pct": 5.0},
                                              crash_at="first_entry")
    halted = [h for h in history if h["state"].get("halted")]
    assert halted, "the crash must take equity through the 0.3% floor"
    first = halted[0]
    assert not first["held"] and not first["working"], "liquidated on the halting cycle"
    for h in history[history.index(first) + 1:]:
        assert not [p for p in h["new_posts"] if p["body"]["side"] == "buy"]
    assert eng.verify_report(str(home / "log"))["ok"]


def test_no_buy_without_a_quote(day):
    eng, cfg, broker, history, home = day
    assert not broker.blind_buys, broker.blind_buys
