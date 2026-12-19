"""Re-derive exits for a random sample of trades from the dumped one-minute bars.

python3 -I exit_sample.py <extracted-root> <out.json> [per_cell]
Independent of the repo's code: the rules below are written from the frozen-rule descriptions
(stop 0.65%, target 1.30% needing a print 1c through, stop-first on a two-sided bar unless the
open settles it, target unavailable on the fill bar, V6 floors, flatten at the session's flat_i).
"""
import gzip
import json
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

HS = "2025-12-12"
TICK = 0.01
EPS = 1e-9


def cent(x):
    return math.floor(x * 100.0 + 0.5 + 1e-9) / 100.0


def load_results(root):
    out = []
    for k in range(4):
        doc = json.load(open(os.path.join(root, "run", "shard-%d.json" % k)))
        for r in doc["results"]:
            out.append((k, r))
    return out


def pick(results, per_cell, seed=20261217):
    rnd = random.Random(seed)
    cells = defaultdict(list)
    for k, r in results:
        w = "holdout" if r["day"] >= HS else "dev"
        for t in r["trades"]:
            cells[(t["book"], w)].append((k, r["day"], r.get("flat_i"), t))
    chosen = []
    for key in sorted(cells):
        pool = cells[key]
        chosen += rnd.sample(pool, min(per_cell, len(pool)))
    return chosen


DAY_RE = re.compile(rb'"day": "(\d{4}-\d{2}-\d{2})"')


def read_bars(args):
    path, wanted = args           # wanted: {day: set(symbols)}
    got = {}
    with gzip.open(path, "rb") as f:
        for line in f:
            m = DAY_RE.findall(line[-200:]) or DAY_RE.findall(line)
            if not m or m[-1].decode() not in wanted:
                continue
            d = json.loads(line)
            day = d["day"]
            for s in wanted[day]:
                got[(day, s)] = d["bars"].get(s)
    return got


def by_index(bars):
    m = {}
    for b in bars or []:
        if b is not None:
            m[int(b["i"])] = b
    return m


def simulate(t, bars, flat_i):
    """Return (kind, minute, price_rule, price, ambiguous) predicted from bars, or None."""
    entry, stop, target = float(t["entry"]), float(t["stop"]), t.get("target")
    target = float(target) if target is not None else None
    book = t["book"]
    trail = "V6a" if book == "V6a" else ("V6b" if book == "V6b" else None)
    em = int(t["entry_minute"])
    hwm, floor = entry, None
    for i in range(em, int(flat_i) + 1):
        bar = bars.get(i)
        if bar is None:
            continue
        tg = None if i == em else target
        s_hit = bar["l"] <= stop + EPS
        t_hit = tg is not None and bar["h"] >= tg + TICK - EPS
        f_hit = floor is not None and bar["l"] <= floor + EPS
        amb = (s_hit or f_hit) and t_hit
        if amb:
            down = max(stop, floor) if (s_hit and f_hit) else (stop if s_hit else floor)
            if bar["o"] >= tg + TICK - EPS:
                s_hit = f_hit = False
                amb = False
            elif bar["o"] <= down + EPS:
                t_hit = False
                amb = False
        if t_hit and not (s_hit or f_hit):
            return ("target", i, "target", tg, amb or i == em)
        if s_hit or f_hit:
            if s_hit and f_hit:
                lvl = max(stop, floor)
                kind = "stop" if lvl == stop else "floor"
            elif s_hit:
                lvl, kind = stop, "stop"
            else:
                lvl, kind = floor, "floor"
            if bar["o"] <= lvl + EPS:
                return (kind, i, "open", bar["o"], amb or i == em)
            return (kind, i, "bid_or_level", lvl, amb or i == em)
        if i == int(flat_i):
            return ("time", i, "bid_or_close", bar["c"], False)
        if trail:
            trig = cent(entry * (1.0130 if trail == "V6a" else 1.0065))
            hwm = max(hwm, bar["h"])
            if hwm >= trig - EPS:
                fl = cent(max(trig, entry + 0.60 * (hwm - entry)))
                floor = max(floor or 0.0, fl)
    # no bar at flat_i: flatten priced at the last close before it
    last = max((i for i in bars if i <= int(flat_i)), default=None)
    return ("time", int(flat_i), "bid_or_close", bars[last]["c"] if last is not None else None, False)


def check(sample_row, bars_map):
    k, day, flat_i, t = sample_row
    bars = by_index(bars_map.get((day, t["symbol"])))
    rec = {"day": day, "book": t["book"], "symbol": t["symbol"], "entry_id": t.get("entry_id"),
           "kind": t["kind"], "exit_minute": t["exit_minute"], "exit": t["exit"],
           "fill_source": t.get("fill_source"), "ambiguous": t.get("ambiguous"),
           "window": "holdout" if day >= HS else "dev"}
    if not bars:
        rec["result"] = "no bars in dump"
        return rec
    issues = []
    entry = float(t["entry"])
    # level checks for the fixed-percent books
    if t["book"] in ("V0", "V1", "V3", "V5", "V6a", "V6b"):
        if abs(float(t["stop"]) - cent(entry * (1 - 0.0065))) > 0.0051:
            issues.append("stop level %.2f vs %.2f" % (t["stop"], cent(entry * (1 - 0.0065))))
    if t["book"] in ("V0", "V1", "V5", "V2"):
        if t.get("target") is None or abs(float(t["target"]) - cent(entry * 1.013)) > 0.0051:
            issues.append("target level %s vs %.2f" % (t.get("target"), cent(entry * 1.013)))
    if t["book"] in ("V3", "V4", "V6a", "V6b") and t.get("target") is not None:
        issues.append("hold/trail book has a target")
    # the entry bar must exist and contain the fill price (for a limit fill)
    eb = bars.get(int(t["entry_minute"]))
    if eb is not None and not (eb["l"] - 0.011 <= entry <= eb["h"] + 0.011):
        rec["entry_outside_bar"] = True
    if t["book"] == "B":
        # B's halves and runner exits depend on EMA9/VWAP and the other half; check the record's
        # price sits on its own bar and its exit minute exists
        xb = bars.get(int(t["exit_minute"]))
        rec["result"] = "range-only"
        if t["kind"] == "target" and abs(float(t["exit"]) - float(t["target"] or 0)) > 0.0051:
            issues.append("B target priced off level")
        if xb is None and t["kind"] not in ("time", "quote-defect", "daily-stop"):
            issues.append("no bar at the exit minute")
        rec["issues"] = issues
        return rec
    if t["kind"] == "daily-stop" or (t["kind"] == "quote-defect" and t.get("defect_of") == "daily-stop"):
        rec["result"] = "account-level exit (daily stop), not re-derivable per trade"
        rec["issues"] = issues
        return rec
    pred = simulate(t, bars, flat_i)
    kind, minute, rule, lvl, amb = pred
    actual_kind = t["kind"] if t["kind"] != "quote-defect" else t.get("defect_of")
    if actual_kind != kind:
        issues.append("kind %s vs predicted %s" % (actual_kind, kind))
    if int(t["exit_minute"]) != minute:
        issues.append("exit minute %s vs predicted %s" % (t["exit_minute"], minute))
    px = float(t["exit"])
    if not issues:
        if rule == "target" and abs(px - lvl) > 0.0051:
            issues.append("target price %.4f vs %.2f" % (px, lvl))
        elif rule == "open" and abs(px - lvl) > 0.0051:
            issues.append("gap price %.4f vs open %.4f" % (px, lvl))
        elif rule == "bid_or_level":
            if px > lvl + 0.0051:
                issues.append("stop filled above its level %.4f > %.2f" % (px, lvl))
            src = t.get("fill_source")
            if src == "level" and abs(px - lvl) > 0.0051:
                issues.append("level-priced stop off its level")
            if src == "open":
                issues.append("recorded as gap but bar open %.4f above level" % bars[minute]["o"])
        elif rule == "bid_or_close":
            if t["kind"] == "quote-defect":
                last = max(i for i in bars if i <= minute)
                if abs(px - bars[last]["c"]) > 0.0051:
                    issues.append("no-quote flatten %.4f vs close %.4f" % (px, bars[last]["c"]))
            elif lvl and abs(px / lvl - 1) > 0.01:
                issues.append("flatten bid %.4f more than 1%% from close %.4f" % (px, lvl))
        if bool(t.get("ambiguous")) != bool(amb):
            issues.append("ambiguous flag %s vs predicted %s" % (t.get("ambiguous"), amb))
        rec["stop_minus_fill"] = (lvl - px) if rule == "bid_or_level" else None
    rec["predicted"] = {"kind": kind, "minute": minute, "rule": rule, "level": lvl, "ambiguous": amb}
    rec["issues"] = issues
    rec["result"] = "match" if not issues else "mismatch"
    return rec


def main(root, out, per_cell=25):
    results = load_results(root)
    sample = pick(results, per_cell)
    wanted = defaultdict(lambda: defaultdict(set))    # path -> day -> syms
    for k, day, _f, t in sample:
        p = os.path.join(root, "run", "candidates", "shard-%d" % k, "bars-%s.jsonl.gz" % day[:4])
        wanted[p][day].add(t["symbol"])
    bars_map = {}
    jobs = [(p, {d: s for d, s in dd.items()}) for p, dd in wanted.items()]
    with ProcessPoolExecutor(4) as ex:
        for got in ex.map(read_bars, jobs):
            bars_map.update(got)
    rows = [check(s, bars_map) for s in sample]
    tally = Counter((r["book"], r["window"], r["result"]) for r in rows)
    summ = Counter(r["result"] for r in rows)
    json.dump({"per_cell": per_cell, "sampled": len(rows), "summary": dict(summ),
               "by_cell": {"%s|%s|%s" % k: v for k, v in sorted(tally.items())},
               "rows": rows}, open(out, "w"), indent=1, default=str)
    print(len(rows), dict(summ))
    for r in rows:
        if r["result"] == "mismatch" or (r.get("issues") and r["result"] != "match"):
            print(r["book"], r["window"], r["day"], r["symbol"], r["kind"], r["exit_minute"], r["exit"],
                  r.get("fill_source"), r.get("predicted"), r["issues"])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 25)
