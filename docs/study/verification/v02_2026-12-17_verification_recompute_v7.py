"""Independent recompute of V7, the retest-entry shadow of V4 (SPEC v16 §8.8, §11.15).

Usage: python3 -I v02_2026-12-17_verification_recompute_v7.py <shard-dir> <n-shards> <holdout-start> <out.json>

Reads <shard-dir>/shard-0..n-1.json (the official stop-first results only, not "bound") and, when it
is there, <shard-dir>/v7-report.json, the run's own report, to compare with. Uses none of the
repository's code. For every V7 row it checks again, from the row alone:
  - the touch rule on the stored candles: the retest candle's low at least $0.01 under the level and
    its close above it, and no earlier candle of the five meeting both;
  - the P&L: (exit - fill) x shares - 2 x $0.005 x shares - 0.02% of each side's notional;
  - V4's P&L on the same signal: the sum of the V4 trades with that entry id, 0 when V4 did not fill.
Then it rebuilds the per-window figures: totals, years, drawdown on $100,000, the paired mean and t.
"""
import json
import math
import os
import sys
from collections import defaultdict

START = 100000.0
COMMISSION = 0.005
SLIP = 0.0002
TOUCH = 0.01
EPS = 1e-9


def touched(c, level):
    if c is None or c.get("missing") or c.get("halted") or level is None:
        return False
    return float(c["l"]) <= float(level) - TOUCH + EPS and float(c["c"]) > float(level) + EPS


def load(d, n):
    rows, v4_by_id, v4_daily, days, metas = [], defaultdict(float), defaultdict(float), set(), []
    for i in range(n):
        with open(os.path.join(d, "shard-%d.json" % i)) as f:
            doc = json.load(f)
        metas.append(doc.get("meta") or {})
        for r in doc["results"]:
            day = str(r["day"])
            days.add(day)
            rows.extend(r.get("retest_rows") or [])
            for t in r.get("trades") or []:
                if t.get("book") == "V4":
                    v4_by_id[t.get("entry_id")] += float(t["pnl"])
                    v4_daily[day] += float(t["pnl"])
        del doc
    return rows, v4_by_id, v4_daily, sorted(days), metas


def check_row(w, v4_by_id):
    bad = []
    cands = w.get("candles") or []
    hits = [c for c in cands if touched(c, w.get("level"))]
    if w["outcome"] == "no_retest":
        if hits:
            bad.append("no_retest but candle %s meets the touch rule" % hits[0]["i"])
    elif w["outcome"] not in ("no_level",):
        if not hits or hits[0]["i"] != w.get("touch_i"):
            bad.append("touch minute %s is not the first candle meeting the rule" % w.get("touch_i"))
        if len(cands) > 5 or (cands and cands[-1]["i"] > int(w["signal_i"]) + 5):
            bad.append("more than five candles read")
    if w["outcome"] == "filled" and w.get("exit") is not None:
        n, e, x = float(w["shares"]), float(w["fill_price"]), float(w["exit"])
        pnl = (x - e) * n - 2 * COMMISSION * n - SLIP * e * n - SLIP * x * n
        if abs(pnl - float(w["pnl"])) > 0.01:
            bad.append("pnl %.4f, recomputed %.4f" % (float(w["pnl"]), pnl))
        if float(w["fill_price"]) > float(w["limit"]) + EPS:
            bad.append("filled above the limit")
        if float(w["fill_price"]) <= float(w["stop"]) + EPS:
            bad.append("filled at or under the stop")
    elif abs(float(w.get("pnl") or 0.0)) > 1e-9:
        bad.append("skipped signal with a P&L")
    v4 = v4_by_id.get(w.get("v4_entry_id"), 0.0) if w.get("v4_entry_id") else 0.0
    if abs(v4 - float(w.get("v4_pnl") or 0.0)) > 0.01:
        bad.append("V4 pnl %.4f, trades say %.4f" % (float(w.get("v4_pnl") or 0.0), v4))
    return bad


def curve(day_list, daily):
    eq = peak = START
    mdd = mdd_pct = 0.0
    years = defaultdict(float)
    for d in day_list:
        x = daily.get(d, 0.0)
        years[d[:4]] += x
        eq += x
        peak = max(peak, eq)
        if peak - eq > mdd:
            mdd, mdd_pct = peak - eq, (peak - eq) / peak * 100.0
    return {"total_usd": round(sum(daily.get(d, 0.0) for d in day_list), 2),
            "by_year_usd": {y: round(v, 2) for y, v in sorted(years.items())},
            "max_drawdown_usd": round(mdd, 2), "max_drawdown_pct": round(mdd_pct, 3)}


def window(rows, v4_daily_trades, day_list):
    s = set(day_list)
    rows = [w for w in rows if w["day"] in s]
    v7d, v4d = defaultdict(float), defaultdict(float)
    for w in rows:
        v7d[w["day"]] += float(w["pnl"])
        v4d[w["day"]] += float(w.get("v4_pnl") or 0.0)
    diff = [float(w["pnl"]) - float(w.get("v4_pnl") or 0.0) for w in rows]
    n = len(diff)
    mean = sum(diff) / n if n else None
    sd = math.sqrt(sum((x - mean) ** 2 for x in diff) / (n - 1)) if n > 1 else None
    t = mean / (sd / math.sqrt(n)) if sd else None
    out = defaultdict(int)
    for w in rows:
        out[w["outcome"]] += 1
    gaps = sum(1 for w in rows if int(w.get("missing_candles") or 0) > 0
               or w["outcome"] == "no_decision_quote"
               or w.get("priced_without_quote") or w.get("quote_defect"))
    return {"signals": n, "outcomes": dict(sorted(out.items())),
            "v7": curve(day_list, v7d), "v4": curve(day_list, v4d),
            "v4_from_trades_usd": round(sum(v4_daily_trades.get(d, 0.0) for d in day_list), 2),
            "paired": {"mean_diff_usd": round(mean, 4) if mean is not None else None,
                       "sd_usd": round(sd, 4) if sd else None, "t": round(t, 3) if t else None},
            "data_gaps_any": {"count": gaps, "pct": round(gaps / n * 100.0, 2) if n else None}}


def main(d, n, hold, outp):
    rows, v4_by_id, v4_daily, days, metas = load(d, int(n))
    problems = []
    for w in rows:
        for b in check_row(w, v4_by_id):
            problems.append({"day": w["day"], "symbol": w["symbol"], "signal_i": w["signal_i"],
                             "problem": b})
    dev = [x for x in days if x < hold]
    hol = [x for x in days if x >= hold]
    res = {"shards": int(n), "sessions": len(days), "rows": len(rows),
           "retest_meta": sorted({str(m.get("retest")) for m in metas}),
           "row_problems": len(problems), "first_problems": problems[:20],
           "development": window(rows, v4_daily, dev), "holdout": window(rows, v4_daily, hol),
           "five_years": window(rows, v4_daily, days)}
    rp = os.path.join(d, "v7-report.json")
    if os.path.exists(rp):
        with open(rp) as f:
            theirs = json.load(f)
        cmp_ = {}
        for k in ("development", "holdout", "five_years"):
            a, b = res[k], theirs.get(k) or {}
            cmp_[k] = {
                "v7_total": [a["v7"]["total_usd"], (b.get("v7") or {}).get("total_usd")],
                "v4_total": [a["v4"]["total_usd"], (b.get("v4") or {}).get("total_usd")],
                "v7_max_dd": [a["v7"]["max_drawdown_usd"], (b.get("v7") or {}).get("max_drawdown_usd")],
                "paired_mean": [a["paired"]["mean_diff_usd"], (b.get("paired") or {}).get("mean_diff_usd")],
                "paired_t": [a["paired"]["t"], (b.get("paired") or {}).get("t")],
                "signals": [a["signals"], b.get("signals")]}
        res["against_run_report"] = cmp_
    with open(outp, "w") as f:
        json.dump(res, f, indent=1, sort_keys=True)
    print(json.dumps({k: res[k] for k in ("rows", "row_problems")}))
    for k in ("development", "holdout", "five_years"):
        w = res[k]
        print(k, "V7", w["v7"]["total_usd"], "V4", w["v4"]["total_usd"], "paired",
              w["paired"]["mean_diff_usd"], "t", w["paired"]["t"])


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
