"""V7, the retest-entry shadow of V4 (SPEC v16 §8.8), and its paired report (§11.15).

The question V7 answers is one: does V4 pay too much at the breakout, so that waiting for the
price to come back to the level and hold above it would buy cheaper and turn V4's result positive?
It changes the entry and nothing else.

The rule, per V4 signal (a minute at which V4 sends an entry order, filled or not):
  1. the level is the opening-range high, the highest high of the 09:30-09:34 candles;
  2. over the next five one-minute candles, the first candle whose low is at least $0.01 under the
     level and whose close is above it is the retest; a low exactly at the level is not a touch;
  3. at that candle's close plus the decision latency, the decision quote is read as V4 reads it and
     a buy limit is sent at V4's offset, resting against the recorded ask path as V4's does; if it
     does not fill, the signal is skipped;
  4. the position takes V4's share count for the signal and V4's stop price for the signal, and
     exits as V4 does: the stop, or the session's flatten. No target.
A signal with no retest, a retest after the entry window, a refused decision quote, an unfilled
order, or a fill at or under the stop is skipped and scores 0.

V7 is a shadow, not an account: it has no slots, no cash, no cooldown, no stop ban and no daily stop,
because it is measured signal by signal against V4 (§11.15), and an account of its own would take
different signals than V4 and measure something else.
"""
import argparse
import glob
import json
import math
import os
import sys
from collections import defaultdict

NAME = "V7"
BASE_BOOK = "V4"
RETEST_CANDLES = 5          # the five one-minute candles after the signal candle
TOUCH_BELOW = 0.01          # a touch is a low at least one cent under the level
EPS = 1e-9
START = 100000.0

# what a skipped signal records, so the report can count each reason
OUTCOMES = ("filled", "no_retest", "past_entry_window", "no_decision_quote", "unfilled",
            "fill_at_or_below_stop", "no_shares", "no_level")


def touched(bar, level):
    """The retest candle: its low at least one cent under the level, its close above the level."""
    if bar is None or level is None:
        return False
    try:
        low, close = float(bar["l"]), float(bar["c"])
    except (KeyError, TypeError, ValueError):
        return False
    return low <= float(level) - TOUCH_BELOW + EPS and close > float(level) + EPS


def new_watch(day, sym, signal_i, level, v4_filled, shares, stop):
    """A V4 signal V7 watches. shares and stop are V4's for the signal (§8.8)."""
    return {
        "book": NAME, "day": str(day), "symbol": sym, "signal_i": int(signal_i),
        "signal_minute": int(signal_i) + 1, "level": level, "v4_filled": bool(v4_filled),
        "v4_entry_id": None, "shares": int(shares or 0), "stop": stop,
        "outcome": None if level is not None else "no_level",
        "touch_i": None, "candles": [], "missing_candles": 0, "halted_candles": 0,
        "decision_quote": None, "ask": None, "limit": None, "fill_price": None, "fill_t": None,
        "fill_how": None, "exit": None, "exit_i": None, "exit_kind": None, "fill_source": None,
        "priced_without_quote": False, "quote_defect": False, "ambiguous": False,
        "gross": 0.0, "costs": 0.0, "pnl": 0.0, "v4_pnl": 0.0, "v4_quote_defect": False,
    }


def watching(w, i):
    """True while minute i is one of the watch's five candles and no outcome is set."""
    return w["outcome"] is None and w["signal_i"] < int(i) <= w["signal_i"] + RETEST_CANDLES


def see_candle(w, i, bar, halted=False):
    """Read candle i for a watch. Returns True when it is the retest candle.

    A missing candle and a halted candle count among the five and cannot be the retest. When the
    fifth candle is read without a retest, the signal is skipped as no_retest.
    """
    if bar is None:
        w["missing_candles"] += 1
        w["candles"].append({"i": int(i), "missing": True})
    else:
        w["candles"].append({"i": int(i), "l": bar.get("l"), "c": bar.get("c"),
                             "halted": bool(halted)})
        if halted:
            w["halted_candles"] += 1
        elif touched(bar, w["level"]):
            w["touch_i"] = int(i)
            return True
    if int(i) >= w["signal_i"] + RETEST_CANDLES:
        w["outcome"] = "no_retest"
    return False


def close_out(w, price, i, kind, fill_source=None, priced_without_quote=False, quote_defect=False,
              ambiguous=False):
    """The V7 position's exit and its result, costed as every book's trade is (SPEC §2.7, §8.2)."""
    from . import books as B
    slip, commission = B.slip_cost, B.COMMISSION_PER_SHARE
    n = float(w["shares"])
    entry = float(w["fill_price"])
    gross = (float(price) - entry) * n
    costs = 2 * commission * n + slip(entry, n) + slip(float(price), n)
    w.update({"exit": float(price), "exit_i": int(i), "exit_kind": kind, "fill_source": fill_source,
              "priced_without_quote": bool(priced_without_quote), "quote_defect": bool(quote_defect),
              "ambiguous": bool(ambiguous), "gross": gross, "costs": costs, "pnl": gross - costs})
    return w


def data_affected(row):
    """Which of the three data gaps a V7 decision rests on (§11.15, caveat 2)."""
    return {
        "missing_candle": int(row.get("missing_candles") or 0) > 0,
        "no_decision_quote": row.get("outcome") == "no_decision_quote",
        "exit_without_quote": bool(row.get("priced_without_quote") or row.get("quote_defect")),
    }


# ---------------------------------------------------------------- the report (§11.15)

def _load_shards(paths):
    """V7 rows and V4 trades of the official (stop-first) run, and the run's days, from shard files."""
    rows, v4, days, metas = [], [], set(), []
    for p in paths:
        with open(p) as f:
            doc = json.load(f)
        metas.append(doc.get("meta") or {})
        for r in doc.get("results") or []:
            days.add(str(r["day"]))
            rows.extend(r.get("retest_rows") or [])
            v4.extend(dict(t, _day=str(r["day"])) for t in (r.get("trades") or [])
                      if t.get("book") == BASE_BOOK)
        del doc
    return rows, v4, sorted(days), metas


def _curve(day_list, daily):
    """Total, each year, and the max drawdown of one $100,000 account (the independent curve)."""
    eq, peak, mdd, mdd_pct = START, START, 0.0, 0.0
    years = defaultdict(float)
    for d in day_list:
        x = float(daily.get(d, 0.0))
        years[d[:4]] += x
        eq += x
        peak = max(peak, eq)
        if peak - eq > mdd:
            mdd, mdd_pct = peak - eq, (peak - eq) / peak * 100.0
    total = sum(float(daily.get(d, 0.0)) for d in day_list)
    return {"total_usd": round(total, 2), "end_equity_usd": round(START + total, 2),
            "by_year_usd": {y: round(v, 2) for y, v in sorted(years.items())},
            "max_drawdown_usd": round(mdd, 2), "max_drawdown_pct": round(mdd_pct, 3),
            "sessions": len(day_list)}


def _paired(rows):
    """The paired V7 - V4 mean per signal and its t-statistic."""
    d = [float(r["pnl"]) - float(r.get("v4_pnl") or 0.0) for r in rows]
    n = len(d)
    if n < 2:
        return {"signals": n, "mean_diff_usd": (round(d[0], 4) if n else None), "sd_usd": None,
                "t": None}
    mean = sum(d) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in d) / (n - 1))
    t = mean / (sd / math.sqrt(n)) if sd > 0 else None
    return {"signals": n, "mean_diff_usd": round(mean, 4), "sd_usd": round(sd, 4),
            "t": (round(t, 3) if t is not None else None)}


def window_figures(rows, v4_trades, day_list):
    days = set(day_list)
    rows = [r for r in rows if r["day"] in days]
    v4_trades = [t for t in v4_trades if t["_day"] in days]
    v7_daily, v4_daily = defaultdict(float), defaultdict(float)
    for r in rows:
        v7_daily[r["day"]] += float(r["pnl"])
        v4_daily[r["day"]] += float(r.get("v4_pnl") or 0.0)
    # every V4 trade belongs to one V4 signal, so the rows' V4 total must equal the trades' total
    v4_trades_total = sum(float(t["pnl"]) for t in v4_trades)
    outcomes = defaultdict(int)
    for r in rows:
        outcomes[r["outcome"]] += 1
    filled = [r for r in rows if r["outcome"] == "filled"]
    both = [r for r in filled if r.get("v4_fill_price") is not None]
    gap = {"missing_candle": 0, "no_decision_quote": 0, "exit_without_quote": 0, "any": 0}
    for r in rows:
        a = data_affected(r)
        for k, v in a.items():
            gap[k] += int(v)
        gap["any"] += int(any(a.values()))
    n = len(rows)
    better = [float(r["v4_fill_price"]) - float(r["fill_price"]) for r in both]
    better_pct = [(float(r["v4_fill_price"]) - float(r["fill_price"])) / float(r["v4_fill_price"]) * 100.0
                  for r in both]
    return {
        "signals": n,
        "outcomes": dict(sorted(outcomes.items())),
        "fill_rate_pct": round(len(filled) / n * 100.0, 2) if n else None,
        "v7": _curve(day_list, v7_daily),
        "v4": _curve(day_list, v4_daily),
        "v4_trades_total_usd": round(v4_trades_total, 2),
        "v4_rows_match_trades": abs(v4_trades_total - sum(v4_daily.values())) < 0.01,
        "v7_gross_usd": round(sum(float(r["gross"]) for r in rows), 2),
        "v7_costs_usd": round(sum(float(r["costs"]) for r in rows), 2),
        "paired": _paired(rows),
        "entry_cents_better_than_v4": (round(sum(better) / len(better) * 100.0, 3) if better else None),
        "entry_pct_better_than_v4": (round(sum(better_pct) / len(better_pct), 4) if better_pct else None),
        "both_filled": len(both),
        "data_gaps": {k: {"count": v, "pct": (round(v / n * 100.0, 2) if n else None)}
                      for k, v in gap.items()},
    }


def verdict(fig):
    """The success test of §11.15, written before any run. The replay is an indicator only."""
    five = fig["five_years"]
    dev = fig["development"]["paired"]
    hold = fig["holdout"]["paired"]
    checks = {
        "five_year_total_positive": five["v7"]["total_usd"] > 0,
        "development_paired_mean_positive_t_at_least_2": bool(
            dev["mean_diff_usd"] is not None and dev["mean_diff_usd"] > 0
            and dev["t"] is not None and dev["t"] >= 2.0),
        "holdout_paired_mean_positive": bool(hold["mean_diff_usd"] is not None
                                             and hold["mean_diff_usd"] > 0),
    }
    return {"checks": checks, "passes": all(checks.values()),
            "reading": ("worth taking to live paper trading" if all(checks.values())
                        else "not worth taking to live paper trading on this rule")}


def build(rows, v4_trades, days, holdout_start):
    """The report's figures: the development window, the holdout, and the five years."""
    dev = [d for d in days if d < holdout_start]
    hold = [d for d in days if d >= holdout_start]
    fig = {"rule": {"name": NAME, "base": BASE_BOOK, "candles": RETEST_CANDLES,
                    "touch_below_usd": TOUCH_BELOW},
           "holdout_start": holdout_start,
           "development": window_figures(rows, v4_trades, dev),
           "holdout": window_figures(rows, v4_trades, hold),
           "five_years": window_figures(rows, v4_trades, days)}
    fig["holdout"]["note"] = ("the holdout was already seen when V7 was chosen, so it is not a clean "
                              "out-of-sample test")
    fig["verdict"] = verdict(fig)
    return fig


def _fmt(x, d=2):
    return "n/a" if x is None else ("{:,.%df}" % d).format(x)


def render(fig):
    out = ["# V7, the retest entry, against V4", "",
           "Each V4 signal is compared with V7 on the same signal; a signal V7 skipped scores 0. "
           "One $100,000 account per day, after commission and slippage. All times ET.", ""]
    v = fig["verdict"]
    out += ["**Replay reading:** %s. Five-year total positive: %s; development paired mean positive "
            "with t of at least 2: %s; holdout paired mean positive: %s. The real verdict is live "
            "paper trading from here on." % (v["reading"],
                                              *("yes" if c else "no" for c in v["checks"].values())), ""]
    for key, label in (("development", "Development"), ("holdout", "Holdout (already seen)"),
                       ("five_years", "Five years")):
        f = fig[key]
        p = f["paired"]
        out += ["## %s" % label, "",
                "| | V4 | V7 |", "|---|---:|---:|",
                "| Total after costs | $%s | $%s |" % (_fmt(f["v4"]["total_usd"]), _fmt(f["v7"]["total_usd"])),
                "| Max drawdown | $%s (%s%%) | $%s (%s%%) |" % (
                    _fmt(f["v4"]["max_drawdown_usd"]), _fmt(f["v4"]["max_drawdown_pct"]),
                    _fmt(f["v7"]["max_drawdown_usd"]), _fmt(f["v7"]["max_drawdown_pct"]))]
        for y in sorted(set(f["v4"]["by_year_usd"]) | set(f["v7"]["by_year_usd"])):
            out.append("| %s | $%s | $%s |" % (y, _fmt(f["v4"]["by_year_usd"].get(y, 0.0)),
                                               _fmt(f["v7"]["by_year_usd"].get(y, 0.0))))
        out += ["",
                "- **Signals:** %d. V7 filled %s%% of them. Outcomes: %s." % (
                    f["signals"], _fmt(f["fill_rate_pct"]),
                    ", ".join("%s %d" % (k, n) for k, n in f["outcomes"].items())),
                "- **Paired V7 - V4 per signal:** mean $%s, t %s, over %d signals." % (
                    _fmt(p["mean_diff_usd"], 4), _fmt(p["t"], 3), p["signals"]),
                "- **Entry price where both filled (%d):** V7 paid %s cents a share less on average "
                "(%s%% of the price)." % (f["both_filled"], _fmt(f["entry_cents_better_than_v4"], 3),
                                          _fmt(f["entry_pct_better_than_v4"], 4)),
                "- **Decisions on missing or no-quote minutes:** %d (%s%%) in all: a missing candle "
                "among the five %d (%s%%), no usable decision quote %d (%s%%), an exit priced without "
                "a quote %d (%s%%)." % (
                    f["data_gaps"]["any"]["count"], _fmt(f["data_gaps"]["any"]["pct"]),
                    f["data_gaps"]["missing_candle"]["count"], _fmt(f["data_gaps"]["missing_candle"]["pct"]),
                    f["data_gaps"]["no_decision_quote"]["count"], _fmt(f["data_gaps"]["no_decision_quote"]["pct"]),
                    f["data_gaps"]["exit_without_quote"]["count"], _fmt(f["data_gaps"]["exit_without_quote"]["pct"])),
                ""]
    cmp_ = fig.get("v4_against_published")
    if cmp_:
        out.append("V4 in this run against the published run: %d sessions compared, %d different%s."
                   % (cmp_["sessions_compared"], cmp_["sessions_different"],
                      "" if cmp_["same"] else " (listed in v7-report.json)"))
        out.append("")
    out.append(fig["holdout"]["note"].capitalize() + ".")
    return "\n".join(out) + "\n"


def compare_index(v4_trades, days, index_paths):
    """V4's daily result in this run against an earlier run's index files (the published run).

    The rerun that carries V7 replays V4 by the same code on the same tape, so V4's result per session
    must equal the published index's to the cent; a session that differs is listed.
    """
    mine = defaultdict(float)
    for t in v4_trades:
        mine[t["_day"]] += float(t["pnl"])
    theirs = {}
    for p in index_paths:
        with open(p) as f:
            idx = json.load(f)
        for d in idx.get("days") or []:
            row = (d.get("books") or {}).get(BASE_BOOK)
            if row is not None:
                theirs[str(d["day"])] = float(row.get("pnl") or 0.0)
    both = [d for d in days if d in theirs]
    off = [(d, round(mine.get(d, 0.0), 2), round(theirs[d], 2)) for d in both
           if abs(mine.get(d, 0.0) - theirs[d]) > 0.011]
    return {"index_files": [os.path.basename(os.path.dirname(p)) + "/" + os.path.basename(p)
                            for p in index_paths],
            "sessions_compared": len(both), "sessions_not_in_index": len(days) - len(both),
            "sessions_different": len(off), "first_differences": off[:10],
            "same": not off and len(both) == len(days)}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m monday.replay.retest",
                                 description="V7's paired report from the shards of a --retest-v7 run")
    ap.add_argument("--shards", required=True, help="the --out directory of the --retest-v7 run")
    ap.add_argument("--n", type=int, required=True, help="the number of shards")
    ap.add_argument("--holdout-start", required=True)
    ap.add_argument("--out", default=None, help="where to write v7-report.json and v7-report.md")
    ap.add_argument("--compare-index", action="append", default=[],
                    help="an index.json of the published run; V4's result per session must match it")
    a = ap.parse_args(argv)
    paths = [os.path.join(a.shards, "shard-%d.json" % i) for i in range(a.n)]
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        raise SystemExit("missing shard files: %s" % ", ".join(missing))
    rows, v4, days, metas = _load_shards(paths)
    if not any(m.get("retest") == NAME for m in metas):
        raise SystemExit("these shards were not run with --retest-v7: no V7 rows to report")
    fig = build(rows, v4, days, a.holdout_start)
    if a.compare_index:
        fig["v4_against_published"] = compare_index(v4, days, a.compare_index)
    fig["shards"] = [os.path.basename(p) for p in paths]
    fig["sessions"] = len(days)
    out = a.out or a.shards
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "v7-report.json"), "w") as f:
        json.dump(fig, f, indent=1, sort_keys=True)
    with open(os.path.join(out, "v7-report.md"), "w") as f:
        f.write(render(fig))
    # every row, skipped signals included, for the study (monday.replay.study --v7) and the
    # outside check: the study scores V7 beside the books from these rows
    with open(os.path.join(out, "v7-rows.json"), "w") as f:
        json.dump(sorted(rows, key=lambda r: (str(r["day"]), r.get("signal_i") or 0, r.get("symbol") or "")), f)
    print(render(fig).split("\n")[4])
    return 0


if __name__ == "__main__":
    sys.exit(main())
