"""Counters read back out of the append-only log, never out of state.json.

Why this file exists
--------------------
state.json is written by the engine as it runs. The rejection counters in it are incremented in
memory and only become true if every path that logs a rejection also calls count_rej(). On
11 Dec 2026 one path did not: the 30-minute cooldown wrote its rejection to rejections.jsonl at
11:30:47 ET (NFLX) and never incremented the counter, so summary.json and the end-of-day report
both printed "30-minute cooldown: 0" while the log held the rejection. The log is the record of
what happened; the counter is a derived number. So every rejection number is derived here, from
the log, and nowhere else.

One rejections.jsonl record = one stock checked in one cycle whose signal was refused.
`failed` lists every condition that failed for that stock, so a record can count toward several
conditions and the condition counts sum to more than the number of rejected signals.
"""
import json
import os

# Fixed order so the artefact reads the same way every session, strongest filter first.
CONDITION_ORDER = (
    "c1", "c2", "c3", "c4", "c5", "c6", "c7",
    "max_positions", "no_reentry_after_stop", "cooldown_30m",
)

CONDITION_LABELS = {
    "c1": "1 breakout close",
    "c2": "2 above VWAP",
    "c3": "3 above EMA9",
    "c4": "4 green candle",
    "c5": "5 volume",
    "c6": "6 stronger than QQQ",
    "c7": "7 spread",
    "max_positions": "slots full",
    "no_reentry_after_stop": "no re-entry after a stop",
    "cooldown_30m": "30-minute cooldown",
}


def read_jsonl(log_dir, name):
    path = os.path.join(log_dir, name)
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                rows.append({"__unparsable__": line[:200]})
    return rows


def rejection_counts(log_dir, session_date=None):
    """Every rejection counter, derived from rejections.jsonl.

    session_date, when given, keeps only records whose ts_et starts with that date.
    """
    rows = read_jsonl(log_dir, "rejections.jsonl")
    if session_date:
        rows = [r for r in rows if str(r.get("ts_et") or "").startswith(session_date)]
    by_cond = {k: 0 for k in CONDITION_ORDER}
    checks = len(rows)
    rejected = 0
    silent = 0
    multi = 0
    unparsable = 0
    for r in rows:
        if "__unparsable__" in r:
            unparsable += 1
            continue
        failed = r.get("failed") or []
        if not failed:
            # a stock with no data or a full score is logged without a failed list: not a rejection
            silent += 1
            continue
        rejected += 1
        if len(failed) > 1:
            multi += 1
        for cond in failed:
            by_cond[cond] = by_cond.get(cond, 0) + 1
    ordered = {k: by_cond[k] for k in CONDITION_ORDER if k in by_cond}
    for k, v in by_cond.items():          # any condition not in CONDITION_ORDER, kept rather than dropped
        if k not in ordered:
            ordered[k] = v
    return {
        "source": "logs/rejections.jsonl",
        "signal_checks": checks,
        "signals_rejected": rejected,
        "checks_with_no_condition_failed": silent,
        "records_with_multiple_failures": multi,
        "unparsable_records": unparsable,
        "by_condition": dict(sorted(ordered.items(), key=lambda kv: -kv[1])),
        "condition_failures_total": sum(ordered.values()),
        "by_condition_in_rule_order": ordered,
    }


def reconcile(counts, state_counts):
    """Compare the log-derived counters with the counters the engine kept in state.json.

    Returns one row per condition so a disagreement is visible instead of silent. This is the
    check that would have caught the cooldown counter: log 1, state 0, delta 1.
    """
    state_counts = state_counts or {}
    keys = list(CONDITION_ORDER)
    for k in list(counts.get("by_condition") or {}) + list(state_counts):
        if k not in keys:
            keys.append(k)
    rows = []
    for k in keys:
        log_v = int((counts.get("by_condition") or {}).get(k, 0))
        st_v = int(state_counts.get(k, 0) or 0)
        rows.append({"condition": k, "label": CONDITION_LABELS.get(k, k),
                     "log": log_v, "state": st_v, "delta": log_v - st_v})
    return {
        "rows": rows,
        "log_total": int(counts.get("condition_failures_total") or 0),
        "state_total": int(sum(int(v or 0) for v in state_counts.values())),
        "agrees": all(r["delta"] == 0 for r in rows),
        "note": "state.json counters are the engine's in-memory tally; the log is the record. "
                "Where they disagree the log is used.",
    }


def chain_report(log_dir, verify_fn):
    """Head, record count and per-file coverage of the hash chain, from the verifier."""
    return verify_fn(log_dir)
