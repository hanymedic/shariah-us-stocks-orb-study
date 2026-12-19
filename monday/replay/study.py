"""The five-year study report: one document over the merged run, for the owner and an outside reader.

It reads what the merged replay already wrote and computes nothing the replay did not measure:

    <out>/report.json, <out>/index.json                 the development window (four years)
    <out>/holdout/report.json, <out>/holdout/index.json the holdout year, reported apart (§11.5)
    <out>/compound.json                                 the compounded pass, every session in order
    <out>/random_entry.json                             the random-entry test, when it was run (§11.10)
    --bars-dump <dir> ...                               the shards' bars dumps, for the missing-minute
                                                        count; optional, and it says so when absent

and writes, into `<out>/study/` (or `--to`):

    study.md     the report, Markdown, charts as SVG files beside it
    study.html   the same report in one file, charts inline, for reading and printing
    study.json   every figure the report prints, with the sha256 of each input file
    charts/*.svg

The verdict is written from the holdout first and the development window second, by rules fixed in
this file (RULES below) and printed in the report, so a reader can check every sentence against a
number. Every time is US market time (America/New_York). The development window and the holdout are
never pooled into one statistic; the five-year curves draw them end to end with the boundary marked.

    python3 -m monday.replay.study --out /var/lib/paper-trading/replay \\
        [--bars-dump <out>/candidates/shard-0 ...] [--store <store>] [--jobs 3]
"""
import argparse
import glob
import gzip
import hashlib
import html
import json
import math
import os
import sys
from datetime import date, datetime, timezone

START = 100000.0
TRADING_DAYS_PER_YEAR = 252
PAIRED_T = 1.96          # the replay's own threshold (SPEC §11.9, decision 34)
LIVE_T = 1.96            # a book "supports live" when its holdout mean day is above zero at this t
SESSION_END_I = 389      # the 15:59 bar; a 13:00 close is 209 (session-overrides.json)

BOOK_ORDER = ["V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b", "V7", "B"]

# what each book is, how it differs from V0, and why it was declared before the first session
BOOKS = {
    "V0": ("The approved rules exactly, with account A's exit",
           "The seven entry conditions, the limit entry at the decision ask plus 1 cent or 2 bps "
           "(capped at 3 bps), a stop 0.65% under the fill, a target 1.30% over it, 20% of equity a "
           "position, two positions at most, flat at 15:50.",
           "The strategy as approved. It is account A, and every other book is read against it."),
    "V1": ("V0 on stocks in play only",
           "V0, but only the 20 names with the highest relative volume at 09:35 (the first five "
           "minutes' volume over the mean of the same window in the 14 prior sessions).",
           "Opening-range breakouts are said to work best on names with unusual early volume; V1 "
           "tests whether narrowing the list to them improves the result."),
    "V2": ("V0 with a volatility-sized stop",
           "V0 with the stop at k times the completed five-minute ATR(14) instead of 0.65%; k is set "
           "each morning so the median stop across the hundred is 0.65%. Target and size as V0.",
           "A fixed 0.65% stop is tight on a volatile name and loose on a quiet one; V2 tests a "
           "stop scaled to each name's own movement at the same average width."),
    "V3": ("V0 with no target",
           "V0's entries and stop, no target: a trade is held to the stop or the 15:50 flatten.",
           "Tests whether the 1.30% target cuts winners short."),
    "V4": ("All changes together",
           "V1's list, V2's stop and V3's exit in one book.",
           "Tests whether the three changes add up when combined."),
    "V5": ("V0 at a wider entry offset",
           "V0 with the entry limit at 5 bps over the decision ask, capped at 6 bps.",
           "Measures what a missed entry costs: a wider limit fills more often and pays more for "
           "each fill (the missed book of §9)."),
    "V6a": ("No target, a trailing floor from +1.30%",
            "No target. Once a trade prints at or above entry x 1.013 a floor is set at the larger "
            "of entry x 1.013 and entry + 60% of the gain from entry to the high; it only rises. "
            "Exit at the floor, the stop or the 15:50 flatten.",
            "Keeps the target's profit and lets the rest of a strong move run."),
    "V6b": ("The same trailing floor, armed at +0.65%",
            "V6a with the first floor at entry x 1.0065.",
            "Tests whether locking in a smaller gain earlier beats V6a."),
    "V7": ("V4, bought on the retest (SPEC v16 section 8.8)",
           "On each V4 signal, V7 waits up to five one-minute candles for the first candle whose low "
           "is at least $0.01 under the opening-range high and whose close is above it, then sends "
           "V4's limit at that candle's close plus the latency. V4's shares, V4's stop, V4's exits. A "
           "signal with no retest, or an order that does not fill, scores 0. V7 is a shadow measured "
           "signal by signal against V4: it has no slots, cash, cooldown or daily stop of its own.",
           "Added after the study, on the owner's question whether V4 pays too much at the breakout. "
           "It was chosen after the holdout had been seen, so its holdout is not a clean test; its "
           "success test was written down before its run."),
    "B": ("Account B: half at the target, half runs",
          "V0's entries split in two. The first half exits at the target; the second half's stop "
          "then moves to the fill, and it exits on that stop, a completed 1-minute candle closing "
          "below EMA9 or below VWAP, or the 15:50 flatten.",
          "The second paper account. Its only difference from A is the exit."),
}

RULES = [
    "A book supports going live only if its holdout mean day, on the $100,000-a-day basis, is above "
    "zero with t of at least %.2f, and its development mean day is above zero too." % LIVE_T,
    "Two results are told apart only by the paired test on their per-session difference: they are "
    "tied when |t| is under %.2f (the replay's own rule, SPEC section 11.9)." % PAIRED_T,
    "A or B: the account ahead in the holdout by the paired test. When they are tied there, the "
    "account ahead in both windows; when the windows disagree, A, because it is the simpler exit "
    "with fewer orders.",
    "Compounding is recommended only for a book that supports going live; for any other it only "
    "makes a loss or a non-result larger.",
    "Every book is also measured against QQQ held over the same sessions, and V0 against random "
    "entries with the same exits when that test was run (section 11.10).",
]


# ------------------------------------------------------------------------------------- loading
def _load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _sha256(path):
    if not path or not os.path.exists(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _sd(xs):
    if len(xs) < 2:
        return None
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _r(x, nd=2):
    return None if x is None else round(float(x), nd)


def daily_pnl(index, name):
    """[(day, pnl)] for every session of the index; a session the name sat out is a zero."""
    out = []
    for row in (index or {}).get("days") or []:
        b = (row.get("books") or {}).get(name)
        out.append((str(row["day"]), float(b["pnl"]) if b else 0.0))
    return out


def names_of(report):
    books = list((report or {}).get("books") or [])
    accounts = list((report or {}).get("accounts") or [])
    present = books + [a for a in accounts if a not in books]
    return [n for n in BOOK_ORDER if n in present] + [n for n in present if n not in BOOK_ORDER]


# ------------------------------------------------------------------------------------- figures
def paired(a, b, population=None):
    """The paired test of a minus b over `population` days; a and b are [(day, pnl)] on one day list."""
    bd = dict(b)
    pop = set(population) if population is not None else None
    xs = [p - bd.get(d, 0.0) for d, p in a if pop is None or d in pop]
    n, m, sd = len(xs), _mean(xs), _sd(xs)
    out = {"sessions": n, "mean_diff": _r(m, 2), "total_diff": _r(sum(p - bd.get(d, 0.0) for d, p in a), 2),
           "se": None, "t": None, "tied": True}
    if sd is None:
        return out
    se = sd / math.sqrt(n)
    out["se"] = _r(se, 2)
    if se == 0:
        out["tied"] = (m == 0)
        return out
    out["t"] = _r(m / se, 2)
    out["tied"] = abs(m / se) < PAIRED_T
    return out


def window_figures(report, index, name):
    """Every figure the report prints for one name in one window."""
    if not report or not index:
        return None
    curves = (report.get("curves") or {}).get(name) or {}
    totals = (report.get("books_totals") or {}).get(name) or {}
    series = daily_pnl(index, name)
    first = curves.get("first_tradable_day") or (report.get("meta") or {}).get("first_tradable_day")
    pop_days = [d for d, _ in series if not first or d >= str(first)]
    pop = set(pop_days)
    xs = [p for d, p in series if d in pop]
    n = len(xs)
    mean, sd = _mean(xs), _sd(xs)
    se = (sd / math.sqrt(n)) if sd is not None else None
    total = sum(p for _, p in series)
    months = {}
    for d, p in series:
        months[d[:7]] = months.get(d[:7], 0.0) + p
    wins, losses = totals.get("wins") or 0, totals.get("losses") or 0
    mw, ml = totals.get("mean_win_usd"), totals.get("mean_loss_usd")
    gross_win = wins * mw if (wins and mw is not None) else 0.0
    gross_loss = losses * abs(ml) if (losses and ml is not None) else 0.0
    slip = float(totals.get("cost_slippage") or 0.0)
    mean2 = (mean - slip / n) if (mean is not None and n) else None
    qqq = (report.get("qqq") or {})
    amb = ((report.get("ambiguous") or {}).get("by_book") or {}).get(name) or {}
    year_rows = {}
    for yr, row in (((report.get("years") or {}).get("by_book") or {}).get(name) or {}).items():
        year_rows[yr] = {"pnl": row.get("pnl"), "pct": row.get("pct"), "trades": row.get("trades"),
                         "sessions": row.get("sessions")}
    return {
        "sessions": len(series),
        "first_day": series[0][0] if series else None,
        "last_day": series[-1][0] if series else None,
        "statistics_sessions": n,
        "first_tradable_day": first,
        "trades": totals.get("trades"),
        "win_rate_pct": _r(totals.get("win_rate_all_pct", totals.get("win_rate_pct")), 1),
        "pnl": _r(total, 2),
        "report_pnl": totals.get("pnl"),
        "return_pct": _r(total / START * 100.0, 2),
        "annualised_return_pct": _r((total / START) / max(len(series), 1) * TRADING_DAYS_PER_YEAR * 100.0, 2),
        "mean_day": _r(mean, 2),
        "se_day": _r(se, 2),
        "t": _r(mean / se, 2) if (se and mean is not None) else None,
        "sharpe": _r(mean / sd * math.sqrt(TRADING_DAYS_PER_YEAR), 2) if (sd and mean is not None) else None,
        "max_dd_usd": curves.get("independent_max_drawdown_usd"),
        "max_dd_pct": curves.get("independent_max_drawdown_pct"),
        "dd_peak_day": curves.get("independent_dd_peak_day"),
        "dd_trough_day": curves.get("independent_dd_trough_day"),
        # WINALL: win rate and profit factor over every entry when the report carries them; an
        # older report only has them over the entries that are not quote-defect exits, and the
        # table then says so (the external check of 17 December, item 1)
        "profit_factor": (_r(totals["gross_win_all_usd"] / totals["gross_loss_all_usd"], 2)
                          if totals.get("gross_loss_all_usd") else None)
                         if "gross_win_all_usd" in totals else
                         (_r(gross_win / gross_loss, 2) if gross_loss else None),
        "rates_over": "all entries" if "win_rate_all_pct" in totals else "entries without a quote-defect exit",
        "quote_defect_trades": totals.get("quote_defect_excluded"),
        "mean_win_usd": mw, "mean_loss_usd": ml,
        "r_mean": totals.get("r_mean"),
        "worst_day": _r(min(xs), 2) if xs else None,
        "best_day": _r(max(xs), 2) if xs else None,
        "worst_month": (min(months.items(), key=lambda kv: kv[1]) if months else None),
        "best_month": (max(months.items(), key=lambda kv: kv[1]) if months else None),
        "days_stopped": curves.get("days_stopped"),
        "cost_commission": totals.get("cost_commission"),
        "cost_slippage": totals.get("cost_slippage"),
        "pnl_2x_slippage": _r(total - slip, 2),
        "return_2x_slippage_pct": _r((total - slip) / START * 100.0, 2),
        "mean_day_2x_slippage": _r(mean2, 2),
        "t_2x_slippage": _r(mean2 / se, 2) if (se and mean2 is not None) else None,
        "ambiguous_trades": totals.get("ambiguous"),
        "ambiguous_gap_usd": amb.get("gap_pnl"),
        "no_quote_exits": totals.get("no_quote_priced"),
        "no_quote_exits_pnl": totals.get("no_quote_priced_pnl"),
        "qqq_full_return_pct": qqq.get("full_return_pct"),
        "qqq_deployed_return_pct": ((qqq.get("per_book") or {}).get(name) or {}).get("deployed_return_pct"),
        "mean_deployment_pct": ((qqq.get("per_book") or {}).get(name) or {}).get("mean_deployment_pct"),
        "compounded_start": curves.get("compounded_start"),
        "compounded_final": curves.get("compounded_final"),
        "compounded_return_pct": curves.get("compounded_return_pct"),
        "compounded_max_dd_pct": curves.get("compounded_max_drawdown_pct"),
        "compounded_status": curves.get("compounded_status"),
        "years": year_rows,
        "_series": series,
        "_population": pop_days,
    }


def compound_fill(comp, dev, hold):
    """Where a window's report carries no compounded figures, read them from compound.json's paths:
    the window's return is its last session's equity over the equity it started with (the holdout
    starts from what the development window ended with), its drawdown the deepest fall from a peak."""
    if not comp:
        return
    cdays = [str(d) for d in comp.get("days") or []]
    for fig in (dev, hold):
        for n, f in (fig or {}).items():
            if not f or f.get("compounded_return_pct") is not None:
                continue
            path = ((comp.get("books") or {}).get(n) or {}).get("equity") or []
            if len(path) != len(cdays) + 1:
                continue
            at = {d: k + 1 for k, d in enumerate(cdays)}
            ks = [at[d] for d, _ in f["_series"] if d in at]
            if not ks:
                continue
            start, seg = path[ks[0] - 1], [path[ks[0] - 1]] + [path[k] for k in ks]
            peak, worst = seg[0], 0.0
            for v in seg:
                peak = max(peak, v)
                if peak:
                    worst = min(worst, v / peak - 1.0)
            f["compounded_start"] = _r(start, 2)
            f["compounded_final"] = _r(seg[-1], 2)
            f["compounded_return_pct"] = _r((seg[-1] / start - 1.0) * 100.0, 3) if start else None
            f["compounded_max_dd_pct"] = _r(worst * 100.0, 3)
            f["compounded_status"] = "from compound.json"


# ------------------------------------------------------------------------------------------ V7
COMMISSION = 0.005          # a share, each side (SPEC section 2.7); V7's rows carry the total cost


def load_v7(v7_dir):
    """V7's rows and its own report from a --retest-v7 run's folder (SPEC v16 section 11.15).

    v7-rows.json holds every V4 signal V7 watched, the skipped ones included; v7-report.json is
    `monday.replay.retest`'s report on the same rows, whose window totals the study's V7 grid must
    equal."""
    if not v7_dir:
        return None
    rows = _load(os.path.join(v7_dir, "v7-rows.json"))
    rep = _load(os.path.join(v7_dir, "v7-report.json"))
    if rows is None or rep is None:
        raise SystemExit("no v7-rows.json and v7-report.json in %s: run monday.replay.retest first" % v7_dir)
    return {"rows": rows, "report": rep,
            "inputs": {"V7 rows": os.path.join(v7_dir, "v7-rows.json"),
                       "V7 report": os.path.join(v7_dir, "v7-report.json")}}


def v7_figures(rows, report, base):
    """V7's figures for one window, keyed as window_figures keys them, from its rows.

    `base` is V4's figures in the same window: V7 is scored on V4's session list and V4's statistics
    population (the first tradable day), because it is measured signal by signal against V4. What V7
    does not have is n/a with the reason: no account of its own, so no compounded pass, no QQQ
    deployment and no daily stop; no ambiguous bound, because its exits read V4's stop first."""
    if not base:
        return None
    series_days = [d for d, _ in base["_series"]]
    days = set(series_days)
    rows = [r for r in rows if str(r.get("day")) in days]
    by_day = {}
    for r in rows:
        by_day[str(r["day"])] = by_day.get(str(r["day"]), 0.0) + float(r.get("pnl") or 0.0)
    series = [(d, by_day.get(d, 0.0)) for d in series_days]
    pop = set(base["_population"])
    xs = [p for d, p in series if d in pop]
    n = len(xs)
    mean, sd = _mean(xs), _sd(xs)
    se = (sd / math.sqrt(n)) if sd is not None else None
    total = sum(p for _, p in series)
    filled = [r for r in rows if r.get("outcome") == "filled"]
    wins = [float(r["pnl"]) for r in filled if float(r["pnl"]) > 0]
    losses = [float(r["pnl"]) for r in filled if float(r["pnl"]) < 0]
    comm = sum(2 * COMMISSION * float(r.get("shares") or 0) for r in filled)
    costs = sum(float(r.get("costs") or 0.0) for r in filled)
    slip = costs - comm
    mean2 = (mean - slip / n) if (mean is not None and n) else None
    rs = []
    for r in filled:
        risk = float(r.get("shares") or 0) * (float(r["fill_price"]) - float(r["stop"])) \
            if r.get("stop") is not None else 0.0
        if risk > 0:
            rs.append(float(r["pnl"]) / risk)
    eq, peak, dd, peak_day, trough_day, run_peak_day = 0.0, 0.0, 0.0, None, None, series_days[0] if series_days else None
    for d, p in series:
        eq += p
        if eq > peak:
            peak, run_peak_day = eq, d
        if peak - eq > dd:
            dd, peak_day, trough_day = peak - eq, run_peak_day, d
    months, years = {}, {}
    for d, p in series:
        months[d[:7]] = months.get(d[:7], 0.0) + p
        y = years.setdefault(d[:4], {"pnl": 0.0, "trades": 0, "sessions": 0})
        y["pnl"] += p
        y["sessions"] += 1
    for r in filled:
        years[str(r["day"])[:4]]["trades"] += 1
    for y in years.values():
        y["pnl"] = _r(y["pnl"], 2)
        y["pct"] = _r(y["pnl"] / START * 100.0, 3)
    no_acct = "not replayed: V7 is a shadow of V4 with no account of its own"
    return {
        "sessions": len(series), "first_day": series_days[0] if series_days else None,
        "last_day": series_days[-1] if series_days else None, "statistics_sessions": n,
        "first_tradable_day": base["first_tradable_day"],
        "trades": len(filled),
        "win_rate_pct": _r(len(wins) / len(filled) * 100.0, 1) if filled else None,
        "pnl": _r(total, 2), "report_pnl": (report or {}).get("v7", {}).get("total_usd"),
        "return_pct": _r(total / START * 100.0, 2),
        "annualised_return_pct": _r((total / START) / max(len(series), 1) * TRADING_DAYS_PER_YEAR * 100.0, 2),
        "mean_day": _r(mean, 2), "se_day": _r(se, 2),
        "t": _r(mean / se, 2) if (se and mean is not None) else None,
        "sharpe": _r(mean / sd * math.sqrt(TRADING_DAYS_PER_YEAR), 2) if (sd and mean is not None) else None,
        # a fall, signed as one: the books' figure (report.py's MR12 drawdown) is negative, and V7's
        # printed as a gain was the v05 PDF's error 2 (18 Dec 2026)
        "max_dd_usd": _r(-dd, 2), "max_dd_pct": _r(-dd / START * 100.0, 3),
        "dd_peak_day": peak_day, "dd_trough_day": trough_day,
        "profit_factor": _r(sum(wins) / -sum(losses), 2) if losses else None,
        "rates_over": base["rates_over"],
        "quote_defect_trades": sum(1 for r in filled if r.get("quote_defect")),
        "mean_win_usd": _r(_mean(wins), 2) if wins else None,
        "mean_loss_usd": _r(_mean(losses), 2) if losses else None,
        "r_mean": _r(_mean(rs), 4) if rs else None,
        "worst_day": _r(min(xs), 2) if xs else None, "best_day": _r(max(xs), 2) if xs else None,
        "worst_month": (min(months.items(), key=lambda kv: kv[1]) if months else None),
        "best_month": (max(months.items(), key=lambda kv: kv[1]) if months else None),
        "days_stopped": None,
        "cost_commission": _r(comm, 2), "cost_slippage": _r(slip, 2),
        "pnl_2x_slippage": _r(total - slip, 2),
        "return_2x_slippage_pct": _r((total - slip) / START * 100.0, 2),
        "mean_day_2x_slippage": _r(mean2, 2),
        "t_2x_slippage": _r(mean2 / se, 2) if (se and mean2 is not None) else None,
        # V7's rows carry their own flag; "None" in the v05 PDF was a count never taken (error 3)
        "ambiguous_trades": sum(1 for r in filled if r.get("ambiguous")), "ambiguous_gap_usd": None,
        "no_quote_exits": sum(1 for r in filled if r.get("priced_without_quote")),
        "no_quote_exits_pnl": _r(sum(float(r["pnl"]) for r in filled if r.get("priced_without_quote")), 2),
        "qqq_full_return_pct": base["qqq_full_return_pct"],
        "qqq_deployed_return_pct": None, "mean_deployment_pct": None,
        "compounded_start": None, "compounded_final": None, "compounded_return_pct": None,
        "compounded_max_dd_pct": None, "compounded_status": no_acct,
        "years": years,
        "signals": len(rows),
        "outcomes": {k: sum(1 for r in rows if r.get("outcome") == k)
                     for k in sorted({str(r.get("outcome")) for r in rows})},
        "_series": series,
        "_population": list(base["_population"]),
    }


def v7_integrity(fig, v7_report):
    """V7's grid against retest's own report, window by window: two programs, one number."""
    out = {}
    for w, key in (("development", "development"), ("holdout", "holdout")):
        f = (fig.get(w) or {}).get("V7")
        rep = ((v7_report or {}).get(key) or {}).get("v7", {}).get("total_usd")
        if f is None:
            continue
        out[w] = {"name": "V7", "index_sum": f["pnl"], "report_total": rep,
                  "ok": rep is not None and abs(float(f["pnl"]) - float(rep)) < 1.0}
    return out


def published_check(out, published):
    """Every name's P&L per session in this run against the published run's index files.

    The study can be built from a later run of the same code on the same tape (the V7 run replays
    every book beside V7). Its books must equal the published run's to the cent, session by session;
    a session that differs is listed and the study says so."""
    if not published:
        return None
    res = {}
    for part in ("", "holdout"):
        mine = _load(os.path.join(out, part, "index.json"))
        theirs = _load(os.path.join(published, part, "index.json"))
        w = "holdout" if part else "development"
        if not mine or not theirs:
            res[w] = {"ok": False, "why": "an index.json is missing"}
            continue
        a = {str(r["day"]): r.get("books") or {} for r in mine.get("days") or []}
        b = {str(r["day"]): r.get("books") or {} for r in theirs.get("days") or []}
        names = sorted({n for v in list(a.values()) + list(b.values()) for n in v})
        diff = []
        for d in sorted(set(a) | set(b)):
            for n in names:
                x = float((a.get(d, {}).get(n) or {}).get("pnl") or 0.0)
                y = float((b.get(d, {}).get(n) or {}).get("pnl") or 0.0)
                if abs(x - y) > 0.011 or (d in a) != (d in b):
                    diff.append([d, n, _r(x, 2), _r(y, 2)])
        res[w] = {"sessions": len(set(a) | set(b)), "names": names, "differences": len(diff),
                  "first_differences": diff[:20], "ok": not diff}
    return res


def integrity(report, index, names):
    """The index's daily rows must sum to the report's totals: two files of one run, one number."""
    rows = []
    for n in names:
        s = sum(p for _, p in daily_pnl(index, n))
        rep = ((report.get("books_totals") or {}).get(n) or {}).get("pnl")
        rows.append({"name": n, "index_sum": round(s, 2), "report_total": rep,
                     "ok": rep is not None and abs(s - float(rep)) < 1.0})
    return rows


# ------------------------------------------------------------------------------- missing minutes
def _session_ends(store):
    if not store:
        return {}
    return _load(os.path.join(store, "session-overrides.json")) or {}


def _scan_file(args):
    path, ends = args
    out = {}
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            day = str(row.get("day"))
            allbars = row.get("bars") or {}
            if day in ends:
                end_i = int(ends[day])
            else:                           # a half day's minutes after 13:00 were blanked by the engine
                end_i = max([k for b in allbars.values() for k, x in enumerate(b or []) if x is not None]
                            or [SESSION_END_I])
                end_i = SESSION_END_I if end_i > 209 else 209
            end_i = min(end_i, SESSION_END_I)
            names = cells = missing = 0
            by_hour = [0] * 7
            cells_by_hour = [0] * 7
            whole = 0
            q_cells = q_missing = 0
            for _sym, bars in (row.get("bars") or {}).items():
                names += 1
                bars = bars or []
                if _sym == "QQQ":
                    q_cells += end_i + 1
                    q_missing += sum(1 for i in range(end_i + 1) if i >= len(bars) or bars[i] is None)
                if not any(b is not None for b in bars[:end_i + 1]):
                    whole += 1
                for i in range(end_i + 1):
                    h = min((30 + i) // 60, 6)          # 0 = 09:30-09:59, 6 = 15:00-15:59
                    cells += 1
                    cells_by_hour[h] += 1
                    if i >= len(bars) or bars[i] is None:
                        missing += 1
                        by_hour[h] += 1
            out[day] = {"names": names, "cells": cells, "missing": missing, "by_hour": by_hour,
                        "cells_by_hour": cells_by_hour, "names_without_bars": whole,
                        "qqq_cells": q_cells, "qqq_missing": q_missing}
    return out


def scan_bars(dirs, store=None, jobs=1):
    """Minutes with no bar, per session and per hour of the session, from the shards' bars dumps."""
    files = sorted(p for d in dirs for p in glob.glob(os.path.join(d, "bars-*.jsonl*")))
    if not files:
        return None
    ends = {str(k): v for k, v in _session_ends(store).items()}
    work = [(p, ends) for p in files]
    if jobs > 1:
        from multiprocessing import Pool
        with Pool(jobs) as pool:
            parts = pool.map(_scan_file, work)
    else:
        parts = [_scan_file(w) for w in work]
    days = {}
    for part in parts:
        for d, v in part.items():
            days[d] = v                    # a day appears in one shard; a repeat is the same day
    return {"files": [os.path.basename(p) for p in files], "days": days}


def missing_summary(scan, windows):
    """One overall share, the hours, the worst sessions, and each window's own share."""
    if not scan:
        return None
    days = scan["days"]
    cells = sum(v["cells"] for v in days.values())
    missing = sum(v["missing"] for v in days.values())
    hours = ["09:30-10:00", "10:00-11:00", "11:00-12:00", "12:00-13:00", "13:00-14:00",
             "14:00-15:00", "15:00-16:00"]
    by_hour = []
    for h in range(7):
        c = sum(v["cells_by_hour"][h] for v in days.values())
        m = sum(v["by_hour"][h] for v in days.values())
        by_hour.append({"hour": hours[h], "missing_pct": _r(m / c * 100.0, 3) if c else None})
    share = {d: (v["missing"] / v["cells"] * 100.0 if v["cells"] else 0.0) for d, v in days.items()}
    worst = sorted(share.items(), key=lambda kv: -kv[1])[:15]
    per_window = {}
    for w, wdays in windows.items():
        ws = [days[d] for d in wdays if d in days]
        c = sum(v["cells"] for v in ws)
        m = sum(v["missing"] for v in ws)
        per_window[w] = {"sessions": len(ws), "missing_pct": _r(m / c * 100.0, 3) if c else None}
    return {"sessions": len(days), "cells": cells, "missing": missing,
            "missing_pct": _r(missing / cells * 100.0, 3) if cells else None,
            "by_hour": by_hour,
            "worst_sessions": [{"day": d, "missing_pct": _r(p, 2),
                                "worst_hour": hours[max(range(7), key=lambda h: days[d]["by_hour"][h])]}
                               for d, p in worst],
            "sessions_over_1pct": sum(1 for p in share.values() if p > 1.0),
            "names_without_bars": sum(v["names_without_bars"] for v in days.values()),
            "names_per_session": (int(round(sum(v["names"] for v in days.values()) / len(days)))
                                  if days else None),
            "qqq_missing_pct": (_r(sum(v.get("qqq_missing", 0) for v in days.values())
                                   / sum(v.get("qqq_cells", 0) for v in days.values()) * 100.0, 3)
                                if sum(v.get("qqq_cells", 0) for v in days.values()) else None),
            "per_window": per_window}


# ------------------------------------------------------------------------------------- verdict
def verdict(dev, hold, names):
    """The recommendation, rule by rule. Each sentence carries the numbers it rests on."""
    out = {"rules": RULES}
    if not hold:
        out["live"] = {"supported": False, "books": [],
                       "why": "the holdout report is missing, so no book can be judged on it"}
        return out
    passing = []
    for n in names:
        h, d = hold.get(n), (dev or {}).get(n)
        if not h:
            continue
        ok = (h["mean_day"] is not None and h["mean_day"] > 0 and (h["t"] or 0) >= LIVE_T
              and d is not None and (d["mean_day"] or 0) > 0)
        if ok:
            passing.append(n)
    ranked = sorted([n for n in names if hold.get(n) and hold[n]["mean_day"] is not None],
                    key=lambda n: -hold[n]["mean_day"])
    out["holdout_order"] = ranked
    out["live"] = {"supported": bool(passing), "books": passing,
                   "why": ("%s meet the rule in the holdout and the development window"
                           % ", ".join(passing)) if passing else
                          ("no book has a holdout mean day above zero with t of at least %.2f and a "
                           "positive development mean day: the numbers do not support going live" % LIVE_T)}
    return out


def a_or_b(dev_series, hold_series):
    """A is V0. Holdout first, by the paired test; tied there, the account ahead in both windows."""
    res = {}
    for w, ser in (("holdout", hold_series), ("development", dev_series)):
        if ser and "V0" in ser and "B" in ser:
            pop = ser["_population"]
            res[w] = paired(ser["B"], ser["V0"], pop)
    h = res.get("holdout")
    d = res.get("development")
    if not h:
        pick, why = None, "the holdout has no A and B series, so there is no pick"
    elif not h["tied"]:
        pick = "B" if h["mean_diff"] > 0 else "A"
        why = ("in the holdout B minus A is %s a session (t %s), not a tie"
               % (_money(h["mean_diff"]), h["t"]))
    elif d and (h["mean_diff"] or 0) * (d["mean_diff"] or 0) > 0:
        pick = "B" if h["mean_diff"] > 0 else "A"
        why = ("tied in the holdout (t %s); %s is ahead in both windows" % (h["t"], pick))
    else:
        pick = "A"
        why = ("tied in the holdout (t %s) and the windows disagree, so A, the simpler exit"
               % (h["t"],))
    return {"tests": res, "pick": pick, "why": why}


def ladder(series, names, population):
    """Names by total, each against the one above it by the paired test."""
    rows = sorted([(n, sum(p for _, p in series[n])) for n in names if n in series], key=lambda x: -x[1])
    out = []
    for k, (n, tot) in enumerate(rows):
        row = {"name": n, "pnl": _r(tot, 2)}
        if k:
            row["vs_above"] = dict(paired(series[n], series[rows[k - 1][0]], population),
                                   above=rows[k - 1][0])
        out.append(row)
    return out


# --------------------------------------------------------------------------------------- charts
PALETTE = ["#1f4e79", "#c0504d", "#4f8f3a", "#8064a2", "#d98c1f", "#2a9d9b", "#6b6b6b", "#b5446e",
           "#3b6fb6"]


YEAR_LABEL_PX = 34


def year_ticks(days, X, right):
    """(year, x, labelled) for each year's first session. A year whose span on the axis is narrower
    than a label is ticked but not labelled, so the first partial year no longer prints over the next
    (the overlap on the eleven charts of the v05 PDF, 18 Dec 2026)."""
    firsts = []
    for i, d in enumerate(days):
        if not firsts or firsts[-1][0] != d[:4]:
            firsts.append((d[:4], X(i)))
    out = []
    for k, (year, x) in enumerate(firsts):
        nxt = firsts[k + 1][1] if k + 1 < len(firsts) else right
        out.append((year, x, (nxt - x) >= YEAR_LABEL_PX))
    return out


def svg_lines(title, days, series, boundary=None, ylabel="US dollars", width=860, height=300):
    """A line chart: one x step per session, year ticks, the holdout boundary as a dashed line."""
    pad_l, pad_r, pad_t, pad_b = 78, 150, 34, 34
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    vals = [v for _n, ys, _c in series for v in ys if v is not None]
    if not vals or len(days) < 2:
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="60"><text x="10" y="30" '
                'font-family="Helvetica,Arial" font-size="13">%s: no data</text></svg>'
                % (width, html.escape(title)))
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    span = hi - lo
    lo, hi = lo - span * 0.05, hi + span * 0.05

    def X(i):
        return pad_l + w * i / (len(days) - 1)

    def Y(v):
        return pad_t + h * (1 - (v - lo) / (hi - lo))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
             'font-family="Helvetica,Arial" font-size="11">' % (width, height, width, height),
             '<rect width="100%" height="100%" fill="#ffffff"/>',
             '<text x="%d" y="20" font-size="14" font-weight="bold" fill="#1a1a1a">%s</text>'
             % (pad_l, html.escape(title))]
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        y = Y(v)
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#e3e3e3"/>' % (pad_l, pad_l + w, y, y))
        parts.append('<text x="%d" y="%.1f" text-anchor="end" fill="#555">%s</text>'
                     % (pad_l - 6, y + 4, html.escape(_short_money(v))))
    for year, x, label in year_ticks(days, X, pad_l + w):
        parts.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#f0f0f0"/>' % (x, x, pad_t, pad_t + h))
        if label:
            parts.append('<text x="%.1f" y="%d" fill="#555">%s</text>' % (x + 2, pad_t + h + 16, year))
    if boundary and boundary in days:
        x = X(days.index(boundary))
        parts.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="#333" stroke-dasharray="5,4"/>'
                     % (x, x, pad_t, pad_t + h))
        parts.append('<text x="%.1f" y="%d" fill="#333">holdout</text>' % (x + 4, pad_t + 12))
    if lo < START < hi and ylabel == "US dollars":
        y = Y(START)
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#999" stroke-width="0.8"/>'
                     % (pad_l, pad_l + w, y, y))
    for k, (name, ys, color) in enumerate(series):
        pts = ["%.1f,%.1f" % (X(i), Y(v)) for i, v in enumerate(ys) if v is not None]
        if pts:
            parts.append('<polyline fill="none" stroke="%s" stroke-width="1.6" points="%s"/>'
                         % (color, " ".join(pts)))
        ly = pad_t + 14 + 16 * k
        parts.append('<line x1="%d" x2="%d" y1="%d" y2="%d" stroke="%s" stroke-width="3"/>'
                     % (pad_l + w + 12, pad_l + w + 30, ly - 4, ly - 4, color))
        parts.append('<text x="%d" y="%d" fill="#1a1a1a">%s</text>' % (pad_l + w + 34, ly, html.escape(name)))
    parts.append("</svg>")
    return "".join(parts)


def svg_bars(title, rows, width=860, height=300):
    """Holdout mean day per name with a 95% band (mean +- 1.96 SE)."""
    pad_l, pad_r, pad_t, pad_b = 78, 20, 34, 40
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    rows = [r for r in rows if r[1] is not None]
    if not rows:
        return svg_lines(title, [], [])
    vals = [r[1] - 1.96 * (r[2] or 0) for r in rows] + [r[1] + 1.96 * (r[2] or 0) for r in rows] + [0.0]
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi += 1
    span = hi - lo
    lo, hi = lo - span * 0.08, hi + span * 0.08

    def Y(v):
        return pad_t + h * (1 - (v - lo) / (hi - lo))
    bw = w / len(rows)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
             'font-family="Helvetica,Arial" font-size="11">' % (width, height, width, height),
             '<rect width="100%" height="100%" fill="#ffffff"/>',
             '<text x="%d" y="20" font-size="14" font-weight="bold" fill="#1a1a1a">%s</text>'
             % (pad_l, html.escape(title))]
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#e3e3e3"/>'
                     % (pad_l, pad_l + w, Y(v), Y(v)))
        parts.append('<text x="%d" y="%.1f" text-anchor="end" fill="#555">%s</text>'
                     % (pad_l - 6, Y(v) + 4, html.escape(_short_money(v))))
    parts.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="#333"/>' % (pad_l, pad_l + w, Y(0), Y(0)))
    for k, (name, m, se) in enumerate(rows):
        x0 = pad_l + bw * k + bw * 0.2
        color = "#4f8f3a" if m >= 0 else "#c0504d"
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                     % (x0, min(Y(m), Y(0)), bw * 0.6, abs(Y(m) - Y(0)), color))
        if se:
            xc = x0 + bw * 0.3
            parts.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="#1a1a1a"/>'
                         % (xc, xc, Y(m - 1.96 * se), Y(m + 1.96 * se)))
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" fill="#1a1a1a">%s</text>'
                     % (x0 + bw * 0.3, pad_t + h + 18, html.escape(name)))
    parts.append("</svg>")
    return "".join(parts)


# --------------------------------------------------------------------------------------- format
def _money(x):
    if x is None:
        return "n/a"
    return ("-$" if x < 0 else "$") + format(abs(float(x)), ",.0f")


def _holdout_part(rep, passed):
    """The holdout part of V7's test, said with the total beside it (v05 PDF error 4, 18 Dec 2026).

    "Yes" alone read as "V7 made money in the holdout". The part is per signal, and V7's holdout
    total can be a loss while the per-signal mean is above zero by a margin that cannot be told
    from zero; both are printed."""
    h = (rep or {}).get("holdout") or {}
    pr = h.get("paired") or {}
    total = (h.get("v7") or {}).get("total_usd")
    t = pr.get("t")
    m = pr.get("mean_diff_usd")
    ms = "n/a" if m is None else ("%s$%.2f" % ("-" if float(m) < 0 else "+", abs(float(m))))
    text = "%s, %s a signal with t %s" % ("yes" if passed else "no", ms, _num(t, 2))
    if passed and t is not None and abs(float(t)) < 1.96:
        text += ", a margin that cannot be told from zero"
    if total is not None:
        text += "; V7's holdout total was %s" % _money(total)
    return text


def _dd(x):
    """A drawdown in dollars, printed as the loss it is (v05 PDF errors 1 and 2, 18 Dec 2026).

    The independent curve starts every session from $100,000, so a running loss is not a share of
    any balance: as a percentage of $100,000 it read -158% and -241%. Dollars are the honest unit.
    """
    if x is None:
        return "n/a"
    return _money(-abs(float(x)))


def _short_money(v):
    a = abs(v)
    s = ("%.2fM" % (a / 1e6)) if a >= 1e6 else ("%.0fk" % (a / 1e3)) if a >= 1e4 else format(a, ",.0f")
    return ("-$" if v < 0 else "$") + s


def _pct(x, nd=2):
    return "n/a" if x is None else ("%+.*f%%" % (nd, float(x)))


def _num(x, nd=2):
    return "n/a" if x is None else ("%.*f" % (nd, float(x)))


def _label(n):
    return "V0 (account A)" if n == "V0" else ("B (account)" if n == "B" else n)


def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def results_table(fig, names):
    rows = []
    for n in names:
        f = fig.get(n)
        if not f:
            continue
        wm = f["worst_month"]
        rows.append([_label(n), _money(f["pnl"]), _pct(f["return_pct"]), _money(f["mean_day"]),
                     _num(f["t"]), _num(f["sharpe"]), _dd(f["max_dd_usd"]),
                     _num(f["profit_factor"]), _num(f["win_rate_pct"], 1) + "%", f["trades"],
                     _money(f["worst_day"]), ("%s %s" % (wm[0], _money(wm[1]))) if wm else "n/a"])
    return _table(["Book", "Total P&L", "Return", "Mean day", "t", "Sharpe", "Max drawdown (dollars)", "Profit factor",
                   "Win rate", "Trades", "Worst day", "Worst month"], rows)


def benchmark_table(fig, names):
    rows = []
    for n in names:
        f = fig.get(n)
        if not f:
            continue
        rows.append([_label(n), _pct(f["return_pct"]), _pct(f["qqq_full_return_pct"]),
                     _pct(f["qqq_deployed_return_pct"]), _num(f["mean_deployment_pct"], 1) + "%"
                     if f["mean_deployment_pct"] is not None else "n/a"])
    return _table(["Book", "Book return", "QQQ held, full", "QQQ on the book's deployment",
                   "Mean share at market"], rows)


def cost_table(fig, names):
    rows = []
    for n in names:
        f = fig.get(n)
        if not f:
            continue
        rows.append([_label(n), _money(f["cost_commission"]), _money(f["cost_slippage"]),
                     _pct(f["return_pct"]), _pct(f["return_2x_slippage_pct"]), _money(f["mean_day_2x_slippage"]),
                     _num(f["t_2x_slippage"]), f["ambiguous_trades"], _money(f["ambiguous_gap_usd"]),
                     f["no_quote_exits"]])
    return _table(["Book", "Commission", "Slippage", "Return", "Return, slippage x2", "Mean day, x2",
                   "t, x2", "Ambiguous trades", "Target-first minus official",
                   "Stops and targets priced at the level, no quote"], rows)


def compound_table(fig, names):
    rows = []
    for n in names:
        f = fig.get(n)
        if not f:
            continue
        rows.append([_label(n), _pct(f["return_pct"]), _dd(f["max_dd_usd"]),
                     _pct(f["compounded_return_pct"]),
                     _pct(f["compounded_max_dd_pct"]),
                     _money(f["compounded_final"]) if f["compounded_final"] is not None
                     else (f["compounded_status"] or "not measured")])
    return _table(["Book", "Independent return", "Independent max drawdown (dollars)", "Compounded return",
                   "Compounded max DD", "Compounded end equity"], rows)


def year_table(dev, hold, names):
    years = sorted({y for w in (dev, hold) for f in (w or {}).values() if f for y in f["years"]})
    rows = []
    for n in names:
        cells = [_label(n)]
        for y in years:
            v = None
            for w in (dev, hold):
                f = (w or {}).get(n)
                if f and y in f["years"]:
                    v = (v or 0.0) + (f["years"][y]["pct"] or 0.0)
            cells.append(_pct(v))
        rows.append(cells)
    return _table(["Book"] + years, rows), years


# --------------------------------------------------------------------------------------- build
POOL_CSV = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "universe", "universe_v02_pool-190.csv")


def pool(path=POOL_CSV):
    """POOL: the 190-name pool the run ranked each session, as the repository holds it, for the
    report's reference appendix. Read from the file itself, never retyped."""
    import csv
    if not os.path.exists(path):
        return None
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    return {"path": "universe/universe_v02_pool-190.csv", "sha256": _sha256(path),
            "names": [{"rank": r.get("rank"), "ticker": r.get("ticker"), "company": r.get("company"),
                       "source": r.get("source"), "indices": r.get("indices")} for r in rows]}


def build(out, bars_dirs=None, store=None, jobs=1, random_entry=None, v7_dir=None, published=None):
    paths = {
        "development report": os.path.join(out, "report.json"),
        "development index": os.path.join(out, "index.json"),
        "holdout report": os.path.join(out, "holdout", "report.json"),
        "holdout index": os.path.join(out, "holdout", "index.json"),
        "compounded pass": os.path.join(out, "compound.json"),
        "random-entry test": random_entry or os.path.join(out, "random_entry.json"),
    }
    dev_r, dev_i = _load(paths["development report"]), _load(paths["development index"])
    hold_r, hold_i = _load(paths["holdout report"]), _load(paths["holdout index"])
    comp = _load(paths["compounded pass"])
    rnd = _load(paths["random-entry test"])
    if not dev_r or not dev_i:
        raise SystemExit("no development report.json and index.json in %s: run the merge first" % out)
    names = names_of(dev_r)
    dev = {n: window_figures(dev_r, dev_i, n) for n in names}
    hold = {n: window_figures(hold_r, hold_i, n) for n in names} if (hold_r and hold_i) else {}
    v7 = load_v7(v7_dir)
    if v7:
        # V7 (SPEC v16 section 8.8) is scored on V4's sessions and population, beside every book
        if "V4" not in dev:
            raise SystemExit("V7 is measured against V4 and this run has no V4")
        dev["V7"] = v7_figures(v7["rows"], v7["report"].get("development"), dev["V4"])
        if hold and hold.get("V4"):
            hold["V7"] = v7_figures(v7["rows"], v7["report"].get("holdout"), hold["V4"])
        names = [n for n in BOOK_ORDER if n in names or n == "V7"] + \
            [n for n in names if n not in BOOK_ORDER]
        paths.update(v7["inputs"])
    dev_pop = (dev.get("V0") or next(iter(dev.values())))["_population"]
    hold_pop = (hold.get("V0") or next(iter(hold.values()), {}) or {}).get("_population") if hold else None
    dev_series = {n: f["_series"] for n, f in dev.items() if f}
    dev_series["_population"] = dev_pop
    hold_series = {n: f["_series"] for n, f in hold.items() if f} if hold else {}
    if hold:
        hold_series["_population"] = hold_pop
    compound_fill(comp, dev, hold)
    ab = a_or_b(dev_series, hold_series)
    v = verdict(dev, hold, names)
    ladders = {"development": ladder({n: dev_series[n] for n in names}, names, dev_pop)}
    if hold:
        ladders["holdout"] = ladder({n: hold_series[n] for n in names}, names, hold_pop)
    books = [n for n in names if n != "V7"]
    checks = {"development": integrity(dev_r, dev_i, books)}
    if hold:
        checks["holdout"] = integrity(hold_r, hold_i, books)
    if v7:
        for w, row in v7_integrity({"development": dev, "holdout": hold}, v7["report"]).items():
            checks.setdefault(w, []).append(row)
    windows = {"development": [d for d, _ in dev_series[names[0]]],
               "holdout": [d for d, _ in hold_series.get(names[0], [])] if hold else []}
    missing = missing_summary(scan_bars(bars_dirs, store, jobs), windows) if bars_dirs else None
    boundary = (hold_r or {}).get("meta", {}).get("first_day") if hold_r else None
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "inputs": {k: {"path": p, "sha256": _sha256(p)} for k, p in paths.items()},
        "names": names,
        "development": dev, "holdout": hold,
        "a_or_b": ab, "verdict": v, "ladders": ladders, "integrity": checks,
        "missing": missing, "random_entry": rnd, "compound": comp, "pool": pool(),
        "meta": {"development": dev_r.get("meta") or {}, "holdout": (hold_r or {}).get("meta") or {}},
        "reports": {"development": dev_r, "holdout": hold_r},
        "boundary": boundary,
        "v7": ({"report": {k: v for k, v in v7["report"].items() if k != "v4_against_published"},
                "v4_against_published": v7["report"].get("v4_against_published")} if v7 else None),
        "published": published_check(out, published),
    }


def curves(doc):
    """The five-year curves per name: independent cumulative, compounded equity, QQQ held."""
    names = doc["names"]
    days = [d for d, _ in doc["development"][names[0]]["_series"]]
    if doc["holdout"]:
        days += [d for d, _ in doc["holdout"][names[0]]["_series"]]
    out = {"days": days, "independent": {}, "compounded": {}, "qqq": None}
    for n in names:
        ser = list(doc["development"][n]["_series"]) + (list(doc["holdout"][n]["_series"])
                                                        if doc["holdout"].get(n) else [])
        eq, run = [], START
        for _d, p in ser:
            run += p
            eq.append(run)
        out["independent"][n] = eq
        cb = ((doc.get("compound") or {}).get("books") or {}).get(n) or {}
        cdays = [str(d) for d in (doc.get("compound") or {}).get("days") or []]
        path = cb.get("equity") or []
        if path and len(path) == len(cdays) + 1:
            m = dict(zip(cdays, path[1:]))
            out["compounded"][n] = [m.get(d) for d in days]
    closes, first_open = {}, None
    for w in ("development", "holdout"):
        meta = doc["meta"].get(w) or {}
        closes.update({str(k): float(v) for k, v in (meta.get("qqq_closes") or {}).items()})
        if w == "development":
            first_open = meta.get("qqq_first_open")
    if closes and first_open:
        out["qqq"] = [START * closes[d] / float(first_open) if d in closes else None for d in days]
    return out


def charts(doc, cv):
    """{file name: svg}"""
    out = {}
    names = doc["names"]
    days, b = cv["days"], doc["boundary"]
    out["overview-independent.svg"] = svg_lines(
        "Five years, every book, $100,000 each session (cumulative P&L on $100,000)", days,
        [(_label(n), cv["independent"][n], PALETTE[k % len(PALETTE)]) for k, n in enumerate(names)]
        + ([("QQQ held", cv["qqq"], "#000000")] if cv["qqq"] else []), boundary=b)
    for k, n in enumerate(names):
        ser = [("$100k each session", cv["independent"][n], "#1f4e79")]
        if cv["compounded"].get(n):
            ser.append(("Compounded", cv["compounded"][n], "#c0504d"))
        if cv["qqq"]:
            ser.append(("QQQ held", cv["qqq"], "#9a9a9a"))
        out["book-%s.svg" % n] = svg_lines("%s: five years" % _label(n), days, ser, boundary=b)
    if doc["holdout"]:
        rows = [(n, doc["holdout"][n]["mean_day"], doc["holdout"][n]["se_day"]) for n in names
                if doc["holdout"].get(n)]
        out["holdout-mean-day.svg"] = svg_bars("Holdout: mean P&L a session with its 95% band", rows)
    if doc["development"]:
        rows = [(n, doc["development"][n]["mean_day"], doc["development"][n]["se_day"]) for n in names]
        out["development-mean-day.svg"] = svg_bars("Development: mean P&L a session with its 95% band", rows)
    return out


def render(doc, chart_files):
    """The report as Markdown. Charts are referenced as charts/<file>."""
    names = doc["names"]
    dev, hold = doc["development"], doc["holdout"]
    dm, hm = doc["meta"]["development"], doc["meta"]["holdout"]
    v, ab = doc["verdict"], doc["a_or_b"]
    L = []
    L.append("# Nasdaq opening-range breakout: the five-year study")
    L.append("")
    L.append("Development window %s to %s (%d sessions); holdout %s to %s (%d sessions). "
             "All times are US market time (New York). Generated %s from the merged replay."
             % (dm.get("first_day"), dm.get("last_day"), len(dev[names[0]]["_series"]),
                hm.get("first_day", "n/a"), hm.get("last_day", "n/a"),
                len(hold[names[0]]["_series"]) if hold else 0, doc["generated_at"]))
    L.append("")
    # ---- 1. verdict
    L.append("## 1. Recommendation")
    L.append("")
    live = v["live"]
    L.append("**Going live:** " + ("supported for %s. " % ", ".join(live["books"]) if live["supported"]
                                   else "not supported by these numbers. ") + live["why"] + ".")
    L.append("")
    L.append("**Account A or B:** %s, because %s." % (ab["pick"] or "no pick", ab["why"]))
    L.append("")
    if hold:
        order = v.get("holdout_order") or []
        hl = doc["ladders"].get("holdout") or []
        lead = hl[0]["name"] if hl else None
        sep = (hl[1].get("vs_above") or {}) if len(hl) > 1 else {}
        L.append("**The books, by holdout mean day:** %s. %s" % (
            ", ".join("%s %s" % (_label(n), _money(hold[n]["mean_day"])) for n in order),
            ("%s leads by total; against %s, next by total, the paired test reads %s (t %s)."
             % (_label(lead), _label(hl[1]["name"]), "a tie" if sep.get("tied", True) else "a real difference",
                _num(sep.get("t")))) if lead and len(hl) > 1 else ""))
        L.append("")
    comp_line = []
    for n in (live["books"] or ["V0", "B"]):
        f = hold.get(n) or dev.get(n)
        if f:
            comp_line.append("%s: %s independent against %s compounded" % (
                _label(n), _pct(f["return_pct"]), _pct(f["compounded_return_pct"])))
    L.append("**Compounding:** %s. %s." % (
        "worth taking for the book that goes live, where the edge is measured" if live["supported"]
        else "not recommended: compounding a book with no measured edge only makes its result larger "
             "either way", "; ".join(comp_line) or "no compounded figures"))
    L.append("")
    v7 = doc.get("v7")
    if v7:
        rep = v7["report"]
        vd = rep.get("verdict") or {}
        ck = vd.get("checks") or {}
        L.append("**V7, the retest entry (SPEC v16 section 11.15):** %s. Its success test was written "
                 "before its run: a positive five-year total (%s), a positive development paired "
                 "mean per signal against V4 with t of at least 2 (%s), and a positive holdout "
                 "paired mean (%s). The holdout was already seen when V7 was chosen, so it is not "
                 "a clean test; the verdict on V7 comes from live paper trading." % (
                     vd.get("reading", "no reading"),
                     "yes" if ck.get("five_year_total_positive") else "no",
                     "yes" if ck.get("development_paired_mean_positive_t_at_least_2") else "no",
                     _holdout_part(rep, ck.get("holdout_paired_mean_positive"))))
        L.append("")
        rows = []
        for key, label in (("development", "Development"), ("holdout", "Holdout (already seen)"),
                           ("five_years", "Five years")):
            f = rep.get(key) or {}
            pr = f.get("paired") or {}
            gaps = (f.get("data_gaps") or {}).get("any") or {}
            rows.append([label, f.get("signals"), _num(f.get("fill_rate_pct"), 1) + "%",
                         _money((f.get("v4") or {}).get("total_usd")),
                         _money((f.get("v7") or {}).get("total_usd")),
                         _num(pr.get("mean_diff_usd"), 2), _num(pr.get("t"), 2),
                         _num(f.get("entry_cents_better_than_v4"), 2),
                         "%s (%s%%)" % (gaps.get("count"), _num(gaps.get("pct"), 2))])
        L.append(_table(["Window", "V4 signals", "V7 filled", "V4 total", "V7 total",
                         "V7 minus V4 a signal", "t", "Cents a share cheaper", "On missing data"], rows))
        L.append("")
        L.append("A V4 signal V7 skipped scores 0 in V7's column. \"On missing data\" counts the "
                 "signals whose five candles had a missing minute, whose decision found no usable "
                 "quote, or whose exit was priced without a quote.")
        L.append("")
    L.append("The rules these sentences follow were fixed in the study code before it read the numbers:")
    L.append("")
    for k, r in enumerate(v["rules"], 1):
        L.append("%d. %s" % (k, r))
    L.append("")
    # ---- 2. strategy
    L.append("## 2. The strategy")
    L.append("")
    L.append("An intraday long-only opening-range breakout on the hundred most traded of 190 approved "
             "Nasdaq names, ranked each morning by their 20-session average traded value. QQQ is the "
             "benchmark and never one of the hundred.")
    L.append("")
    L.append("- **Opening range:** the high and low of the 09:30 to 09:34 one-minute candles.")
    L.append("- **Entry window:** 09:39 to 15:30 inclusive. All seven conditions must hold on the same "
             "completed one-minute candle: close above the opening-range high and the ask above it; "
             "close above the session VWAP; close above EMA9 of one-minute closes (after nine actual "
             "closes); a green candle; volume at least 1.5 times the same minute's 20-session average; "
             "the stock's gain from its open above QQQ's; the spread at most 0.30% of the mid.")
    L.append("- **Order:** a limit at the decision ask plus the larger of 1 cent and 2 bps, capped at "
             "3 bps, resting at most 10 seconds and never past its own minute. The decision quote is "
             "the last quote 2 seconds after the candle's close.")
    L.append("- **Size and limits:** 20% of equity a position, two positions at most, at most 40% of "
             "equity at market, 2% of the starting capital never spent. The strongest name against "
             "QQQ takes a free slot.")
    L.append("- **Exits (V0, account A):** stop 0.65% under the fill, triggered by a trade at or "
             "under it and filled at the bid; target 1.30% over the fill; everything flat at 15:50 "
             "(10 minutes before the close on a half day). A daily stop at 2% under the day's opening "
             "equity. A 30-minute cooldown after any exit, and no re-entry in a name after its stop.")
    L.append("- **Costs:** $0.005 a share commission and 0.02% slippage on every execution, entry and exit.")
    L.append("")
    # ---- 3. books
    L.append("## 3. The books and the two accounts")
    L.append("")
    L.append("Each book runs on the same signals with its own cash, slots, cooldown and stop ban, as a "
             "whole account. All were declared before the first session and every one is published.")
    L.append("")
    for n in names:
        if n in BOOKS:
            title, what, why = BOOKS[n]
            L.append("- **%s: %s.** %s %s" % (_label(n), title, what, why))
    L.append("")
    # ---- 4. data and method
    L.append("## 4. Data and method")
    L.append("")
    L.append("- **Data:** one-minute SIP bars for the 190 names and QQQ, split-adjusted only by splits "
             "effective on or before each replayed day; SIP quotes for the minutes where conditions 1 "
             "to 6 held and for open positions. No trade prints: a stop or target triggers on the "
             "minute bar's low or high.")
    L.append("- **Blind replay:** every decision reads only data at or before its own moment, through "
             "the same functions the live engine calls.")
    L.append("- **Development and holdout:** the first four years were the development window; the last "
             "year was sealed until the rules were final and opened once, on 16 December 2026. They "
             "are reported apart and never pooled.")
    L.append("- **The primary figure:** every session starts from $100,000, so sessions are independent "
             "and the mean, SE and t are valid. The compounded account, each session trading the "
             "equity the last one ended with, is replayed separately and shown beside it.")
    L.append("- **Statistics:** mean P&L a session over the sessions from the first tradable day, SE = "
             "sd / sqrt(n), t = mean / SE. Sharpe = mean / sd x sqrt(252) on the daily return on "
             "$100,000. Max drawdown is the deepest fall of the cumulative P&L from its peak. Profit "
             "factor is the gross of winning trades over the gross of losing trades. Books are compared "
             "by the paired test on their per-session difference.")
    L.append("- **Ambiguous minutes:** when one bar crosses both the stop and the target, the stop is "
             "taken first (the official figure); the target-first figure is printed as the bound.")
    L.append("- **Missing data:** the run was made on the tape on disk with no further pulls. An exit "
             "whose minute had no usable quote was priced at its level and counted.")
    L.append("")
    # ---- 5. missing
    L.append("## 5. Missing data")
    L.append("")
    ms = doc["missing"]
    if ms:
        # v05 PDF error 5 (18 Dec 2026): the cells are every name in the day's bars file - the whole
        # pool and QQQ, about 189 names a session - not "the names each session traded", and nothing
        # supported "rare". The text says what was counted, and QQQ's own share is given apart.
        L.append("**%s of all name-minutes in the run had no bar** (%s of %s minute cells over %d "
                 "sessions, 09:30 to the close, for every name in each session's bars file: the whole "
                 "pool and QQQ, about %s names a session, not only the names the run could trade). "
                 "Development %s, holdout %s. %d of the %d sessions had more than 1%% missing. A "
                 "minute with no bar is a minute with no trade in the tape; the table below gives them "
                 "by hour.%s" % (
                     _pct(ms["missing_pct"], 3).lstrip("+"), format(ms["missing"], ","), format(ms["cells"], ","),
                     ms["sessions"], ms.get("names_per_session") or "n/a",
                     _pct(ms["per_window"].get("development", {}).get("missing_pct"), 3).lstrip("+"),
                     _pct(ms["per_window"].get("holdout", {}).get("missing_pct"), 3).lstrip("+"),
                     ms["sessions_over_1pct"], ms["sessions"],
                     (" QQQ alone: %s." % _pct(ms["qqq_missing_pct"], 3).lstrip("+"))
                     if ms.get("qqq_missing_pct") is not None else ""))
        L.append("")
        L.append(_table(["Hour (New York)", "Minutes with no bar"],
                        [[r["hour"], _pct(r["missing_pct"], 3).lstrip("+")] for r in ms["by_hour"]]))
        L.append("")
        L.append("The sessions with the most missing minutes: " + "; ".join(
            "%s %s (most in %s)" % (r["day"], _pct(r["missing_pct"]).lstrip("+"), r["worst_hour"])
            for r in ms["worst_sessions"]) + ".")
    else:
        L.append("The minute count was not run (it needs the shards' bars dumps). The exit counts below "
                 "are from the replay itself.")
    L.append("")
    for w, r in (("Development", doc["reports"]["development"]), ("Holdout", doc["reports"]["holdout"])):
        if not r:
            continue
        un = r.get("unresolved_exits") or {}
        ea = r.get("priced_from_earlier_minute") or {}
        L.append("- **%s:** %s exits with nothing at or before their minute (%s of exits), and %s priced "
                 "from an earlier minute's bar (%s of exits), on %d and %d sessions." % (
                     w, un.get("total", 0), _pct(un.get("share_of_exits_pct"), 3).lstrip("+"),
                     ea.get("total", 0), _pct(ea.get("share_of_exits_pct"), 3).lstrip("+"),
                     len(un.get("by_day") or {}), len(ea.get("by_day") or {})))
    L.append("")
    # NOQ (the external check of 17 December, item 4): the exits that met no usable quote belong
    # in the missing-data section, beside the minutes; a window where most exits are priced this
    # way reads differently from one where few are
    for w, fig in (("Development", dev), ("Holdout", hold)):
        if not fig:
            continue
        L.append("- **%s, exits without a usable quote:** %s." % (w, "; ".join(
            "%s %s priced at the level, %s quote-defect trades" % (
                _label(n), fig[n]["no_quote_exits"] or 0, fig[n]["quote_defect_trades"] or 0)
            for n in names if fig.get(n))))
    L.append("")
    L.append("A sell priced at its level or at the minute's close when no bid was recorded is the "
             "best case for the book (no bid below the level, no spread), so where these exits are "
             "many the losses are, if anything, understated.")
    L.append("")
    # ---- 6/7. results
    for k, (w, fig, img) in enumerate((("holdout", hold, "holdout-mean-day.svg"),
                                       ("development", dev, "development-mean-day.svg")), 6):
        if not fig:
            L.append("## %d. Results: the %s" % (k, w))
            L.append("")
            L.append("No %s report was found." % w)
            L.append("")
            continue
        f0 = fig[names[0]]
        L.append("## %d. Results: the %s, %s to %s" % (k, "holdout year" if w == "holdout" else
                                                        "development window", f0["first_day"], f0["last_day"]))
        L.append("")
        L.append("$100,000 each session. %d sessions; statistics over %d sessions from %s." % (
            f0["sessions"], f0["statistics_sessions"], f0["first_tradable_day"] or f0["first_day"]))
        L.append("")
        L.append(results_table(fig, names))
        L.append("")
        L.append("Win rate and profit factor are over %s. Quote-defect trades (an exit the engine "
                 "sent that found no usable quote, nearly all the 15:50 flatten): %s." % (
                     f0["rates_over"], ", ".join("%s %s" % (_label(n), fig[n]["quote_defect_trades"])
                                                 for n in names if fig.get(n))))
        L.append("")
        if img in chart_files:
            L.append("![%s](charts/%s)" % (img, img))
            L.append("")
        L.append("**Against QQQ.** QQQ held is the last close over the first open, overnight gaps "
                 "included. QQQ on the book's deployment is each session's open-to-close move times the "
                 "share of the account the book had at market, summed.")
        L.append("")
        L.append(benchmark_table(fig, names))
        L.append("")
        L.append("**Costs and robustness.** Slippage x2 adds the same slippage again to every execution; "
                 "the fills are not replayed, so it is the cost line only.")
        L.append("")
        L.append(cost_table(fig, names))
        L.append("")
    # ---- 8. per year
    yt, _years = year_table(dev, hold, names)
    L.append("## 8. Year by year")
    L.append("")
    L.append("Return on $100,000 a session, each calendar year. The year the holdout starts in is "
             "split between the two windows and summed here only as a calendar row.")
    L.append("")
    L.append(yt)
    L.append("")
    # ---- 9. A vs B
    L.append("## 9. Account A against account B")
    L.append("")
    rows = []
    for w, t in ab["tests"].items():
        rows.append([w, _money(t["total_diff"]), _money(t["mean_diff"]), _money(t["se"]), _num(t["t"]),
                     "tied" if t["tied"] else ("B ahead" if t["mean_diff"] > 0 else "A ahead")])
    L.append(_table(["Window", "B minus A, total", "Mean a session", "SE", "t", "Reading"], rows))
    L.append("")
    # ---- 10. ladder
    L.append("## 10. The ranking by the paired test")
    L.append("")
    for w, rows_ in doc["ladders"].items():
        L.append("**%s.** " % w.capitalize() + "; ".join(
            ("%s %s" % (_label(r["name"]), _money(r["pnl"]))) +
            ((" (%s %s, t %s)" % ("tied with" if r["vs_above"]["tied"] else "below", _label(r["vs_above"]["above"]),
                                  _num(r["vs_above"]["t"]))) if r.get("vs_above") else "")
            for r in rows_) + ".")
        L.append("")
    # ---- 11. compounding
    L.append("## 11. Compounding against $100,000 a session")
    L.append("")
    L.append("The compounded account replays every session at the equity the last one ended with, so "
             "the book's own sizing, costs and limits decide the shares. The holdout's compounded "
             "figures start from the equity the development window ended with.")
    L.append("")
    for w, fig in (("Holdout", hold), ("Development", dev)):
        if fig:
            L.append("**%s.**" % w)
            L.append("")
            L.append(compound_table(fig, names))
            L.append("")
    # ---- 12. random entry
    L.append("## 12. Random entries with the same exits (V0, development window)")
    L.append("")
    rnd = doc["random_entry"]
    if rnd:
        L.append("V0's mean R a trade %s. %s" % (_num((rnd.get("v0") or {}).get("mean_r"), 4),
                                                 ((rnd.get("decision") or {}).get("reading") or "")))
        L.append("")
        rows = []
        for var, d in (rnd.get("variants") or {}).items():
            mr = d.get("mean_r") or {}
            rows.append([var, _num(mr.get("p5"), 4), _num(mr.get("median"), 4), _num(mr.get("p95"), 4),
                         _num(d.get("v0_percentile"), 1), d.get("skipped_random_trades")])
        L.append(_table(["Variant", "5th pct", "Median", "95th pct", "V0's percentile", "Skipped"], rows))
        if not (rnd.get("v0_parity") or {}).get("ok", True):
            L.append("")
            L.append("**The test's parity check failed: it is not a result.**")
    else:
        L.append("Not run. The test is its own command on the development window only "
                 "(`python3 -m monday.replay.random_entry`), 200 runs of each variant; until it runs, "
                 "nothing here says whether V0's entries beat chance.")
    L.append("")
    # ---- 13. charts
    L.append("## 13. Five-year curves")
    L.append("")
    L.append("Each chart draws the four years and the holdout end to end, with the holdout's start "
             "dashed. The blue line is $100,000 plus the cumulative P&L of $100,000-a-session trading "
             "(the verdict's basis); the red line is the compounded account; grey is QQQ held from the "
             "first session's open.")
    L.append("")
    for fn in ["overview-independent.svg"] + ["book-%s.svg" % n for n in names]:
        if fn in chart_files:
            L.append("![%s](charts/%s)" % (fn, fn))
            L.append("")
    # ---- 14. integrity and provenance
    L.append("## 14. Checks and provenance")
    L.append("")
    bad = [(w, r["name"]) for w, rows_ in doc["integrity"].items() for r in rows_ if not r["ok"]]
    L.append("- **The daily grid sums to the report's totals:** %s." % (
        "yes, for every book in both windows" if not bad else
        "NO for " + ", ".join("%s %s" % x for x in bad) + "; the figures above are not to be used"))
    pub = doc.get("published")
    if pub:
        L.append("- **This run's books against the published run, session by session:** %s." % "; ".join(
            "%s %s" % (w, ("the same to the cent over %d sessions" % v["sessions"]) if v.get("ok") else
                       ("%s sessions differ, first %s" % (v.get("differences", "n/a"),
                                                         v.get("first_differences", [])[:3]))
                       if "differences" in v else v.get("why"))
            for w, v in pub.items()))
    if doc.get("v7"):
        cmp_ = doc["v7"].get("v4_against_published") or {}
        if cmp_:
            L.append("- **V4 in the V7 run against the published index:** %d sessions compared, %d "
                     "different." % (cmp_.get("sessions_compared", 0), cmp_.get("sessions_different", 0)))
    for w, m in (("development", dm), ("holdout", hm)):
        if m:
            trees = m.get("trees") or {}
            # v05 PDF error 6 (18 Dec 2026): program values (None, True) were printed as words
            commit = (trees.get("replay") or {}).get("commit")
            unsealed = (m.get("seal") or {}).get("unsealed")
            L.append("- **%s run:** rules sha256 %s; replay code commit %s; %s sessions; holdout seal %s." % (
                w.capitalize(), str(m.get("rules_sha"))[:12],
                commit if commit else "not recorded in the run's index",
                m.get("sessions_run"),
                "opened before this run" if unsealed is True else
                ("closed" if unsealed is False else "state not recorded")))
    for k, i in doc["inputs"].items():
        L.append("- %s: `%s` sha256 %s" % (k, os.path.basename(i["path"]),
                                            ("`%s`" % i["sha256"]) if i["sha256"] else
                                            "not computed (the file was not given to the study)"))
    L.append("")
    L.append("Every figure in this document is in `study.json` beside it. Every rule the verdict "
             "applies is in section 1.")
    L.append("")
    # ---- 15. the pool, for reference
    pl = doc.get("pool")
    L.append("## 15. Appendix: the 190-stock pool")
    L.append("")
    if pl:
        L.append("The %d Sharia-compliant names the run worked from, listed for reference. Each session "
                 "ranked them by their average regular-hours traded value over the previous 20 "
                 "sessions and traded the top 100. The list is `%s` (sha256 `%s`); the rank below is "
                 "the file's own, from its build on 11 December 2026, not any session's." % (
                     len(pl["names"]), pl["path"], pl["sha256"]))
        L.append("")
        L.append(_table(["#", "Ticker", "Company", "Screens", "Indices"],
                        [[r["rank"], r["ticker"], r["company"], r["source"], r["indices"]]
                         for r in pl["names"]]))
    else:
        L.append("The pool file was not found beside the code.")
    L.append("")
    return "\n".join(L)


def to_html(md_text, chart_files):
    """A plain, printable HTML page: the Markdown's tables and headings, the charts inline."""
    out, in_table = [], False
    css = ("body{font-family:Georgia,'Times New Roman',serif;max-width:960px;margin:32px auto;color:#1a1a1a;"
           "line-height:1.45}h1{font-family:Helvetica,Arial;color:#1f4e79;border-bottom:3px solid #1f4e79}"
           "h2{font-family:Helvetica,Arial;color:#1f4e79;margin-top:34px}table{border-collapse:collapse;"
           "font-family:Helvetica,Arial;font-size:12px;margin:10px 0}td,th{border-bottom:1px solid #ddd;"
           "padding:4px 8px;text-align:right}th{background:#f2f5f9}td:first-child,th:first-child"
           "{text-align:left}code{font-size:11px}")
    out.append("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Five-year study</title><style>%s"
               "</style></head><body>" % css)

    def inline(s):
        s = html.escape(s)
        import re
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
        return s
    for line in md_text.split("\n"):
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(set(c) <= {"-"} for c in cells):
                continue
            if not in_table:
                out.append("<table><tr>%s</tr>" % "".join("<th>%s</th>" % inline(c) for c in cells))
                in_table = True
            else:
                out.append("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in cells))
            continue
        if in_table:
            out.append("</table>")
            in_table = False
        if line.startswith("!["):
            fn = line[line.index("(charts/") + 8:-1]
            out.append("<div>%s</div>" % chart_files.get(fn, ""))
        elif line.startswith("## "):
            out.append("<h2>%s</h2>" % inline(line[3:]))
        elif line.startswith("# "):
            out.append("<h1>%s</h1>" % inline(line[2:]))
        elif line.startswith("- "):
            out.append("<p style='margin:4px 0 4px 18px'>&bull; %s</p>" % inline(line[2:]))
        elif line.strip():
            out.append("<p>%s</p>" % inline(line))
    if in_table:
        out.append("</table>")
    out.append("</body></html>")
    return "\n".join(out)


def public(doc):
    """study.json: every printed figure, without the daily series and the embedded reports."""
    def strip(fig):
        return {n: {k: v for k, v in f.items() if not k.startswith("_")} for n, f in (fig or {}).items() if f}
    return {k: v for k, v in dict(doc, development=strip(doc["development"]),
                                  holdout=strip(doc["holdout"])).items()
            if k not in ("reports", "compound", "meta")}


def write(out, to=None, bars_dirs=None, store=None, jobs=1, random_entry=None, v7_dir=None,
          published=None):
    doc = build(out, bars_dirs=bars_dirs, store=store, jobs=jobs, random_entry=random_entry,
                v7_dir=v7_dir, published=published)
    cv = curves(doc)
    svgs = charts(doc, cv)
    to = to or os.path.join(out, "study")
    os.makedirs(os.path.join(to, "charts"), exist_ok=True)
    for fn, s in svgs.items():
        with open(os.path.join(to, "charts", fn), "w") as f:
            f.write(s)
    md = render(doc, svgs)
    with open(os.path.join(to, "study.md"), "w") as f:
        f.write(md)
    with open(os.path.join(to, "study.html"), "w") as f:
        f.write(to_html(md, svgs))
    with open(os.path.join(to, "study.json"), "w") as f:
        json.dump(public(doc), f, indent=1, default=str)
    return to, doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="the merged replay's output folder")
    ap.add_argument("--to", default=None, help="where to write the study (default <out>/study)")
    ap.add_argument("--bars-dump", action="append", default=None,
                    help="a shard's bars-dump folder; repeat for each shard")
    ap.add_argument("--store", default=None, help="the store, for session-overrides.json (half days)")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--random-entry", default=None, help="random_entry.json, if not in --out")
    ap.add_argument("--v7", default=None,
                    help="a --retest-v7 run's folder with v7-rows.json and v7-report.json: adds V7 "
                         "beside every book (SPEC v16 section 11.15)")
    ap.add_argument("--published", default=None,
                    help="the published run's folder: every book's P&L per session is checked against "
                         "its index files")
    a = ap.parse_args(argv)
    to, doc = write(a.out, a.to, a.bars_dump, a.store, a.jobs, a.random_entry, a.v7, a.published)
    print("wrote %s" % to)
    print("live: %s" % doc["verdict"]["live"]["why"])
    print("A or B: %s (%s)" % (doc["a_or_b"]["pick"], doc["a_or_b"]["why"]))
    bad = [r for rows in doc["integrity"].values() for r in rows if not r["ok"]]
    if bad:
        print("INTEGRITY: the daily grid does not sum to the report for %s" % [r["name"] for r in bad])
        return 1
    pub = doc.get("published") or {}
    if any(not v.get("ok") for v in pub.values()):
        print("PUBLISHED: this run's books differ from the published run: %s"
              % {w: v.get("differences", v.get("why")) for w, v in pub.items()})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
