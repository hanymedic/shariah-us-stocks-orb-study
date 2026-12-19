"""SPEC v09 §11.10: the random-entry test. Do the entry conditions add anything over chance?

It runs on the development window only, after the V0 run, on the same data and through the same
code paths. The holdout is never used for it: every day is checked against the holdout boundary
through the holdout module's own gate before anything is read, and the gate is built without an
unseal token, so an opened seal does not open the holdout to this test.

Two variants, `runs` runs each (200 by default, the spec's number):

- **R-time** keeps every V0 trade's name and day. The entry minute is drawn uniformly over that
  day's entry-window minutes in which the name passes the §5 guards. Conditions 1-6 are not
  required (and neither is 7, which is a condition, not a guard). A minute that collides with a full
  slot, a cooldown or a ban is redrawn; if none remains, the trade is skipped and counted.
- **R-name** keeps every V0 trading day and its number of V0 entries. The names are drawn uniformly
  from that day's tradable names that pass the guards, and the minutes as in R-time.

Seeds 1 to `runs` for each variant, numpy's default generator (PCG64). Each seed's generator is
created once and consumed in day order, so a run is a function of its seed and the day list only.

The metric is the mean R per trade after costs, with the mean daily dollars on the $100,000-per-day
basis beside it. Exits, levels and costs are V0's: the random entry is filled by V0's limit rule
against the recorded path, its levels come from the same rounding, and its exits, daily stop and
flatten call the same functions `engine.simulate_day` calls, in the same minute order (daily stop,
exits, entries, then the flatten). `v0_parity` in the report replays V0's own entries through this
path every day and says whether it reproduces V0's trades exactly; a mismatch means this module has
drifted from the engine and the run is not a result.

The draw reads the whole day's guard results to know which minutes are eligible. That is a property
of the null model, not a decision: nothing about an entry, an exit or a fill reads a bar after its
own minute.

    python3 -m monday.replay.random_entry --store <store> --out <out> [--runs 200]
    python3 -m monday.replay.random_entry --synthetic 6 --out out --no-holdout --runs 5
"""
import argparse
import copy
import json
import os
import sys
from datetime import timedelta

import numpy as np

from . import bars as bars_mod
from . import books as books_mod
from . import corporate
from . import engine as E
from . import holdout
from . import quote_source as qs
from . import signals as sig

VARIANTS = ("R-time", "R-name")
DEFAULT_RUNS = 200
BOOK = "V0"
POLICY = "stop_first"
GENERATOR = "numpy.random.default_rng (PCG64)"
PER_DAY_START = 100000.0
REPORT_FILE = "random_entry.json"
SEED_LOG_FILE = "random_entry_seeds.jsonl"

# the decision table of §11.10, fixed before the first run; the readings are the spec's words
READINGS = {
    "both": "the signal adds value, both in when it enters and in where",
    "name_only": "the value lies in which name-days the conditions pick, not in the minute of entry",
    "none": "no evidence that the conditions add anything over random entries with the same exits",
}
RULES = {
    "both": "above the 95th percentile of R-time and of R-name",
    "name_only": "above the 95th percentile of R-name, but not of R-time",
    "none": "not above the 95th percentile of R-name",
}


class RandomEntryError(RuntimeError):
    """The test cannot run on what it was given."""


def v0_spec():
    return next(b for b in books_mod.BOOKS if b.name == BOOK)


# ------------------------------------------------------------------------------------ the holdout
def refuse_holdout(days, holdout_start):
    """Raise HoldoutSealed if any day is inside the holdout. The test never uses the holdout.

    The check is the holdout module's own gate, built without an unseal token: §11.10 says the
    holdout is never used for this test, so an opened seal does not open it here.
    """
    if not holdout_start:
        return
    feed = holdout.BlindFeed({}, [str(d) for d in days], holdout_start=str(holdout_start))
    for d in days:
        feed.session(str(d))


def _sealed_kw(kw, holdout_start):
    """simulate_day's keyword arguments with the holdout closed, whatever the seal says."""
    kw = dict(kw or {})
    for k in ("books", "dump", "dump_label", "policy", "unseal_token", "frozen_rules_sha",
              "holdout_start", "start", "starts"):
        kw.pop(k, None)
    kw["holdout_start"] = holdout_start
    return kw


# ------------------------------------------------------------------------------------ the V0 run
def run_v0_day(day, day_bars, history, holdout_start=None, start=PER_DAY_START, **kw):
    """V0 for one day, through `engine.simulate_day` itself."""
    kw = _sealed_kw(kw, holdout_start)
    return E.simulate_day(day, day_bars, history, policy=POLICY, books=[v0_spec()], start=start,
                          **kw)


def v0_entries(res):
    """[(symbol, decision bar)] of V0's filled entries that opened a position, in decision order."""
    out = []
    for d in res.decisions:
        if d.get("kind") == "entry_filled" and d.get("book") == BOOK:
            out.append((d["symbol"], int(d["i"])))
    return out


# ------------------------------------------------------------------------------------ one day
class DayContext:
    """One development day prepared once and replayed by every seed of both variants."""


def prepare_day(day, day_bars, history, entries, tape=None, tradable=None, qqq=None, halted=None,
                halted_minutes=None, session_end_i=None, latency_s=E.DECISION_LATENCY_S,
                arrival_s=E.ORDER_ARRIVAL_S, splits=None, holdout_start=None,
                entry_window=E.ENTRY_WINDOW_S,
                start=PER_DAY_START, **_unused):
    """The day's data through the gate, and the §5 guard result for every tradable name-minute.

    The setup is simulate_day's: the same minute indexing, the same blanking after the calendar's
    close, the same gate (here without an unseal token), the same quote source, the same close,
    flatten and entry deadline.
    """
    day_bars = {s: bars_mod.minute_index(b) for s, b in bars_mod.normalise_day(day_bars).items()}
    if session_end_i is not None:
        end = int(session_end_i)
        day_bars = {s: [(b if (b is None or int(b["i"]) <= end) else None) for b in bars]
                    for s, bars in day_bars.items()}
    halted = halted or set()
    halted_minutes = halted_minutes or {}

    def is_halted(sym, i):
        if halted_minutes:
            return i in (halted_minutes.get(sym) or ())
        return sym in halted

    ctx = DayContext()
    ctx.day = day
    ctx.day_open = E._day_open(day)
    ctx.day_bars = day_bars
    ctx.qqq_bars = qqq if qqq is not None else day_bars.get(E.BENCHMARK)
    symbols = [s for s in sorted(day_bars) if s != E.BENCHMARK]
    store, days = E._store_from(day_bars, history, day)
    # the gate with the holdout closed: HoldoutSealed for any day from the boundary on
    feed = corporate.gated_feed(store, days, splits, holdout_start=holdout_start)
    ses = feed.session(day)
    ctx.source = (qs.TapeQuoteSource(tape, day, ctx.day_open) if tape is not None
                  else qs.DerivedPath(day_bars, day, ctx.day_open))
    if float(latency_s) > 60.0:
        raise ValueError("declared decision latency %.1f s is longer than the minute" % latency_s)
    ctx.latency_s = float(latency_s)
    ctx.arrival_s = float(arrival_s)
    # §9.3: the order lifetime is the run's declared window, as the engine reads it
    ctx.entry_window_s = E.entry_window_s(entry_window)
    ctx.start = float(start)
    last_bar = max((b["i"] for bars in day_bars.values() for b in bars if b is not None),
                   default=sig.SESSION_CLOSE_I)
    close_i = min(int(session_end_i) if session_end_i is not None else int(last_bar),
                  int(sig.SESSION_CLOSE_I))
    ctx.flat_i = max(0, close_i - int(sig.FLATTEN_BEFORE_CLOSE_MIN))
    ctx.entry_last = sig.entry_last_i(ctx.flat_i)
    # every completed bar of the day, read through the gate once at the flatten; the minute loop
    # below reads bar i at minute i only, which is the bar the engine's gated read serves there
    ses.advance_to(ctx.flat_i + 1)
    ctx.seen = {s: bars_mod.minute_index(ses.bars(s)) for s in symbols}
    ctx.any_bar = {i for bars in ctx.seen.values() for i, b in enumerate(bars) if b is not None}
    pool = [s for s in symbols if tradable is None or s in tradable]
    ctx.pool_names = pool
    ctx.eligible, ctx.quotes = {}, {}
    ctx.guard_counts = {"window_name_minutes": 0, "no_bar": 0, "halted": 0, "NoQuote": 0,
                        "StaleQuote": 0, "CrossedQuote": 0, "eligible": 0}
    for sym in pool:
        bars = ctx.seen.get(sym) or []
        mins = []
        for i in range(sig.ENTRY_FIRST_I, ctx.entry_last + 1):
            ctx.guard_counts["window_name_minutes"] += 1
            # stale candle: the decision is on candle i, so the name must have one
            if i >= len(bars) or bars[i] is None:
                ctx.guard_counts["no_bar"] += 1
                continue
            if is_halted(sym, i):
                ctx.guard_counts["halted"] += 1
                continue
            # no quote, crossed quote, stale quote: the decision quote at the decision instant,
            # through the same two calls the engine makes
            at_send = ctx.day_open + timedelta(seconds=E.entry_window_start_s(i, ctx.latency_s))
            try:
                quote = qs.check(qs.snapshot(ctx.source, sym, at_send), at_send)
            except (qs.NoQuote, qs.StaleQuote, qs.CrossedQuote) as e:
                ctx.guard_counts[type(e).__name__] += 1
                continue
            mins.append(i)
            ctx.quotes[(sym, i)] = quote
        ctx.guard_counts["eligible"] += len(mins)
        if mins:
            ctx.eligible[sym] = mins
    # the names that pass the guards: R-name's urn
    ctx.name_pool = sorted(ctx.eligible)
    ctx.entries = list(entries)
    return ctx


def _edge(ctx, sym, i):
    bars = ctx.seen[sym]
    return sig.gain_from_open(bars, i) - (sig.gain_from_open(ctx.qqq_bars, i) if ctx.qqq_bars else 0.0)


class SimOutcome:
    def __init__(self):
        self.trades = []
        self.collision = None      # (plan entry, reason) of the first collision, or None
        self.unfilled = 0
        self.unsized = 0
        self.unresolved = 0
        self.ambiguous = 0

    def copy(self):
        o = SimOutcome()
        o.trades = list(self.trades)
        o.unfilled, o.unsized = self.unfilled, self.unsized
        o.unresolved, o.ambiguous = self.unresolved, self.ambiguous
        return o


# The quotes, fills and exit prices a day can produce do not depend on which entries were drawn, so
# they are read once per day and shared by every run: the same calls, made once.
def _snap(acct):
    """A copy of an account deep enough for a replay to resume from it.

    Every container on the account is copied one level, and each open position's own dict too,
    because those are what a minute mutates; a closed trade's record is never changed after it is
    written, so the records themselves are shared.
    """
    a = copy.copy(acct)
    for k, v in vars(acct).items():
        if isinstance(v, (dict, list, set)):
            setattr(a, k, copy.copy(v))
    a.positions = {}
    for s, pos in acct.positions.items():
        q = dict(pos)
        if isinstance(q.get("b"), dict):
            q["b"] = dict(q["b"])
        a.positions[s] = q
    return a


def _cached(ctx, key, fn):
    cache = ctx.__dict__.setdefault("_cache", {})
    if key not in cache:
        cache[key] = fn()
    return cache[key]


def _trigger_quote(ctx, sym, i):
    return _cached(ctx, ("trigger", sym, i),
                   lambda: E._quote_at(ctx.source, sym, i, ctx.day_open, trigger=True))


def _entry_fill(ctx, sym, i, quote, widened):
    """V0's limit order against the recorded path: the engine's calls, with the run's order lifetime."""
    def fill():
        lim = books_mod.entry_limit(quote.ask, widened=widened)
        # the span, not the single minute, exactly as the engine hands it to the resting order
        path = ctx.source.path_span(sym, i + 1, i + 3)
        send_s = E.entry_window_start_s(i, ctx.latency_s)
        rec = books_mod.rest_against_path(path, lim["limit"], send_s, ctx.entry_window_s,
                                          arrival_s=ctx.arrival_s, prior_ask=quote.ask)
        return lim, rec
    return _cached(ctx, ("fill", sym, i, bool(widened)), fill)


def _engine_exit_price(ctx, sym, i, close_px):
    return _cached(ctx, ("exitq", sym, i, close_px),
                   lambda: E._exit_price_q(ctx.source, sym, i, close_px, ctx.day_open))


def simulate(ctx, plan, policy=POLICY, resume=None, checkpoints=None):
    """V0's account over the day with the planned entries in place of the conditions.

    `plan`: [{"k": n, "sym": s, "i": decision bar}]. Stops at the first collision, because every
    later minute depends on that entry, and returns it; with none, returns the day's trades.
    The minute is the engine's: the daily stop, then the exits, then the entries, then the flatten.

    `checkpoints`, when given, receives the state at the start of every minute that holds a planned
    entry; `resume=(minute, account, outcome)` starts from such a state instead of the open.
    """
    spec = v0_spec()
    if not plan and resume is None:
        return SimOutcome()            # no entry, no position: nothing can happen all day
    if resume is not None:
        first, acct, out = resume
    else:
        first, acct, out = 0, books_mod.BookAccount(spec, start=ctx.start), SimOutcome()
    by_minute = {}
    for p in plan:
        by_minute.setdefault(int(p["i"]), []).append(p)
    for i, ps in by_minute.items():
        # the engine's priority inside one minute: the strongest against QQQ first
        ps.sort(key=lambda p: (-_cached(ctx, ("edge", p["sym"], i),
                                        lambda: _edge(ctx, p["sym"], i)), p["sym"], p["k"]))
    seen = ctx.seen
    flat_i = ctx.flat_i
    for i in range(int(first), flat_i + 1):
        if checkpoints is not None and i in by_minute:
            checkpoints[i] = (_snap(acct), out.copy())
        if not acct.positions and i not in by_minute and i != flat_i:
            continue
        if i not in ctx.any_bar and i != flat_i:
            continue
        need = set(acct.positions) | {p["sym"] for p in by_minute.get(i, ())}
        mk = {s: ctx.day_bars[s][i]["c"] for s in need
              if i < len(ctx.day_bars.get(s) or ()) and ctx.day_bars[s][i] is not None}

        # ---- exits, on bar i (engine.simulate_day, the A path)
        for sym in sorted(list(acct.positions)):
            pos = acct.positions[sym]
            if i < pos["entry_minute"]:
                continue
            bar = seen[sym][i] if i < len(seen[sym]) else None
            if bar is None:
                continue
            on_fill_bar = (pos["entry_minute"] == i)
            probe = dict(pos)
            probe["b"] = pos.get("b")
            if on_fill_bar and policy != "target_first":
                probe["target"] = None
            bid, defect = _trigger_quote(ctx, sym, i)
            # B1: a triggered stop is priced at the bid when the market reached it, as the engine does
            stop_path = E._stop_path(ctx.source, sym, i,
                                     after_s=(pos["meta"].get("fill_t") if on_fill_bar else None))
            one = books_mod.exit_for_bar(bar, probe, policy, bid=bid, quote_defect=bool(defect),
                                         path=stop_path)
            outs = [dict(one, shares=probe["shares"])] if one else []
            if not outs:
                if pos.get("trail"):
                    books_mod.update_trail(pos, bar)
                continue
            for o in outs:
                if on_fill_bar:
                    o["ambiguous"] = True
                extra = {k: o[k] for k in ("defect_of", "defect_reason", "waited_candles",
                                           "rule", "priced_without_quote", "fill_source")
                         if k in o}
                if o.get("kind") == "quote-defect":
                    extra["quote_defect"] = True
                if defect and o.get("kind") not in ("quote-defect",):
                    extra.setdefault("quote_defect_at_trigger", defect)
                trade = acct.close_part(sym, o["price"], i, o["kind"], o["shares"],
                                        o["ambiguous"], i, extra=extra)
                if trade is None:
                    continue
                out.trades.append(trade)
                if o["ambiguous"]:
                    out.ambiguous += 1

        # ---- the daily stop
        if not acct.halted and acct.equity(mk) <= acct.daily_stop:
            for sym in sorted(list(acct.positions)):
                _engine_close(ctx, acct, out, sym, i, mk, "daily-stop")
            acct.halted = True

        # ---- entries, at the close of bar i
        if sig.ENTRY_FIRST_I <= i <= ctx.entry_last:
            for p in by_minute.get(i, ()):
                sym = p["sym"]
                quote = ctx.quotes[(sym, i)]
                can, why = acct.can_enter(sym, i, mk)
                if not can:
                    out.collision = (p, why)
                    return out
                lim, rec = _entry_fill(ctx, sym, i, quote, spec.widened)
                if not rec["filled"]:
                    out.unfilled += 1
                    continue
                price = rec["fill_price"]
                shares = acct.size(price, mk)
                if shares <= 0:
                    out.unsized += 1
                    continue
                paid = books_mod.paid_price(price)
                stop = books_mod.stop_for(spec, paid)
                target = books_mod.target_for(spec, paid)
                acct.open(sym, price, shares, stop, target, i + 1,
                          meta=dict(lim, fill_t=rec.get("fill_t")), bar=i)

        # ---- the flatten
        if i == flat_i:
            for sym in sorted(list(acct.positions)):
                _engine_close(ctx, acct, out, sym, i, mk, "time")
    return out


def _engine_close(ctx, acct, out, sym, i, mk, kind):
    """The daily stop's and the flatten's exit, priced as the engine prices it."""
    close_px = mk.get(sym)
    if close_px is None:
        close_px = E._last_close_at_or_before(ctx.seen.get(sym), i)
    if close_px is None:
        out.unresolved += 1
        return None
    px, src, defect = _engine_exit_price(ctx, sym, i, close_px)
    k, extra = E._engine_exit_kind(kind, defect, src)
    trade = acct.close(sym, px, i, k, False, i, extra=extra)
    out.trades.append(trade)
    return trade


# ------------------------------------------------------------------------------------ the draws
def _draw(rng, remaining):
    """Take one minute uniformly from `remaining` (removing it), or None when none remains."""
    if not remaining:
        return None
    return remaining.pop(int(rng.integers(len(remaining))))


def draw_day(ctx, variant, rng, resume=True):
    """One random day of `variant`. Returns (SimOutcome, stats).

    Collisions are resolved in minute order: the day is simulated, the first entry that meets a
    full slot, a cooldown or a ban is given a new minute drawn uniformly from its minutes not yet
    tried, and the day is simulated again from the last state before either minute (every earlier
    minute is unchanged). The final day is one in which no planned entry collided. A trade whose
    minutes all collided is skipped and counted. resume=False replays every attempt from the open
    (the same result, slower; kept so a test can prove the resume changes nothing).
    """
    stats = {"planned": len(ctx.entries), "skipped": 0, "skipped_no_minute": 0,
             "skipped_all_collided": 0, "skipped_no_name": 0, "redraws": 0, "collisions": {}}
    if variant == "R-time":
        names = [sym for sym, _i in ctx.entries]
    elif variant == "R-name":
        if ctx.name_pool:
            names = [ctx.name_pool[int(rng.integers(len(ctx.name_pool)))] for _ in ctx.entries]
        else:
            names = [None for _ in ctx.entries]
    else:
        raise ValueError("unknown variant %r" % (variant,))
    plan = []
    for k, sym in enumerate(names):
        if sym is None:
            stats["skipped"] += 1
            stats["skipped_no_name"] += 1
            continue
        remaining = list(ctx.eligible.get(sym) or ())
        i = _draw(rng, remaining)
        if i is None:
            stats["skipped"] += 1
            stats["skipped_no_minute"] += 1
            continue
        plan.append({"k": k, "sym": sym, "i": i, "remaining": remaining})
    checkpoints = {}
    out = simulate(ctx, plan, checkpoints=checkpoints)
    while out.collision is not None:
        p, why = out.collision
        stats["collisions"][why] = stats["collisions"].get(why, 0) + 1
        was = int(p["i"])
        i = _draw(rng, p["remaining"])
        if i is None:
            plan = [q for q in plan if q is not p]
            stats["skipped"] += 1
            stats["skipped_all_collided"] += 1
            r = was
        else:
            p["i"] = i
            stats["redraws"] += 1
            r = min(was, i)
        # the state at the start of any minute up to r is unchanged; a later one is not
        for c in [c for c in checkpoints if c > r or not resume]:
            del checkpoints[c]
        resume = None
        if checkpoints:
            c = max(checkpoints)
            acct, done = checkpoints[c]
            resume = (c, _snap(acct), done.copy())
        out = simulate(ctx, plan, resume=resume, checkpoints=checkpoints)
    stats["entries"] = [(q["sym"], q["i"]) for q in sorted(plan, key=lambda q: q["k"])]
    stats["unfilled"] = out.unfilled
    stats["unsized"] = out.unsized
    stats["unresolved"] = out.unresolved
    return out, stats

def parity(ctx, v0_trades):
    """V0's own entries replayed through this module: True when the trades are V0's exactly."""
    plan = [{"k": k, "sym": s, "i": i, "remaining": []} for k, (s, i) in enumerate(ctx.entries)]
    out = simulate(ctx, plan)
    return (out.collision is None and _trade_keys(out.trades) == _trade_keys(v0_trades)), out


def _trade_keys(trades):
    return sorted((t["symbol"], t.get("entry_bar"), t.get("exit_i"), t["kind"],
                   round(float(t["shares"]), 6), round(float(t["pnl"]), 6)) for t in trades)


# ------------------------------------------------------------------------------------ the run
class _Acc:
    def __init__(self):
        self.n = 0
        self.r_sum = 0.0
        self.pnl = 0.0
        self.sessions = 0
        self.counts = {"planned": 0, "skipped": 0, "skipped_no_minute": 0,
                       "skipped_all_collided": 0, "skipped_no_name": 0, "redraws": 0,
                       "unfilled": 0, "unsized": 0, "unresolved": 0}
        self.collisions = {}

    def add(self, trades, stats=None):
        self.sessions += 1
        for t in trades:
            self.n += 1
            self.r_sum += float(t["r"])
            self.pnl += float(t["pnl"])
        for k in self.counts:
            self.counts[k] += int((stats or {}).get(k) or 0)
        for k, v in ((stats or {}).get("collisions") or {}).items():
            self.collisions[k] = self.collisions.get(k, 0) + v

    def mean_r(self):
        return self.r_sum / self.n if self.n else None

    def mean_daily(self):
        return self.pnl / self.sessions if self.sessions else None


def run(days, load, runs=DEFAULT_RUNS, holdout_start=None, variants=VARIANTS, start=PER_DAY_START,
        seed_log=None, progress=None):
    """The whole test over `days`, in day order.

    load(day) -> (day_bars, history, kw), kw being simulate_day's keyword arguments for the day.
    Returns the report dict. Refuses (HoldoutSealed) before reading anything if a day is in the
    holdout.
    """
    days = list(days)
    if int(runs) < 1:
        raise ValueError("runs must be at least 1")
    refuse_holdout(days, holdout_start)
    seeds = list(range(1, int(runs) + 1))
    gens = {v: {s: np.random.default_rng(s) for s in seeds} for v in variants}
    accs = {v: {s: _Acc() for s in seeds} for v in variants}
    v0 = _Acc()
    parity_bad = []
    guard_totals = {}
    v0_entry_days = 0
    for day in days:
        day_bars, history, kw = load(day)
        res = run_v0_day(day, day_bars, history, holdout_start=holdout_start, start=start, **kw)
        v0_trades = res.trades_for(BOOK)
        v0.add(v0_trades)
        ents = v0_entries(res)
        v0.counts["planned"] += len(ents)
        if ents:
            v0_entry_days += 1
        ctx = prepare_day(day, day_bars, history, ents, start=start,
                          **_sealed_kw(kw, holdout_start))
        for k, v in ctx.guard_counts.items():
            guard_totals[k] = guard_totals.get(k, 0) + v
        ok, _out = parity(ctx, v0_trades)
        if not ok:
            parity_bad.append(str(day))
        for v in variants:
            for s in seeds:
                out, stats = draw_day(ctx, v, gens[v][s])
                accs[v][s].add(out.trades, stats)
        if progress:
            progress(day, len(v0_trades))
    report = build_report(days, v0, accs, seeds, variants, parity_bad, guard_totals, v0_entry_days,
                          holdout_start, start)
    if seed_log:
        with open(seed_log, "w") as f:
            for v in variants:
                for row in report["variants"][v]["runs"]:
                    f.write(json.dumps(dict(row, variant=v, generator=GENERATOR)) + "\n")
    return report


def _r4(x):
    return None if x is None else round(float(x), 6)


def percentile_of(value, dist):
    """V0's percentile in a distribution: the share of runs below it, ties counted half, in %."""
    if value is None or not dist:
        return None
    below = sum(1 for x in dist if x < value)
    ties = sum(1 for x in dist if x == value)
    return 100.0 * (below + 0.5 * ties) / len(dist)


def distribution(dist):
    if not dist:
        return {"median": None, "p5": None, "p95": None}
    p5, p50, p95 = np.percentile(np.asarray(dist, dtype=float), [5, 50, 95])
    return {"median": float(p50), "p5": float(p5), "p95": float(p95)}


def decide(v0_mean_r, p95_time, p95_name):
    """The decision table of §11.10. Returns (case, reading); case None when it cannot be read."""
    if v0_mean_r is None or p95_name is None:
        return None, ("not computable: %s" % ("V0 has no trades" if v0_mean_r is None
                                               else "no R-name run produced a trade"))
    above_name = v0_mean_r > p95_name
    if not above_name:
        return "none", READINGS["none"]
    if p95_time is None:
        return None, "not computable: no R-time run produced a trade"
    if v0_mean_r > p95_time:
        return "both", READINGS["both"]
    return "name_only", READINGS["name_only"]


def build_report(days, v0, accs, seeds, variants, parity_bad, guard_totals, v0_entry_days,
                 holdout_start, start):
    v0_mean_r = v0.mean_r()
    doc = {
        "test": "SPEC v09 §11.10 random-entry test",
        "book": BOOK,
        "window": "development",
        "holdout_start": holdout_start,
        "holdout_used": False,
        "sessions": len(days),
        "first_day": str(days[0]) if days else None,
        "last_day": str(days[-1]) if days else None,
        "per_day_start_usd": start,
        "metric": "mean R per trade after costs; mean daily dollars on the $100,000-per-day basis "
                  "beside it (total P&L over the sessions run, every session counted)",
        "generator": GENERATOR,
        "runs_per_variant": len(seeds),
        "percentile_method": "numpy.percentile, linear interpolation; V0's percentile is the share "
                             "of runs whose mean R is below V0's, ties counted half",
        "v0": {"trades": v0.n, "entries": v0.counts["planned"], "entry_days": v0_entry_days,
               "mean_r": _r4(v0_mean_r), "mean_daily_usd": _r4(v0.mean_daily())},
        "v0_parity": {"ok": not parity_bad, "mismatch_days": parity_bad,
                      "meaning": "V0's own entries replayed through the random-entry path give V0's "
                                 "trades exactly; a mismatch means the path drifted from the engine "
                                 "and the run is not a result"},
        "guards": guard_totals,
        "guards_note": "name-minutes of the tradable names in the entry window, by the first §5 "
                       "guard that refused them. The quote guards read the recorded tape, and §11.3 "
                       "records quotes for the minutes where conditions 1-6 held and for open "
                       "positions; a minute the tape does not hold fails the no-quote guard here, "
                       "so a large NoQuote count says the tape, not the market, limited the draw",
        "variants": {},
    }
    p95 = {}
    for v in variants:
        rows, dist, daily = [], [], []
        skipped = 0
        no_trade_runs = []
        for s in seeds:
            a = accs[v][s]
            m = a.mean_r()
            rows.append({"seed": s, "trades": a.n, "mean_r": _r4(m),
                         "mean_daily_usd": _r4(a.mean_daily()),
                         **{k: a.counts[k] for k in a.counts}, "collisions": dict(a.collisions)})
            skipped += a.counts["skipped"]
            if m is None:
                no_trade_runs.append(s)
            else:
                dist.append(m)
                daily.append(a.mean_daily())
        d = distribution(dist)
        p95[v] = d["p95"]
        doc["variants"][v] = {
            "seeds": list(seeds),
            "runs": rows,
            "runs_without_trades": no_trade_runs,
            "mean_r": {k: _r4(x) for k, x in d.items()},
            "mean_daily_usd": {k: _r4(x) for k, x in distribution(daily).items()},
            "v0_percentile": _r4(percentile_of(v0_mean_r, dist)),
            "skipped_random_trades": skipped,
        }
    case, reading = decide(v0_mean_r, p95.get("R-time"), p95.get("R-name"))
    doc["decision"] = {"case": case, "rule": RULES.get(case), "reading": reading,
                       "valid": bool(case) and not parity_bad}
    return doc


# ------------------------------------------------------------------------------------ the CLI
def _store_loader(store, days, meta, splits, session_ends):
    from . import cli

    def load(day):
        day_bars, history, rank, atr, k, _cal = cli.per_day_inputs(store, day, splits)
        kw = cli._session_kwargs(store, day, day_bars, rank, atr, k, meta, splits, session_ends,
                                 [v0_spec()], seal=None, dumper=None)
        kw["session_end_i"] = session_ends.get(str(day)) if session_ends else None
        return day_bars, history, kw
    return load


def main(argv=None):
    from . import cli
    ap = argparse.ArgumentParser(prog="python3 -m monday.replay.random_entry",
                                 description="SPEC §11.10: the random-entry test, development "
                                             "window only, after the V0 run, same data and code.")
    ap.add_argument("--store")
    ap.add_argument("--synthetic", type=int, default=0,
                    help="N synthetic sessions: machinery only, never a result")
    ap.add_argument("--out", default="out")
    ap.add_argument("--runs", type=int, default=DEFAULT_RUNS,
                    help="runs per variant, seeds 1..N (default %d, the spec's number)" % DEFAULT_RUNS)
    ap.add_argument("--rules", default=None, help="the frozen rules file, for the declared latency")
    ap.add_argument("--holdout-start", default=None)
    ap.add_argument("--no-holdout", action="store_true",
                    help="a scratch run on a fixture store with no boundary; never a result")
    ap.add_argument("--day", default=None)
    ap.add_argument("--days", default=None, help="FILE holding a JSON list of sessions")
    ap.add_argument("--start", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--coverage", default=None, action="append")
    ap.add_argument("--no-coverage-gate", action="store_true")
    ap.add_argument("--no-session-calendar", action="store_true")
    ap.add_argument("--arrival-latency-ms", type=float, default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.runs < 1:
        ap.error("--runs must be at least 1")

    os.makedirs(a.out, exist_ok=True)
    if a.synthetic:
        days = ["2025-02-%02d" % (d + 1) for d in range(a.synthetic)]
        store = cli._SyntheticStore(days)
        explicit = False
    else:
        if not a.store:
            ap.error("--store or --synthetic is required")
        store = cli.Store(a.store)
        explicit = bool(a.day or a.days)
        if a.day:
            if a.day not in store.days:
                ap.error("--day %s is not in the store's days.json" % a.day)
            days = [a.day]
        elif a.days:
            want = set(json.load(open(a.days)))
            days = [d for d in store.days if d in want]
        elif a.start:
            days = [d for d in store.days if d >= a.start]
        else:
            days = list(store.days)
    # B2 (§11.5): the seal is the data root's, read whatever --out this run writes to; a stray seal
    # in --out is refused, and --no-holdout is refused once the data root is sealed.
    home = a.store if (a.store and not a.synthetic) else a.out
    try:
        if home != a.out:
            holdout.refuse_stray(a.out, home)
        if a.no_holdout and not a.synthetic and holdout.sealed_boundary(home):
            raise holdout.SealError(
                "--no-holdout asks for a run with no boundary, and the data root is sealed at %s. "
                "§11.10: the holdout is never used for the random-entry test. Nothing was run."
                % holdout.sealed_boundary(home))
        boundary = holdout.require_boundary(home, a.holdout_start,
                                            allow_unbounded=bool(a.no_holdout or a.synthetic))
    except holdout.SealError as e:
        raise SystemExit(str(e))
    if boundary:
        inside = [d for d in days if d >= boundary]
        if inside and explicit:
            raise SystemExit("%d requested session(s) are inside the holdout (from %s), starting "
                             "with %s. §11.10: the holdout is never used for the random-entry test. "
                             "Nothing was run." % (len(inside), boundary, inside[0]))
        days = [d for d in days if d < boundary]
    if a.limit:
        days = days[:a.limit]
    if not days:
        raise SystemExit("no development session to run")

    latency_s, latency_source = cli.declared_latency(a.rules)
    meta = {"latency_s": latency_s, "data_source": "synthetic" if a.synthetic else "sip",
            "arrival_s": (float(a.arrival_latency_ms) / 1000.0 if a.arrival_latency_ms is not None
                          else float(E.ORDER_ARRIVAL_S)),
            "coverage_files": [p.strip() for x in (a.coverage or []) for p in str(x).split(",")
                               if p.strip()]}
    try:
        cli.require_coverage(days, meta, allow_missing=bool(a.no_coverage_gate or a.synthetic))
    except cli.CoverageIncomplete as e:
        raise SystemExit("the random-entry test stopped: %s" % e)
    splits = corporate.require(corporate.store_path(store) or store, days, what="the random-entry test")
    try:
        session_ends = (cli.require_session_ends(store, days,
                                                 allow_missing=bool(a.no_session_calendar
                                                                    or a.synthetic))
                        if hasattr(store, "days") else {})
    except cli.MissingCalendar as e:
        raise SystemExit("the random-entry test stopped: %s" % e)

    def progress(day, n):
        if not a.quiet:
            print("%s  V0 trades %d" % (day, n))

    seed_log = os.path.join(a.out, SEED_LOG_FILE)
    doc = run(days, _store_loader(store, days, meta, splits, session_ends), runs=a.runs,
              holdout_start=boundary, seed_log=seed_log, progress=progress)
    doc["synthetic"] = bool(a.synthetic)
    doc["latency_s"], doc["latency_source"] = latency_s, latency_source
    doc["arrival_s"] = meta["arrival_s"]
    doc["seed_log"] = SEED_LOG_FILE
    if not boundary:
        doc["holdout_unbounded"] = True
    with open(os.path.join(a.out, REPORT_FILE), "w") as f:
        json.dump(doc, f, indent=1, default=str)
    d = doc["decision"]
    print("V0 mean R %s; R-time p95 %s, R-name p95 %s -> %s"
          % (doc["v0"]["mean_r"], doc["variants"].get("R-time", {}).get("mean_r", {}).get("p95"),
             doc["variants"].get("R-name", {}).get("mean_r", {}).get("p95"), d["reading"]))
    print("wrote %s" % os.path.join(a.out, REPORT_FILE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
