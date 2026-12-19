"""What the tape costs under the current trigger and under "any condition". Read only.

The fetcher records quotes for the minutes that satisfy conditions 1-6 on bars alone (its §11.3
trigger). The candidate dump also holds minutes where only some conditions held, and those rows
carry a null ask because no quote was ever recorded for them. This measures what closing that gap
would cost, without changing the fetcher or fetching anything.

    python3 -m monday.replay.size_tape --store /var/lib/paper-trading/history --days 20

It prints, for the days it sampled, the qualifying name-minutes and the any-condition name-minutes,
the request counts the fetcher's own plan would produce for each, and the tape size at an assumed
bytes-per-recorded-minute. The last two are labelled assumptions, not measurements.
"""
import argparse
import json
import os
import sys

from monday.replay import bars as bars_mod
from monday.replay import candidates as cand
from monday.replay import signals as sig
from monday.replay import tape_fetcher as TF

BYTES_PER_MINUTE = 600      # one 10 s window of NBBO updates as JSON, an assumption to be replaced
                            # by the real tape's own bytes/minute once a day has been fetched


def any_condition_minutes(symbol, bars, history_rows, qqq_bars):
    """The minutes where at least one of conditions 1-6 holds on bars alone."""
    series = sig.Series(bars)
    base = cand.baseline_vector(history_rows, sig.FLAT_I + 1)
    out = []
    for i in range(0, min(len(bars), sig.FLAT_I + 1)):
        bv = base[i] if i < len(base) else None
        checks = sig.bar_checks(bars, i, series, bv, qqq_bars)
        if any(checks.values()):
            out.append(i)
    return out


def size_day(day, store, hist):
    day_bars = bars_mod.normalise_day(store.bars(day), day=day)
    qqq = day_bars.get("QQQ")
    cur_minutes = any_minutes = 0
    cur_windows = any_windows = 0
    cur_buckets, any_buckets = set(), set()
    for sym in sorted(s for s in day_bars if s != "QQQ"):
        bars = day_bars[sym]
        rows = hist.get(sym, [])
        cur = TF.qualifying_minutes(sym, bars, {sym: rows}, qqq)
        anyc = any_condition_minutes(sym, bars, rows, qqq)
        cur_minutes += len(cur)
        any_minutes += len(anyc)
        cur_windows += len(TF._windows(sorted(cur)))
        any_windows += len(TF._windows(sorted(anyc)))
        cur_buckets |= set(cur)
        any_buckets |= set(anyc)
    return {"day": day, "cur_minutes": cur_minutes, "any_minutes": any_minutes,
            "cur_calls": min(cur_windows, len(cur_buckets)),
            "any_calls": min(any_windows, len(any_buckets)),
            "cur_windows": cur_windows, "any_windows": any_windows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--days", type=int, default=20, help="how many sessions to sample")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    days = json.load(open(os.path.join(a.store, "days.json")))
    sample = days[-a.days:] if a.days else days
    from monday.replay.cli import Store
    store = Store(a.store)
    rows = []
    for day in sample:
        prior = [d for d in days if d < day][-20:]
        hist = {}
        for d in prior:
            for sym, bars in store.bars(d).items():
                hist.setdefault(sym, []).append((d, bars))
        rows.append(size_day(day, store, hist))
        print("%s  qualifying %5d  any %5d  calls %4d -> %4d"
              % (day, rows[-1]["cur_minutes"], rows[-1]["any_minutes"],
                 rows[-1]["cur_calls"], rows[-1]["any_calls"]))

    n = len(rows) or 1
    tot = {k: sum(r[k] for r in rows) for k in ("cur_minutes", "any_minutes", "cur_calls", "any_calls")}
    per_day = {k: tot[k] / n for k in tot}
    sessions = len(days)
    out = {
        "sessions_sampled": n, "sessions_in_store": sessions,
        "per_day": per_day,
        "projected_over_store": {k: v * sessions for k, v in per_day.items()},
        "ratio_any_over_qualifying": (per_day["any_minutes"] / per_day["cur_minutes"]
                                      if per_day["cur_minutes"] else None),
        "bytes_per_minute_assumed": BYTES_PER_MINUTE,
        "tape_gb_qualifying": per_day["cur_minutes"] * sessions * BYTES_PER_MINUTE / 1e9,
        "tape_gb_any": per_day["any_minutes"] * sessions * BYTES_PER_MINUTE / 1e9,
    }
    print(json.dumps(out, indent=1, sort_keys=True))
    if a.out:
        json.dump(out, open(a.out, "w"), indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
