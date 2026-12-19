"""Independent recompute of the 5-year replay figures from raw shard trades and compound.json.

Usage: python3 -I recompute.py <extracted-root> <out.json>
Reads run/shard-0..3.json (official stop-first results only, not "bound"), run/compound.json.
Uses none of the repo's report/merge/compound code.
"""
import json
import math
import os
import sys
from collections import defaultdict

BOOKS = ["V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b", "B"]
START = 100000.0


def load_shards(root):
    results, metas = [], []
    for i in range(4):
        p = os.path.join(root, "run", "shard-%d.json" % i)
        with open(p) as f:
            doc = json.load(f)
        metas.append(doc.get("meta") or {})
        for r in doc["results"]:
            results.append(r)
    return results, metas


def stats(day_list, daily, trades):
    """daily: {day: pnl}; trades: list of trade dicts for one book in this window."""
    pnl = [daily.get(d, 0.0) for d in day_list]
    total = sum(pnl)
    n = len(pnl)
    mean = total / n if n else 0.0
    var = sum((x - mean) ** 2 for x in pnl) / (n - 1) if n > 1 else 0.0
    sd = math.sqrt(var)
    sharpe = (mean / sd) * math.sqrt(252) if sd > 0 else None
    # max drawdown on the independent cumulative curve, from the 100k level
    eq, peak, mdd, mdd_pct = START, START, 0.0, 0.0
    for x in pnl:
        eq += x
        peak = max(peak, eq)
        dd = peak - eq
        if dd > mdd:
            mdd, mdd_pct = dd, dd / peak * 100.0
    months, years = defaultdict(float), defaultdict(float)
    for d, x in zip(day_list, pnl):
        months[d[:7]] += x
        years[d[:4]] += x
    worst_day = min(zip(pnl, day_list)) if pnl else (None, None)
    worst_month = min((v, k) for k, v in months.items()) if months else (None, None)
    # entries: B's halves share an entry_id, so per-entry results group by it
    by_entry = defaultdict(float)
    for t in trades:
        by_entry[t.get("entry_id") or id(t)] += float(t.get("pnl") or 0.0)
    ent = list(by_entry.values())
    wins = sum(1 for x in ent if x > 0)
    gp = sum(x for x in ent if x > 0)
    gl = -sum(x for x in ent if x < 0)
    rec_wins = sum(1 for t in trades if float(t.get("pnl") or 0) > 0)
    gross = sum(float(t.get("gross") or 0.0) for t in trades)
    comm = sum(float((t.get("costs") or {}).get("commission") or 0.0) for t in trades)
    slip = sum(float((t.get("costs") or {}).get("slippage") or 0.0) for t in trades)
    # check pnl = gross - commission - slippage per record
    worst_identity = max((abs(float(t.get("pnl") or 0) - (float(t.get("gross") or 0)
                          - float((t.get("costs") or {}).get("commission") or 0)
                          - float((t.get("costs") or {}).get("slippage") or 0)))
                          for t in trades), default=0.0)
    be = (gross - comm) / slip if slip else None
    total_2x = gross - comm - 2 * slip
    amb = sum(1 for t in trades if t.get("ambiguous"))
    noq = sum(1 for t in trades if t.get("priced_without_quote"))
    src = defaultdict(int)
    for t in trades:
        src[str(t.get("fill_source"))] += 1
    kinds = defaultdict(int)
    for t in trades:
        kinds[str(t.get("kind"))] += 1
    return {
        "sessions": n, "total_pnl": total, "total_pnl_2x_slippage": total_2x,
        "trade_records": len(trades), "entries": len(ent),
        "win_rate_entries_pct": (wins / len(ent) * 100.0) if ent else None,
        "win_rate_records_pct": (rec_wins / len(trades) * 100.0) if trades else None,
        "profit_factor_entries": (gp / gl) if gl else None,
        "max_drawdown_usd": mdd, "max_drawdown_pct_of_peak": mdd_pct,
        "sharpe": sharpe, "daily_mean": mean, "daily_sd": sd,
        "worst_day": {"day": worst_day[1], "pnl": worst_day[0]},
        "worst_month": {"month": worst_month[1], "pnl": worst_month[0]},
        "by_year": dict(sorted(years.items())),
        "gross": gross, "commission": comm, "slippage": slip,
        "breakeven_slippage_multiple": be,
        "pnl_identity_max_abs_err": worst_identity,
        "ambiguous_records": amb, "no_quote_records": noq,
        "fill_sources": dict(src), "exit_kinds": dict(kinds),
        "profitable": total > 0,
    }


def main(root, out):
    results, metas = load_shards(root)
    hs = {m.get("holdout_start") for m in metas if m.get("holdout_start")}
    boundary = sorted(hs)[0] if hs else None
    days = sorted({str(r["day"]) for r in results})
    dup = len(results) - len(days)
    windows = {"dev": [d for d in days if boundary is None or d < boundary],
               "holdout": [d for d in days if boundary is not None and d >= boundary]}
    trades_by = defaultdict(list)       # (book, day) -> trades
    day_flags = {}
    for r in results:
        day_flags[str(r["day"])] = {k: r.get(k) for k in ("ambiguous", "no_quote_exits",
                                                         "no_bid_exits", "quote_defect_exits")}
        for t in r.get("trades") or []:
            trades_by[(t["book"], str(r["day"]))].append(t)
    books_seen = sorted({b for b, _ in trades_by})
    out_doc = {"holdout_start": boundary, "sessions_total": len(days), "duplicate_sessions": dup,
               "books_seen": books_seen, "windows": {}}
    for w, dl in windows.items():
        wd = {"sessions": len(dl), "first": dl[0] if dl else None, "last": dl[-1] if dl else None,
              "day_level_counts": {k: sum(int(day_flags[d].get(k) or 0) for d in dl)
                                   for k in ("ambiguous", "no_quote_exits", "no_bid_exits",
                                             "quote_defect_exits")},
              "books": {}}
        for b in books_seen:
            daily = {d: sum(float(t.get("pnl") or 0) for t in trades_by.get((b, d), [])) for d in dl}
            tr = [t for d in dl for t in trades_by.get((b, d), [])]
            wd["books"][b] = stats(dl, daily, tr)
        out_doc["windows"][w] = wd
    # compounded pass, read raw
    cp = os.path.join(root, "run", "compound.json")
    with open(cp) as f:
        comp = json.load(f)
    cdays = [str(d) for d in comp.get("days") or []]
    cres = {"sessions": len(cdays), "first": cdays[0] if cdays else None,
            "last": cdays[-1] if cdays else None, "books": {}}
    for b, row in (comp.get("books") or {}).items():
        eq = row.get("equity") or []
        pbd = row.get("pnl_by_day") or {}
        # rebuild the path from pnl_by_day ourselves and compare with the stored path
        e, rebuilt = float(eq[0]) if eq else START, []
        for d in cdays:
            e += float(pbd.get(d, 0.0))
            rebuilt.append(e)
        idx_h = next((i for i, d in enumerate(cdays) if boundary and d >= boundary), None)
        cres["books"][b] = {
            "start": eq[0] if eq else None, "end_stored": eq[-1] if eq else None,
            "end_rebuilt": rebuilt[-1] if rebuilt else None,
            "path_len": len(eq), "max_path_err": max((abs(a - b2) for a, b2 in zip(eq[1:], rebuilt)),
                                                     default=None),
            "equity_at_holdout_start": (eq[idx_h] if idx_h is not None else None),
            "dev_return_pct": ((eq[idx_h] / eq[0] - 1) * 100 if idx_h is not None else None),
            "holdout_return_pct": ((eq[-1] / eq[idx_h] - 1) * 100 if idx_h is not None else None),
            "min_equity": min(eq) if eq else None,
            "trades": row.get("trades"),
            "days_mismatch_vs_shards": len(set(cdays) ^ set(days)),
        }
    out_doc["compound"] = cres
    with open(out, "w") as f:
        json.dump(out_doc, f, indent=1, default=str)
    print("sessions", len(days), "dup", dup, "boundary", boundary,
          {w: len(v) for w, v in windows.items()})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
