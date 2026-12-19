"""Every name-day that could not be evaluated, with its reason (§11.3, item 3).

A replay that silently drops a name-day is a replay whose denominator nobody can check. Two
different things hide in that drop, and the report counts them apart:

    missing data    the store could not answer for that name on that day: no bars at all, or too
                    few sessions of its own history to rank it
    rule exclusion  the data was there and the rule kept the name out: outside the tradable 100, or
                    no ATR to size a stop from

Both are written, one row per name-day, to data_gap.jsonl, and both are counted in the report. A
count without the rows cannot be audited; the rows without a count are not a report.
"""
import json

MISSING_DATA = ("no_bars", "insufficient_history", "no_opening_range")
RULE_EXCLUSION = ("outside_the_tradable_100", "no_atr")

REASONS = {
    "no_bars": "the store has no bars for this name on this session",
    "insufficient_history": "fewer sessions of its own history than the ranking needs",
    "outside_the_tradable_100": "ranked below the top 100 by relative volume",
    "no_atr": "in the tradable set but no usable ATR at the prior close, so no stop and no size",
}

# the opening range of §4 is the 09:30-09:34 bars: a name with none of them cannot be evaluated
# that day, and §13.5 names that case explicitly
ORH_LAST_I = 4


def rows_for_day(day, day_bars, rank, atr, lookback=None):
    """One row per name-day that could not be evaluated, and nothing for the ones that could."""
    rank = rank or {}
    values = rank.get("values") or {}
    tradable = rank.get("tradable")
    seen = rank.get("sessions_seen") or {}
    atr = atr or {}
    bars = day_bars or {}
    rows = []
    for sym in sorted(set(bars) | set(values) | set(tradable or ())):
        has_bars = bool(bars.get(sym))
        if not has_bars:
            # the day-level case has no minute in which the name could have been judged, and the row
            # says so with minute null rather than inventing one
            rows.append({"day": str(day), "symbol": sym, "reason": "no_bars", "minute": None})
            continue
        # only a name with NO candle at all in 09:30-09:34 has no range: a missing minute is an
        # absence, not a gap (§2, CL-5), so four of the five still gives a range and the name trades.
        # §2's "a name never disappears without a log line" is a logging rule, not an exclusion rule:
        # it says if a name is not evaluated, write why. It does not say partial data excludes.
        if not any(b is not None for b in (bars.get(sym) or [])[:ORH_LAST_I + 1]):
            rows.append({"day": str(day), "symbol": sym, "reason": "no_opening_range",
                         "minute": ORH_LAST_I})
            continue
        # a name short of the ranking's lookback is short of history, not ranked out: the warm-up at
        # the start of a run and a genuine new listing are the same fact about the store, and calling
        # them "outside the top 100" would report the rule as the cause of a thin tape
        have = int(seen.get(sym) or 0)
        if lookback and have < int(lookback):
            rows.append({"day": str(day), "symbol": sym, "reason": "insufficient_history",
                         "minute": None, "sessions_seen": have, "sessions_needed": int(lookback)})
            continue
        if sym not in values:
            rows.append({"day": str(day), "symbol": sym, "reason": "insufficient_history",
                         "minute": None, "sessions_seen": have, "sessions_needed": lookback})
            continue
        if tradable is not None and sym not in tradable:
            rows.append({"day": str(day), "symbol": sym, "reason": "outside_the_tradable_100",
                         "minute": None})
            continue
        if sym not in atr:
            rows.append({"day": str(day), "symbol": sym, "reason": "no_atr", "minute": None})
    return rows


def counts(rows):
    """The counts the report prints: by reason, and split into missing data and rule exclusion."""
    by_reason = {}
    for r in rows:
        by_reason[r["reason"]] = by_reason.get(r["reason"], 0) + 1
    missing = sum(n for why, n in by_reason.items() if why in MISSING_DATA)
    excluded = sum(n for why, n in by_reason.items() if why in RULE_EXCLUSION)
    unknown = sum(n for why, n in by_reason.items()
                  if why not in MISSING_DATA and why not in RULE_EXCLUSION)
    by_day = {}
    for r in rows:
        if r.get("day") is not None:
            d = by_day.setdefault(str(r["day"]), {})
            d[r["reason"]] = d.get(r["reason"], 0) + 1
    return {"rows": len(rows), "by_reason": by_reason, "missing_data": missing,
            "rule_excluded": excluded, "unclassified": unknown,
            "reasons": {k: REASONS.get(k, "") for k in sorted(by_reason)},
            # MR9: per session, so a report of one side of the holdout boundary counts its own
            "by_day": {d: by_day[d] for d in sorted(by_day)}}


def counts_for_days(block, days):
    """`counts` restricted to `days`, rebuilt from a counts block's own per-session record.

    MR9 (§11.9): the development and holdout reports are never pooled, so each counts the name-days
    of its own sessions. A block without the per-session record (an older run) is returned as it is.
    """
    if not isinstance(block, dict) or "by_day" not in block or block.get("error"):
        return block
    keep = {str(d) for d in days}
    rows = [{"day": d, "reason": why} for d, per in (block.get("by_day") or {}).items() if d in keep
            for why, n in per.items() for _ in range(int(n))]
    out = dict(block)
    out.update(counts(rows))
    return out


def write(rows, path):
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    return path
