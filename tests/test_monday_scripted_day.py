"""The scripted day: one whole session through `MondayEngine`, with no broker and no stream.

There was no scripted day that drove `MondayEngine` at all. `tests/test_day_simulation.py` looked
like one, was named like one, and drove the retired engine under `engine/`; `tests/test_monday_engine.py`
feeds chosen minutes rather than walking a session. So the engine had never been shown running a
whole day, and every defect this file asserts was found by reading rather than by running.

What this does: pre-open at 09:25, every decision cycle from 09:31 to 15:49, the 15:50 close and the
15:52 confirmation, on a scripted market whose prints arrive through the stream's own `on_trade` and
`on_quote` at real minute boundaries, with `FakeAccountClient` holding shares for open sell legs the
way the broker does. One name fills at once and is flattened at 15:50; one rests, is filled in part
and cancelled, and must end with an OCO stop on the shares that filled; at 12:00 the engine is
rebuilt from `state.json` and the day continues on the rebuilt engine.

Six assertions, each one of the defects that made tonight's session untestable:

  1  no bar is read before its minute has ended, and no minute appears twice (GR-4);
  2  the baseline covers the whole pool, or the session is refused (GR-5);
  3  after the 15:50 flatten there are zero positions and zero live orders at the fake broker (GR-6);
  4  a partial fill ends with an OCO stop on the filled shares, tracked as a sell (GR-8, GR-9);
  5  a rebuild from `state.json` at 12:00 restores the legs and the day's stop (GR-10, GR-11);
  6  the code executing the day is the code in `monday/`, proved from the frame stack at run time.

Assertion 6 exists because of how this item went wrong in the first place: a day test that looks
like a day test and drives something else. The other five are invariants of the day; only this one
can tell you the day ran at all.

What this day does NOT cover is listed in the report that delivered it, and it is deliberately
short: no real broker, no live stream, no halts, no quote defects, no half day, no calendar failure,
no SIP entitlement, one fill model (the fake's), and the pool is the acceptance pool rather than the
190 real names with real prints.
"""
import inspect
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
import test_monday_gr5_baseline_cap as gr5                        # noqa: E402  the capped-read fake

from monday import entrywatch, marketdata                         # noqa: E402
from monday.engine import MondayEngine                            # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONDAY = os.path.join(ROOT, "monday")
LEGACY = os.path.join(ROOT, "engine")
DAY = "2026-12-14"
EST = fakes.EST
POOL = 190
NAMES = ["S%03d" % i for i in range(1, POOL + 1)] + ["QQQ"]
PRINTING = ("S001", "S002", "QQQ")        # the names the tape prints: the rest have no data all day
SESSION_MINUTES = 380                      # 09:30 to 15:49, the minutes the tape prints


def at(hhmm, sec=1):
    return datetime.fromisoformat("%sT%s:%02d" % (DAY, hhmm, sec)).replace(tzinfo=EST)


def session_minutes():
    """09:30 to 15:49: the minutes whose prints make a bar the engine can decide on."""
    out, t = [], at("09:30", 0)
    while t.strftime("%H:%M") <= "15:49":
        out.append(t)
        t = t + timedelta(minutes=1)
    return out


# ---------------------------------------------------------------- the six checks, by name
class Checks:
    """The day's results, one row per assertion, all reported whether or not an earlier one failed."""

    def __init__(self):
        self.rows = []

    def check(self, name, ok, detail=""):
        self.rows.append({"name": name, "ok": bool(ok), "detail": str(detail)[:600]})
        return bool(ok)

    def report(self):
        lines = ["%s  %s%s" % ("PASS" if r["ok"] else "FAIL", r["name"],
                               ("  [%s]" % r["detail"]) if r["detail"] else "") for r in self.rows]
        print("\n" + "\n".join(lines) + "\n", flush=True)
        return lines

    def assert_all(self):
        self.report()
        bad = [r for r in self.rows if not r["ok"]]
        assert not bad, "the scripted day failed: " + "; ".join(r["name"] for r in bad)


def day_runs_mondays_code(engine_module, seen_files):
    """Assertion 6: is the code executing the day the code in `monday/`?

    Two readings, because either alone can be satisfied by something that is not the engine: the
    class that is running comes from `monday.engine`, and a whole decision cycle executed frames in
    `monday/engine.py`, `monday/accounts.py` and `monday/signals.py` and no frame under `engine/`
    (the retired engine, which is what `tests/test_day_simulation.py` drove for as long as anyone
    looked).
    """
    problems = []
    if engine_module != "monday.engine":
        problems.append("the engine class comes from %r, not monday.engine" % (engine_module,))
    need = {"monday/engine.py", "monday/accounts.py", "monday/signals.py"}
    missing = sorted(need - set(seen_files))
    if missing:
        problems.append("one decision cycle executed no frame in %s" % (", ".join(missing),))
    legacy = sorted(f for f in seen_files if f.startswith("engine/"))
    if legacy:
        problems.append("a decision cycle executed the retired engine: %s" % (", ".join(legacy),))
    return (not problems), "; ".join(problems) or "%d monday/ files executed" % len(set(seen_files))


def trace_one_cycle(engine, now):
    """Run one cycle with a profile hook, and return every monday/ or engine/ file that executed."""
    seen = set()

    def prof(frame, event, arg):
        name = frame.f_code.co_filename
        if name.startswith(MONDAY + os.sep) or name.startswith(LEGACY + os.sep):
            seen.add(os.path.relpath(name, ROOT))

    previous = sys.getprofile()
    sys.setprofile(prof)
    try:
        engine.on_minute(now)
    finally:
        sys.setprofile(previous)
    return seen


# ---------------------------------------------------------------- the scripted market
class Tape:
    """Every print of the session, through the stream's own entry points.

    S001 rises five cents a minute on 3,000 shares against a 1,000-share baseline, so it is 7/7 from
    the opening range onward and fills at once. S002 is flat until 10:20 and then rises the same way,
    so it qualifies later and is the name whose bracket is filled in part and cancelled. QQQ is flat,
    so condition 6 is judged against a benchmark that does nothing. Every minute's first print lands
    in the first second of that minute: that is the print that must not become a candle early.
    """

    def __init__(self, market, day=DAY):
        self.stream = fakes.TradeStream(market, day=day)
        self.opened = set()

    @staticmethod
    def price(sym, minute):
        i = (minute.hour * 60 + minute.minute) - (9 * 60 + 30)
        if sym == "QQQ":
            return 500.0
        if sym == "S002":
            return round(50.0 + 0.05 * max(0, i - 50), 2)      # flat until 10:20, then rising
        return round(100.0 + 0.05 * max(0, i), 2)

    def open_minute(self, minute):
        if minute in self.opened:
            return
        self.opened.add(minute)
        hhmm = minute.strftime("%H:%M")
        for sym in PRINTING:
            px = self.price(sym, minute)
            self.stream.quote(sym, round(px - 0.01, 2), px, hhmm, 0.1)
            self.stream.trade(sym, px, 1500, hhmm, 0.2)

    def late(self, minute):
        hhmm = minute.strftime("%H:%M")
        for sym in PRINTING:
            self.stream.trade(sym, round(self.price(sym, minute) + 0.015, 2), 1500, hhmm, 30.0)

    def fill_previous(self, minute):
        """Nothing to do: the prints are the fill. Present so the walk reads as one sequence."""
        return None


# ---------------------------------------------------------------- the acceptance home
class DataClient(fakes.FakeAccountClient):
    """The broker's data endpoints, with a twenty-session one-minute baseline for the pool.

    The three names that print carry all 390 minutes of each session, so condition 5 is judged on a
    real twenty-session window at the minute it is decided on. The other names carry one bar a
    session, which is what makes them covered - they never print, so they are never judged - and
    keeps the fixture small enough to run a whole day in seconds.
    """

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._minute_cache = {}

    def minute_bars(self, sym):
        if sym in self._minute_cache:
            return self._minute_cache[sym]
        rows = []
        days = ["2026-11-%02d" % d for d in range(1, 21)]
        if sym in PRINTING:
            for day in days:
                for m in session_minutes():
                    rows.append({"t": "%sT%s:00-05:00" % (day, m.strftime("%H:%M")),
                                 "o": 100.0, "h": 100.1, "l": 99.9, "c": 100.0, "v": 1000.0})
        else:
            for day in days:
                rows.append({"t": "%sT15:00:00-05:00" % day, "o": 100.0, "h": 100.1, "l": 99.9,
                             "c": 100.0, "v": 1000.0})
        self._minute_cache[sym] = rows
        return rows

    def get(self, path, params=None, data=False):
        if data and path == "/v2/stocks/bars":
            params = params or {}
            syms = [s for s in str(params.get("symbols", "")).split(",") if s]
            if str(params.get("timeframe")) == "1Min":
                return 200, {"bars": {s: self.minute_bars(s) for s in syms},
                             "next_page_token": None}
        return super().get(path, params, data=data)


class RestingBroker(fakes.FakeAccountClient):
    """A fake broker that fills every entry at once, except the first one this day fills by hand.

    One bracket rests, so the day can fill it in part and cancel it; after that every entry fills at
    once, because a bracket that never fills would be cancelled and re-sent every minute while its
    signal still stands, which is the engine working as designed and not something this day is about.
    """

    def __init__(self, *a, rest=("S002",), **kw):
        super().__init__(*a, **kw)
        self.rest = set(rest)

    def post(self, path, body):
        if body.get("symbol") in self.rest and body.get("side") == "buy":
            self.rest.discard(body.get("symbol"))
            saved, self.fill_mode = self.fill_mode, "resting"
            try:
                return super().post(path, body)
            finally:
                self.fill_mode = saved
        return super().post(path, body)


def home_config(tmp_path):
    cfg = json.load(open(os.path.join(MONDAY, "config.json")))
    cfg["universe"]["pool_csv"] = fakes.make_pool(tmp_path, n=POOL)
    cfg["session"]["preopen_at"] = "09:25"
    # the baseline is built by the engine, in symbol batches, from the data client - the path GR-5
    # changed - rather than handed to it
    cfg["vol_baseline"] = {"build": True, "days": 30, "symbol_batch": 25}
    return cfg


def brokers():
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(NAMES)}
    data = DataClient("data", daily_bars=daily)
    return {"data": data,
            "A": RestingBroker("A", prices={s: (100.0, 100.01) for s in PRINTING}),
            "B": fakes.FakeAccountClient("B", prices={s: (100.0, 100.01) for s in PRINTING})}


class Watcher:
    """The real ten-second window on a fake clock, so the day does not spend ten seconds a name.

    The watcher's own window, its sampling and its records are covered by
    tests/test_monday_entrywindow.py. Here it is what it is in a session: the thing that cancels an
    entry the broker has not filled.
    """

    def __init__(self, cfg, log):
        self.t = 1000.0
        self.inner = entrywatch.EntryWatcher(cfg, log, sleep=self._sleep, clock=self._clock)

    def _clock(self):
        return self.t

    def _sleep(self, seconds):
        self.t += float(seconds)

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def watch(self, *a, **kw):
        return self.inner.watch(*a, **kw)


def live_orders(client):
    return [o for o in client.orders.values()
            if o.get("status") in ("new", "accepted", "pending_new", "held", "partially_filled")]


def records(engine, name):
    path = os.path.join(engine.log_dir, name)
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def bars_violations(market, now, names):
    """Assertion 1, checked after every cycle: what the engine could have read at this minute."""
    bad = []
    minute = now.replace(second=0, microsecond=0)
    for sym in names:
        rows = market.bars_for(sym)
        if not rows:
            continue
        seen = {}
        for b in rows:
            t = marketdata.parse_iso(b["t"]).astimezone(EST)
            if t >= minute:
                bad.append("%s: a bar at %s was visible at %s" % (sym, b["t"], now.isoformat()))
            seen[t.strftime("%H:%M")] = seen.get(t.strftime("%H:%M"), 0) + 1
        dupes = [k for k, v in seen.items() if v > 1]
        if dupes:
            bad.append("%s: minute %s appears %d times" % (sym, dupes[0], seen[dupes[0]]))
    return bad


# ---------------------------------------------------------------- the day
def test_the_engine_runs_a_whole_session_without_a_broker(tmp_path):
    home = str(tmp_path)
    cfg = home_config(tmp_path)
    clients = brokers()
    checks = Checks()

    now = [at("09:29", 1)]
    clock = lambda: now[0]                                       # noqa: E731
    market = marketdata.LiveMarket(NAMES, now_fn=clock)
    tape = Tape(market)
    fakes.clear_day(home, DAY)          # the day is cleared: the entry gate reads this marker
    engine = MondayEngine(home, cfg=cfg, market=market, clients=clients, clock=clock)
    engine.attach_accounts()
    engine.watcher = Watcher(engine._flat_cfg(), engine.chain.append)
    engine.preopen(now[0])

    # ---- 2. the baseline covers the whole pool, built by the engine from the data client
    built = [r for r in records(engine, "system.jsonl") if r.get("event") == "vol_baseline_built"]
    base = engine.state.get("vol_base") or {}
    checks.check(
        "2 the baseline covers the whole pool or the session is refused",
        bool(built) and built[-1].get("names_with_full_baseline") == built[-1].get("names_in_pool") == POOL
        and set(engine.tradeable + engine.shadow_names) <= set(base)
        and all(len(base[s]) >= SESSION_MINUTES for s in ("S001", "S002")),
        "built=%r names=%d" % (built[-1] if built else None, len(base)))

    # ---- 6. one decision cycle, profiled: the code executing it is monday/'s
    first = session_minutes()[0]
    tape.open_minute(first)                  # 09:30:00.2, the session's first print
    tape.late(first)                         # 09:30:30
    tape.open_minute(first + timedelta(minutes=1))   # 09:31:00.2: the print in the decision minute
    now[0] = at("09:31", 1)
    seen = trace_one_cycle(engine, now[0])
    ok6, detail6 = day_runs_mondays_code(type(engine).__module__, seen)
    checks.check("6 the code executing the day is monday/'s, from the frame stack", ok6, detail6)

    # ---- the walk
    violations = []
    partial_done = None
    partial_armed = False
    rebuilt = None
    first_bar_spot = None
    armed_at = None
    for idx, m in enumerate(session_minutes()[1:]):
        hhmm = m.strftime("%H:%M")
        if hhmm == "12:00":
            # ---- 5. the rebuild, before the 12:00 cycle, exactly as a restart mid-session would
            a1, b1 = engine.accounts["A"], engine.accounts["B"]
            legs_before = sorted(r["leg_id"] for r in a1.exit_legs)
            stop_before = a1.daily_stop_level
            open_before = a1.opening_equity
            pending_before = [(p.get("order_id"), p.get("side"), p.get("kind")) for p in a1.pending]
            fakes.clear_day(home, DAY)
            engine2 = MondayEngine(home, cfg=cfg, market=market, clients=clients, clock=clock)
            engine2.attach_accounts()
            engine2.watcher = Watcher(engine2._flat_cfg(), engine2.chain.append)
            engine2.preopen(now[0])
            a2, b2 = engine2.accounts["A"], engine2.accounts["B"]
            legs_after = sorted(r["leg_id"] for r in a2.exit_legs)
            broker_legs_live = all(
                (clients["A"].orders.get(lid) or {}).get("status") in
                ("new", "accepted", "pending_new", "held", "partially_filled") for lid in legs_after)
            halves = (b2.entries.get("S001") or {}).get("halves") or {}
            checks.check(
                "5 a rebuild at 12:00 restores the legs and the day's stop",
                bool(legs_before) and legs_after == legs_before and broker_legs_live
                and a2.daily_stop_level == stop_before and a2.opening_equity == open_before
                and [(p.get("order_id"), p.get("side"), p.get("kind")) for p in a2.pending] == pending_before
                and all(isinstance(k, int) for k in halves),
                "legs %d -> %d, stop %s -> %s, halves %r" % (len(legs_before), len(legs_after),
                                                             stop_before, a2.daily_stop_level, halves))
            rebuilt = (legs_before, legs_after)
            engine, a1 = engine2, a2

        # the minute that just ended closes, and the decision minute's first print arrives in its
        # first second - the fragment GR-4 is about, before the cycle that must not read it
        tape.late(m)
        tape.open_minute(m + timedelta(minutes=1))
        now[0] = m + timedelta(minutes=1, seconds=1)
        engine.on_minute(now[0])

        # ---- 4. the cycle after the partial fill had to protect the shares that filled
        if partial_armed and partial_done is None and idx != armed_at:
            a = engine.accounts["A"]
            settled = [p for p in a.pending if p.get("kind") == "oco_exit"]
            ocos = [o for o in clients["A"].orders.values()
                    if o.get("order_class") == "oco" and o.get("symbol") == "S002"]
            stop_legs = [l for o in ocos for l in (o.get("legs") or []) if l.get("type") == "stop"]
            held = [p for p in clients["A"].positions if p["symbol"] == "S002"]
            partial_done = True
            checks.check(
                "4 a partial fill ends with an OCO stop on the filled shares, tracked as a sell",
                bool(settled) and settled[-1].get("side") == "sell"
                and int(settled[-1].get("qty") or 0) == 3
                and bool(ocos) and bool(stop_legs) and float(stop_legs[0].get("qty") or 0) == 3
                and bool(held) and float(held[0]["qty"]) == 3,
                "settled=%r oco=%r stop_legs=%d held=%r"
                % ([{k: p.get(k) for k in ("symbol", "side", "kind", "qty")} for p in settled],
                   [(o.get("id"), o.get("status")) for o in ocos], len(stop_legs),
                   [(p["symbol"], p["qty"]) for p in held]))

        # the bracket rests, and the broker fills three shares of it while it rests
        if partial_done is None and not partial_armed:
            resting = [p for p in engine.accounts["A"].pending
                       if p.get("symbol") == "S002" and p.get("side") == "buy"]
            if resting:
                oid = resting[0]["order_id"]
                px = float((clients["A"].orders[oid] or {}).get("limit_price") or 50.0)
                clients["A"].fill_partial(oid, 3, px, kill_legs=True)
                partial_armed, armed_at = True, idx
        engine.watcher.join(5)
        violations.extend(bars_violations(market, now[0], NAMES))

        # the first cycle after the opening bar exists: the candle it decided on is the last one
        if first_bar_spot is None and market.bars_for("S001"):
            last = market.bars_for("S001")[-1]
            last_et = marketdata.parse_iso(last["t"]).astimezone(EST)
            first_bar_spot = (last_et, last.get("n"))
            checks.check(
                "1 no bar is read before its minute has ended",
                last_et.strftime("%H:%M") < now[0].strftime("%H:%M") and int(last.get("n") or 0) == 2,
                "at %s the last S001 bar is %s ET with %s prints"
                % (now[0].strftime("%H:%M"), last_et.strftime("%H:%M"), last.get("n")))

    # ---- 1, the accumulated check: no bar of a future minute, no minute twice, all day
    checks.check("1 no bar is read before its minute has ended", not violations,
                 "%d violations%s" % (len(violations), (": " + "; ".join(violations[:3])) if violations else ""))

    # ---- the close and the confirmation
    now[0] = at("15:50", 1)
    engine.close(now[0])
    now[0] = at("15:52", 1)
    confirmed = engine.confirm(now[0])
    engine.watcher.join(5)

    # ---- 3. nothing left open anywhere
    left = {}
    for name, acc in engine.accounts.items():
        acc.refresh()
        left[name] = {"positions": [(p["symbol"], p["qty"]) for p in acc.positions],
                      "pending": [p.get("order_id") for p in acc.pending],
                      "live_at_broker": [(o.get("id"), o.get("symbol"), o.get("type"),
                                          (o.get("parent_id") or "")[:6])
                                         for o in live_orders(acc.client)]}
    checks.check(
        "3 after the 15:50 flatten there are zero positions and zero live orders",
        all(not v["positions"] and not v["pending"] and not v["live_at_broker"] for v in left.values())
        and not confirmed.get("problems"),
        json.dumps(left))

    # the day's own shape: it traded, closed and confirmed, and the chain says so
    kinds = [r.get("kind") or r.get("event") for r in records(engine, "decisions.jsonl")]
    checks.check("the day traded, closed and confirmed",
                 "entry_decision" in kinds and "close_1550" in kinds and "close_confirmed" in kinds
                 and partial_done is not None and rebuilt is not None,
                 "partial=%r rebuild=%r" % (partial_done, rebuilt))

    # equity.jsonl is appended every cycle and is the source of the report's equity series, and it was
    # the one configured log nothing in the suite held: deleting the append left every test green while
    # the report's equity block went silently empty. A full session writes it, so a full session says so.
    equity = records(engine, "equity.jsonl")
    checks.check("the session wrote equity.jsonl and the chain holds it",
                 bool(equity) and all(r.get("account") and r.get("minute") for r in equity)
                 and "equity.jsonl" in engine.chain.report()["files"],
                 "records=%d" % len(equity))

    checks.assert_all()


# ---------------------------------------------------------------- the two halves that keep the day honest
def test_the_frame_check_goes_red_for_an_engine_outside_monday():
    """Assertion 6 is only worth having if it fails when the engine is not monday's.

    This is the check fed the values a legacy-engine day would produce: a class from another module
    and a cycle whose frames are under `engine/`. Both readings must go red, and the honest one -
    monday's own class and monday's own frames - must pass, or the assertion proves nothing.
    """
    ok, detail = day_runs_mondays_code("monday.engine",
                                       {"monday/engine.py", "monday/accounts.py", "monday/signals.py"})
    assert ok, detail
    ok, detail = day_runs_mondays_code("engine.engine",
                                       {"engine/engine.py", "engine/broker.py"})
    assert not ok and "engine.engine" in detail and "monday/engine.py" in detail, detail
    ok, detail = day_runs_mondays_code("monday.engine",
                                       {"monday/engine.py", "monday/accounts.py", "engine/engine.py"})
    assert not ok and "retired engine" in detail, detail


def test_a_baseline_read_that_cannot_finish_refuses_the_session(tmp_path):
    """The other half of assertion 2: the day is refused rather than run on half a baseline.

    The same data client the day uses, except that it always has another page, so the read ends on
    its cap with a token still present - the state that used to be accepted as a baseline for the
    names that happened to arrive.
    """
    cfg = home_config(tmp_path)
    cfg["vol_baseline"] = {"build": True, "days": 30, "symbol_batch": 25}
    clients = brokers()
    clients["data"] = gr5.BatchClient()
    clients["data"].token_forever = True
    now = [at("09:29", 1)]
    market = marketdata.LiveMarket(NAMES, now_fn=lambda: now[0])
    engine = MondayEngine(str(tmp_path), cfg=cfg, market=market, clients=clients, clock=lambda: now[0])
    engine.attach_accounts()
    with pytest.raises(marketdata.BaselineUnavailable):
        engine.preopen(now[0])
    assert engine.state.get("session_refused"), engine.state.get("session_refused")
    assert not engine.state.get("preopen_done"), "the session pre-opened on a baseline it could not read"
    rows = records(engine, "system.jsonl")
    assert [r for r in rows if r.get("event") == "vol_baseline_failed" and r.get("alert")], rows[-3:]
