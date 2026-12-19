"""EA-33: what a quotes-only tape costs, measured on a 20-session development sample of trade prints.

The owner decided (13 Dec 2026, SPEC v08 proposed, §11.3) that the five-year tape is quotes only. A
stop or a target is still triggered by trades, read through the one-minute SIP bar, whose high and
low are built from prints; what the bar cannot give is the order of prints inside the minute. This
tool puts a number on that, from prints pulled for 20 development sessions and never a holdout one:

1. **Stop only:** stop triggers (stop, breakeven runner) whose minute has no print at or below the
   level.
2. **Target only:** target triggers whose minute has no print at least 1 c through the target.
3. **Both in one bar (EA-22's case):** minutes the replay counted as ambiguous because the bar spans
   the stop and the target. The replay settles them stop-first; the prints say what came first, and
   where the target came first the dollar difference is counted.

Steps, each its own subcommand:
    pick        the 20 sample days, evenly spread over the development window; refuses the holdout
    pull-list   from a replay of those days (its shard-*.json), the minutes whose prints are needed
    fetch       those prints, from /v2/stocks/trades, into <out>/trades-sample/<day>.json
    measure     the three counts and the dollar difference; --append-to adds them to a report

A trades file is {symbol: {minute: [[seconds_from_open, price, size], ...]}}.
"""
import argparse
import glob
import json
import os
from datetime import timezone

SAMPLE_SIZE = 20
TICK = 0.01
STOP_KINDS = ("stop", "breakeven runner")
TARGET_KINDS = ("target",)
WHAT = "trades-sample"


class HoldoutDay(RuntimeError):
    """A sample day on or after the holdout start: the sample is development only."""


def pick_days(days, holdout_start, n=SAMPLE_SIZE):
    """n development days, evenly spread, the first and the last development day included."""
    if not holdout_start:
        raise HoldoutDay("no holdout start given: the sample cannot prove it stays in development")
    dev = sorted(str(d) for d in days if str(d) < str(holdout_start))
    if len(dev) <= n:
        return dev
    step = (len(dev) - 1) / float(n - 1)
    return sorted({dev[int(round(k * step))] for k in range(n)})


def refuse_holdout(days, holdout_start):
    bad = [d for d in days if not holdout_start or str(d) >= str(holdout_start)]
    if bad:
        raise HoldoutDay("the trades sample is development only; on or after the holdout start %s: %s"
                         % (holdout_start, ", ".join(map(str, bad))))


def load_trades(shard_paths):
    """[(day, trade)] from replay shard files (the `results` the merge reads)."""
    out = []
    for p in shard_paths:
        doc = json.load(open(p))
        for r in doc.get("results") or []:
            for t in r.get("trades") or []:
                out.append((str(r["day"]), t))
    return out


def _measured(t):
    return t.get("kind") in STOP_KINDS + TARGET_KINDS


def pull_rows(trades, days):
    """One row per (day, symbol, minute) whose prints the measure reads."""
    days = set(map(str, days))
    seen = set()
    for day, t in trades:
        if day not in days or not _measured(t) or t.get("exit_bar") is None:
            continue
        key = (day, t["symbol"], int(t["exit_bar"]))
        if key not in seen:
            seen.add(key)
    return [{"day": d, "symbol": s, "minute": m, "what": WHAT} for d, s, m in sorted(seen)]


def fetch(rows, source, out, log=print):
    """Prints for each row's minute, merged into <out>/trades-sample/<day>.json (never written over)."""
    from . import tape_fetcher as F
    by_day = {}
    for r in rows:
        by_day.setdefault(r["day"], {}).setdefault(int(r["minute"]), set()).add(r["symbol"])
    for day, minutes in sorted(by_day.items()):
        path = os.path.join(out, WHAT, "%s.json" % day)
        fresh = {}
        for minute, syms in sorted(minutes.items()):
            got = source.trades(sorted(syms), F._iso(day, minute), F._iso(day, minute, end=True))
            for sym, rows_ in (got or {}).items():
                for tr in rows_ or []:
                    when = F._parse_ts(tr.get("t") or "")
                    if when.tzinfo is None:
                        when = when.replace(tzinfo=timezone.utc)
                    sec = (when.astimezone(F.ET) - F._open_et(day)).total_seconds()
                    if int(sec // 60) != minute:
                        continue
                    fresh.setdefault(sym, {}).setdefault(str(minute), []).append(
                        [round(sec, 3), tr.get("p"), tr.get("s")])
        merged, _ = F.merge_tape(path, fresh)
        F._write_json_atomic(path, merged)
        log("%s: %d minute(s), %d symbol(s)" % (day, len(minutes), len(fresh)))


def _prices(prints, sym, minute):
    return [(float(r[0]), float(r[1])) for r in ((prints.get(sym) or {}).get(str(minute)) or [])
            if r and r[1] is not None]


def _first(stamps):
    return min(stamps) if stamps else None


def _half(t):
    return float(t["shares"]) / 2.0


def measure(trades, prints_by_day, days):
    """The three counts and the dollar difference over the sample days."""
    days = set(map(str, days))
    doc = {"days": sorted(days), "measured": 0, "no_prints_in_minute": 0,
           "stop_only": {"n": 0, "no_print_at_level": 0},
           "target_only": {"n": 0, "no_print_through_target": 0},
           "both_in_one_bar": {"n": 0, "replay": "stop first", "stop_first": 0, "target_first": 0,
                               "only_stop_printed": 0, "only_target_printed": 0, "neither_printed": 0,
                               "pnl_difference": 0.0},
           "pnl_difference": 0.0, "rows": []}
    for day, t in trades:
        if day not in days or not _measured(t):
            continue
        prints = prints_by_day.get(day) or {}
        minute = int(t["exit_bar"])
        ps = _prices(prints, t["symbol"], minute)
        doc["measured"] += 1
        if not ps:
            doc["no_prints_in_minute"] += 1
            doc["rows"].append({"day": day, "symbol": t["symbol"], "minute": minute,
                                "book": t.get("book"), "case": "no prints in the minute"})
            continue
        kind = t["kind"]
        level = float(t["entry"]) if kind == "breakeven runner" else float(t["stop"])
        target = t.get("target")
        t_stop = _first([s for s, p in ps if p <= level + 1e-9])
        t_tgt = (_first([s for s, p in ps if p >= float(target) + TICK - 1e-9])
                 if target is not None else None)
        row = {"day": day, "symbol": t["symbol"], "minute": minute, "book": t.get("book"),
               "kind": kind}
        if t.get("ambiguous") and kind == "stop" and target is not None:
            b = doc["both_in_one_bar"]
            b["n"] += 1
            if t_stop is not None and t_tgt is not None:
                truth = "stop_first" if t_stop <= t_tgt else "target_first"
            elif t_stop is not None:
                truth = "only_stop_printed"
            elif t_tgt is not None:
                truth = "only_target_printed"
            else:
                truth = "neither_printed"
            b[truth] += 1
            diff = 0.0
            if truth in ("target_first", "only_target_printed"):
                exit_px = float(t["exit"])
                if t.get("book") == "B":
                    # half one leaves at the target; the runner's stop moves to the entry, and its
                    # later path is not in this minute: it is valued at the entry (stated in the report)
                    diff = ((float(target) - exit_px) * _half(t)
                            + (float(t["entry"]) - exit_px) * _half(t))
                else:
                    diff = (float(target) - exit_px) * float(t["shares"])
            b["pnl_difference"] += diff
            doc["pnl_difference"] += diff
            row.update(case="both in one bar", replay="stop first", prints=truth,
                       pnl_difference=round(diff, 2))
        elif kind in STOP_KINDS:
            doc["stop_only"]["n"] += 1
            if t_stop is None:
                doc["stop_only"]["no_print_at_level"] += 1
            row.update(case="stop", print_at_level=t_stop is not None)
        else:
            doc["target_only"]["n"] += 1
            if t_tgt is None:
                doc["target_only"]["no_print_through_target"] += 1
            row.update(case="target", print_through_target=t_tgt is not None)
        doc["rows"].append(row)
    doc["pnl_difference"] = round(doc["pnl_difference"], 2)
    doc["both_in_one_bar"]["pnl_difference"] = round(doc["both_in_one_bar"]["pnl_difference"], 2)
    return doc


def render(doc):
    s, t, b = doc["stop_only"], doc["target_only"], doc["both_in_one_bar"]
    lines = [
        "### Quotes only, against trade prints: the %d-session sample (EA-33)" % len(doc["days"]),
        "",
        "The tape is quotes only (SPEC v08 §11.3, proposed). Triggers read the one-minute SIP bar, "
        "built from trade prints; quotes price the fills. These counts come from trade prints pulled "
        "for %d development sessions, none in the holdout: %s." % (len(doc["days"]),
                                                                   ", ".join(doc["days"])),
        "",
        "| Case | Triggers | Without a print at the level | What the prints say |",
        "|---|---|---|---|",
        "| Stop only | %d | %d | |" % (s["n"], s["no_print_at_level"]),
        "| Target only | %d | %d | |" % (t["n"], t["no_print_through_target"]),
        "| Stop and target in one bar | %d | | replay: stop first. Prints: stop first %d, target "
        "first %d, only the stop printed %d, only the target printed %d, neither printed %d |"
        % (b["n"], b["stop_first"], b["target_first"], b["only_stop_printed"],
           b["only_target_printed"], b["neither_printed"]),
        "",
        "**Difference to the result in the sample:** $%.2f, all from the one-bar case (where the "
        "prints put the target first, the exit is re-priced at the target; for account B the runner "
        "half is valued at the entry, because its later path is outside the minute). %d trigger(s) "
        "had no print at all in their minute and are not classed."
        % (doc["pnl_difference"], doc["no_prints_in_minute"]),
    ]
    return "\n".join(lines) + "\n"


def _read_prints(out, days):
    res = {}
    for d in days:
        p = os.path.join(out, WHAT, "%s.json" % d)
        if os.path.exists(p):
            res[d] = json.load(open(p))
    return res


def _holdout_start(seal_dir, asked):
    from . import holdout as _holdout
    sealed = _holdout.sealed_boundary(seal_dir) if seal_dir else None
    return str(sealed or asked or "")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("pick", "pull-list", "fetch", "measure"):
        p = sub.add_parser(name)
        p.add_argument("--seal-dir", default=None, help="the folder holding HOLDOUT-SEAL.json")
        p.add_argument("--holdout-start", default=None)
        p.add_argument("--out", required=True)
        if name == "pick":
            p.add_argument("--store", required=True)
            p.add_argument("--n", type=int, default=SAMPLE_SIZE)
        else:
            p.add_argument("--days-file", required=True, help="the file `pick` wrote")
        if name in ("pull-list", "measure"):
            p.add_argument("--shards", required=True, help="glob of the sample replay's shard-*.json")
        if name == "measure":
            p.add_argument("--append-to", default=None, help="a replay out folder whose report "
                           "gets this section")
        if name == "fetch":
            p.add_argument("--feed", default="sip")
    a = ap.parse_args(argv)
    # B2 (§11.5): the seal is the data root's; `pick` reads the store, so it reads that seal unasked
    start = _holdout_start(a.seal_dir or getattr(a, "store", None), a.holdout_start)
    os.makedirs(a.out, exist_ok=True)
    if a.cmd == "pick":
        days = pick_days(json.load(open(os.path.join(a.store, "days.json"))), start, a.n)
        refuse_holdout(days, start)
        path = os.path.join(a.out, "trades-sample-days.json")
        json.dump(days, open(path, "w"), indent=1)
        print("%d sample day(s) -> %s" % (len(days), path))
        return 0
    days = json.load(open(a.days_file))
    refuse_holdout(days, start)
    if a.cmd == "pull-list":
        rows = pull_rows(load_trades(sorted(glob.glob(a.shards))), days)
        path = os.path.join(a.out, "trades-sample-pull-list.jsonl")
        with open(path, "w") as f:
            for r in rows:
                f.write(json.dumps(r, sort_keys=True) + "\n")
        print("%d minute(s) of trade prints -> %s" % (len(rows), path))
        return 0
    if a.cmd == "fetch":
        from . import tape_fetcher as F
        key = os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_KEY_ID")
        secret = os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            print("set APCA_API_KEY_ID and APCA_API_SECRET_KEY")
            return 2
        rows = [json.loads(l) for l in open(os.path.join(a.out, "trades-sample-pull-list.jsonl"))
                if l.strip()]
        refuse_holdout(sorted({r["day"] for r in rows}), start)
        fetch(rows, F.AlpacaQuotes(key, secret, feed=a.feed), a.out)
        return 0
    doc = measure(load_trades(sorted(glob.glob(a.shards))), _read_prints(a.out, days), days)
    json.dump(doc, open(os.path.join(a.out, "trades-sample.json"), "w"), indent=1)
    md = render(doc)
    open(os.path.join(a.out, "trades-sample.md"), "w").write(md)
    if a.append_to:
        rj = os.path.join(a.append_to, "report.json")
        if os.path.exists(rj):
            body = json.load(open(rj))
            body["trades_sample"] = {k: v for k, v in doc.items() if k != "rows"}
            json.dump(body, open(rj, "w"), indent=1, default=str)
        rm = os.path.join(a.append_to, "report.md")
        if os.path.exists(rm):
            with open(rm, "a") as f:
                f.write("\n" + md)
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
