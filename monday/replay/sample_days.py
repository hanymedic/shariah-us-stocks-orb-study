#!/usr/bin/env python3
"""The sample of real development sessions the pipeline is proved on before the full run.

The rule, stated once so it is reproducible rather than picked:

  1. one session per calendar QUARTER of the development window: the first session of the quarter
     that is at least 21 sessions into the window, so the 20-session history the ranking and
     condition 5 need exists (16 sessions over four years);
  2. every HALF DAY that falls in the development window, from session-overrides.json (a close
     before 16:00), because the flatten, the calendar and the early close are only exercised there;
  3. the first development session on which a SPLIT takes effect, from splits.json, because the
     restatement path is only exercised there (and one split day is enough: the code is the same);
  4. the gappy day, 2024-12-09, because 142 of its 190 symbols have a missing minute;
  5. the probe day, 2022-01-18, because it carries the names with no 09:30 bar (IT, ROP, WST, WAT)
     that crashed the first real probe.

Duplicates collapse, the result is sorted, and it is written as a JSON list that the coverage gate
reads with --days-file and the replay CLI with --days, so both cover exactly the same sessions.

    python3 -m monday.replay.sample_days --store /var/lib/paper-trading/history \
        --out /var/lib/paper-trading/coverage/sample-days.json
"""
import argparse
import json
import os
import sys

GAPPY_DAY = "2024-12-09"
PROBE_DAY = "2022-01-18"        # the day whose probe crashed on four symbols with no 09:30 bar
WARMUP = 20                 # sessions of history the ranking and condition 5 need


def quarters(dev):
    """The first session of each calendar quarter, at least WARMUP+1 sessions into the window."""
    out = []
    seen = set()
    for n, day in enumerate(dev):
        key = (str(day)[:4], (int(str(day)[5:7]) - 1) // 3)
        if key in seen or n < WARMUP:
            continue
        seen.add(key)
        out.append(str(day))
    return out


def half_days(store, dev):
    p = os.path.join(store, "session-overrides.json")
    if not os.path.exists(p):
        return []
    doc = json.load(open(p))
    out = []
    for day, v in (doc or {}).items():
        if str(day) not in set(dev):
            continue
        if isinstance(v, str) and ":" in v:
            hh = int(v.split(":")[0])
            if hh < 16:
                out.append(str(day))
        elif isinstance(v, int) and v < 389:
            out.append(str(day))
    return sorted(out)


def split_day(store, dev):
    p = os.path.join(store, "splits.json")
    if not os.path.exists(p):
        return []
    doc = json.load(open(p))
    dates = set()
    for rows in (doc or {}).values():
        for r in rows or []:
            d = (r.get("ex_date") if isinstance(r, dict) else (r[0] if r else None))
            if d:
                dates.add(str(d)[:10])
    for d in sorted(dates):
        for day in dev:
            if str(day) >= d:
                return [str(day)]
    return []


def choose(store):
    days = json.load(open(os.path.join(store, "days.json")))
    dev = [str(d) for d in days if "2021-12-13" <= str(d) < "2025-12-12"]
    picked = quarters(dev) + half_days(store, dev) + split_day(store, dev)
    for fixed in (GAPPY_DAY, PROBE_DAY):
        if fixed in dev:
            picked.append(fixed)
    return sorted(set(picked))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    days = choose(a.store)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump(days, open(a.out, "w"), indent=1)
    print("%d session(s) -> %s" % (len(days), a.out))
    print(", ".join(days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
