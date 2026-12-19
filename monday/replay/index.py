"""out/index.json: the machine-readable index the dashboard reads (schema paperdesk.replay-index/1).

Written beside report.md on every run, from the same DayResults the report is built from, so the
two cannot disagree. Two rules make it useful rather than misleading:

- a day a book did not run is ABSENT, not zero: no entry for that book on that day;
- r_values carries the individual trade R values, because a histogram needs trades and not a
  daily sum.

Costs: pnl is net of commission per share and slippage per side, as the live config charges them,
so a book that trades more often is not flattered by a gross figure.
"""
import hashlib
import os
import subprocess
from datetime import datetime, timezone

from .missed import filled_any
from .missed import per_signal
from .report import by_year as RPT_BY_YEAR

SCHEMA = "paperdesk.replay-index/1"
# the rules file the seal hashes is a byte copy of this one (REPLAY-RUNBOOK step 2), so the commit
# whose copy hashes to the sealed sha256 is the commit the rules were sealed at
RULES_PATH = "monday/config.json"
BETWEEN_LIMIT = 40


class ProvenanceError(RuntimeError):
    """The tree that ran disagrees with the seal about where the rules were frozen."""


def _git(root, *args):
    # safe.directory: on the box the served tree is owned by another user than the one that runs the
    # replay, and git refuses such a tree as "dubious ownership" unless told it is this one. Read-only
    # commands only, and only for this root.
    out = subprocess.run(["git", "-c", "safe.directory=%s" % root, "-C", root] + list(args),
                         capture_output=True, check=True)
    return out.stdout


def _commit_for_rules(root, sha):
    """The newest commit whose monday/config.json hashes to the sealed sha256, or None."""
    if not sha:
        return None
    try:
        commits = _git(root, "log", "--format=%H", "--", RULES_PATH).decode().split()
    except Exception:
        return None
    for commit in commits:
        try:
            blob = _git(root, "show", "%s:%s" % (commit, RULES_PATH))
        except Exception:
            continue
        if hashlib.sha256(blob).hexdigest() == str(sha):
            return commit
    return None


def _tree_of(root, commit):
    if not commit:
        return None
    try:
        return _git(root, "rev-parse", "%s^{tree}" % commit).decode().strip()
    except Exception:
        return None


def provenance(meta, root=None):
    """Where the rules were sealed, where the run ran, and what lies between: from git, once.

    The sealed commit comes from the seal when the seal records one, and otherwise from the commit
    whose rules copy hashes to the sealed sha256 - the same fact, read from the record that owns
    it rather than from a second argument that could say something else. When both commits exist
    and the sealed one is not an ancestor of the run, the two disagree and this refuses: an index
    whose run does not descend from its seal is not a run of the sealed rules.
    """
    meta = dict(meta or {})
    root = root or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    run = dict(((meta.get("trees") or {}).get("replay")) or {})
    run.setdefault("commit", None)
    run.setdefault("tree", None)
    run.setdefault("dirty", None)
    if run["commit"] and not run["tree"]:
        run["tree"] = _tree_of(root, run["commit"])
    seal = meta.get("seal") or {}
    rules_sha = seal.get("rules_sha256") or meta.get("rules_sha")
    sealed_commit = seal.get("commit")
    source = "the seal file" if sealed_commit else None
    if not sealed_commit:
        sealed_commit = _commit_for_rules(root, rules_sha)
        if sealed_commit:
            source = "the commit whose %s hashes to the sealed sha256" % RULES_PATH
    sealed_tree = seal.get("tree") or _tree_of(root, sealed_commit)
    between, commits = None, []
    if sealed_commit and run["commit"]:
        try:
            between = int(_git(root, "rev-list", "--count",
                               "%s..%s" % (sealed_commit, run["commit"])).decode().strip())
        except Exception:
            between = None
        try:
            rows = _git(root, "log", "--format=%H%x09%s",
                        "%s..%s" % (sealed_commit, run["commit"])).decode().splitlines()
        except Exception:
            rows = []
        commits = [{"commit": r.split("\t")[0],
                    "subject": r.split("\t", 1)[1] if "\t" in r else ""}
                   for r in rows[:BETWEEN_LIMIT]]
        try:
            _git(root, "merge-base", "--is-ancestor", sealed_commit, run["commit"])
            answer = 0
        except subprocess.CalledProcessError as e:
            # exit 1 is git's answer "not an ancestor"; anything else (no repository, a commit it does
            # not hold, a tree it refuses) is git unable to answer, which is not a disagreement
            answer = e.returncode
        except Exception:
            answer = None
        if answer == 1:
            raise ProvenanceError(
                "the seal froze the rules at %s and this run is %s, which does not descend from it. "
                "An index from a tree that is not a descendant of the sealed one is not a run of the "
                "sealed rules. Nothing was written." % (sealed_commit, run["commit"]))
    return {"run": run, "sealed": {"commit": sealed_commit, "tree": sealed_tree,
                                   "rules_sha256": rules_sha, "source": source},
            "between": {"count": between, "commits": commits,
                        "truncated": bool(between is not None and between > len(commits))},
            "repository": root}

BOOK_LABELS = {
    "V0": "V0 the approved rules exactly, A exits",
    "V1": "V1 V0 plus stocks in play, top 20 by relative volume at 09:35",
    "V2": "V2 V0 with stop = k x ATR(14) on 5-minute bars",
    "V3": "V3 V0 with no target, hold to 15:50 with the same stop",
    "V4": "V4 all changes together, V1 + V2 + V3",
    "V5": "V5 V0 at a 5 bps entry offset, capped at 6 bps",
    "V6a": "V6a no target, floor at +1.30% then trailing 40% of the gain",
    "V6b": "V6b the same with the first floor at +0.65%",
}


def _book_rows(trades, entries):
    """{book: {day: {...}}} with a book absent on a day it neither traded nor attempted."""
    by = {}
    # D1 (the owner's decision of 15 December 2026, decision 34): one trade is one entry signal;
    # the day's P&L is the same sum either way
    for t in per_signal(trades):
        d = str(t.get("day"))
        b = t["book"]
        row = by.setdefault(b, {}).setdefault(d, {"pnl": 0.0, "trades": 0, "wins": 0, "r": 0.0,
                                                  "risk_sum": 0.0, "r_values": [], "entries": 0,
                                                  "filled": 0, "ambiguous": 0})
        row["pnl"] += float(t.get("pnl") or 0.0)
        row["trades"] += 1
        row["wins"] += 1 if float(t.get("pnl") or 0.0) > 0 else 0
        row["r"] += float(t.get("r") or 0.0)
        row["risk_sum"] += float(t.get("risk") or 0.0)
        row["r_values"].append(round(float(t.get("r") or 0.0), 4))
        row["ambiguous"] += 1 if t.get("ambiguous") else 0
    for e in entries:
        d = str(e.get("day"))
        b = e["book"]
        row = by.setdefault(b, {}).setdefault(d, {"pnl": 0.0, "trades": 0, "wins": 0, "r": 0.0,
                                                  "risk_sum": 0.0, "r_values": [], "entries": 0,
                                                  "filled": 0, "ambiguous": 0})
        row["entries"] += 1
        # N2 (M2, §9.1, §9.2): an entry that filled in any part, B's second half alone included, is filled
        row["filled"] += 1 if filled_any(e) else 0
    for b, days in by.items():
        for d, row in days.items():
            # MR8: the running equity adds the exact P&L; only the printed figure is rounded
            row["_pnl_exact"] = row["pnl"]
            row["pnl"] = round(row["pnl"], 2)
            row["r"] = round(row["r"], 4)
            row["risk_sum"] = round(row["risk_sum"], 2)
    return by


def _near_miss(decisions):
    rows = [d for d in decisions if d.get("kind") == "near_miss"]
    minute = [d for d in decisions if d.get("kind") == "near_miss_minute"]
    by_condition = {("c%d" % i): 0 for i in range(1, 8)}
    for d in rows:
        f = d.get("failed")
        if f in by_condition:
            by_condition[f] += 1
    total = sum(m.get("total") or 0 for m in minute) if minute else len(rows)
    scored = len([d for d in decisions if d.get("kind") == "near_miss_minute"])
    return {"six_of_seven": total, "by_condition": by_condition, "names_scored": scored,
            "top": [{"symbol": d.get("symbol"), "rank": d.get("rank"), "score": d.get("score"),
                     "failed": [d.get("failed")]} for d in rows[:10]]}


def _quality(decisions, meta):
    lat = [d for d in decisions if d.get("kind") == "latency" or d.get("event") == "latency"]
    p95 = max([float(d.get("p95_ms") or 0) for d in lat], default=None)
    warn = float(meta.get("latency_warn_ms") or 500.0)
    untrusted = sum(1 for d in lat if float(d.get("p95_ms") or 0) > warn)
    return {"p95_ms": p95, "warn_ms": warn, "minutes_untrusted": untrusted,
            "feed": meta.get("feed") or "sip", "chain_ok": meta.get("chain_ok")}


def build(results, bound_results=None, meta=None, start_equity=100000.0, declared=None,
          root=None):
    """declared: every book the run measured, including one that produced no trades.

    root: the repository the provenance is read from; the checkout that runs this, by default.
    """
    meta = dict(meta or {})
    measured = {t["book"] for r in results for t in r.trades} | {e["book"] for r in results for e in r.entries}
    books = sorted(set(declared) | measured) if declared else sorted(measured)
    trades = [dict(t, day=str(getattr(r, "day", None))) for r in results for t in r.trades]
    entries = [dict(e, day=str(getattr(r, "day", None))) for r in results for e in r.entries]
    rows = _book_rows(trades, entries)

    running = {b: float(start_equity) for b in books}
    idle = {"pnl": 0.0, "trades": 0, "wins": 0, "r": 0.0, "risk_sum": 0.0, "r_values": [],
            "entries": 0, "filled": 0, "ambiguous": 0}
    days = []
    for r in sorted(results, key=lambda x: str(getattr(x, "day", None))):
        d = str(getattr(r, "day", None))
        per = {}
        for b in books:
            row = rows.get(b, {}).get(d)
            # a declared book is in every session the run produced: a session it sat out of is a
            # row with pnl 0 and trades 0, not a missing row. A book that was never declared and
            # never traded has no row at all.
            if row is None and declared and b in set(declared):
                row = dict(idle)
            if row is not None:
                per[b] = dict(row)
                exact = per[b].pop("_pnl_exact", row["pnl"])
                running[b] = running.get(b, float(start_equity)) + exact
                per[b]["end_equity"] = round(running[b], 2)
        days.append({"day": d, "books": per,
                     "near_miss": _near_miss(getattr(r, "decisions", [])),
                     "quality": _quality(getattr(r, "decisions", []), meta)})
    days.sort(key=lambda x: x["day"])

    source = meta.get("data_source") or "unstated"
    doc = {
        "schema": SCHEMA,
        "start_equity": float(start_equity),
        "data_source": source,
        "synthetic": bool(meta.get("synthetic")) or source != "sip",
        "generated_at": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"),
        "books": [{"id": b, "label": BOOK_LABELS.get(b, b), "kind": "book",
                   "start_equity": float(start_equity)} for b in books],
        "days": days,
    }
    # A2B-49: the exits the tape could not price, beside the other coverage figures, so the gate and any
    # later comparison can see how much of the run the tape could not pay for. A count nobody prints is
    # not a report.
    _unres = [(str(getattr(r, "day", None)), int(getattr(r, "unresolved_exits", 0) or 0))
              for r in (results or [])]
    _unres_total = sum(n for _d, n in _unres)
    _exits = sum(len(getattr(r, "trades", ()) or ()) for r in (results or []))
    _early = [(str(getattr(r, "day", None)), int(getattr(r, "priced_from_earlier_minute", 0) or 0))
              for r in (results or [])]
    _early_total = sum(n for _d, n in _early)
    doc["priced_from_earlier_minute"] = {
        "total": _early_total, "by_day": {d: n for d, n in _early if n},
        "share_of_exits_pct": (_early_total / (_exits + _unres_total) * 100.0)
        if (_exits + _unres_total) else None}
    doc["unresolved_exits"] = {"total": _unres_total,
                               "by_day": {d: n for d, n in _unres if n},
                               "share_of_exits_pct": (_unres_total / (_exits + _unres_total) * 100.0)
                               if (_exits + _unres_total) else None}
    if meta.get("rules_sha"):
        doc["rules_sha256"] = meta["rules_sha"]
    # 4c: the sealed commit, the run commit, the commits between and the tree. An index that names
    # only the rules hash cannot say which code produced the number, and two trees can serve the
    # same rules.
    doc["provenance"] = provenance(meta, root=root)
    # the holdout boundary travels with the index, so a reader of the file can tell a development
    # index from one that has looked past the seal. A holdout that has been looked at is not a
    # holdout: the five-year number becomes a backtest of a decision already made with the answer.
    seal = meta.get("seal") or {}
    boundary = seal.get("holdout_start") or meta.get("holdout_start")
    # two facts, and they are different facts. `rules_frozen` is true from the moment the seal exists
    # and holds the same hash this run used: the rules cannot change any more. `unsealed` says the
    # holdout has been opened. `rules_final` is the historical name for "the holdout may be drawn" -
    # it is true only when both of those hold - and it keeps its current meaning because
    # validate_index and the portal branch on it; renaming it two hours before a five-year run would
    # move a gate to tidy a word.
    rules_frozen = (bool(seal.get("rules_sha256")) and bool(meta.get("rules_sha"))
                    and str(meta.get("rules_sha")) == str(seal.get("rules_sha256")))
    end = seal.get("holdout_end") or meta.get("holdout_end")
    # the seal block itself, the same values report.json carries as meta.seal, so the index holds
    # both copies the portal reads and they agree by construction (audit 2ba8799 row 1). The top-level
    # `holdout` stays the index's own holdout; an index written before this carries it alone and the
    # portal reads it. Nothing is written when the run had no seal.
    if seal:
        doc["meta"] = {"seal": dict(seal)}
    doc["holdout"] = {"start": str(boundary) if boundary else None,
                      # absent means open-ended; a window with an end is what lets the live page draw
                      # the sessions after it as the forward test rather than withholding them
                      "end": str(end) if end else None,
                      "rules_final": bool(meta.get("rules_final")),
                      "rules_frozen": rules_frozen,
                      "unsealed": bool(seal.get("unsealed")),
                      # a run that declared itself unbounded is not a result: it replayed whatever
                      # it was given, including the holdout, and nothing downstream may read it as one
                      "unbounded": bool(meta.get("holdout_unbounded"))}
    if meta.get("universe_label"):
        doc["universe"] = {"label": meta["universe_label"],
                           "survivor_bias": True}
    y = RPT_BY_YEAR(results, trades, books, start_equity)
    doc["years"] = [{"year": yr, "sessions": y["by_book"][books[0]][yr]["sessions"] if books else 0,
                     "books": {b: {"pnl": y["by_book"][b][yr]["pnl"],
                                   "pct": y["by_book"][b][yr]["pct"],
                                   "r": y["by_book"][b][yr]["r"],
                                   "trades": y["by_book"][b][yr]["trades"],
                                   "wins": y["by_book"][b][yr]["wins"]} for b in books}}
                    for yr in y["years"]] if y["years"] else []
    amb = sum(r.ambiguous for r in results)
    doc["ambiguous"] = {"policy": "stop_first", "trades": amb}
    if bound_results is not None:
        bt = [t for r in bound_results for t in r.trades]
        doc["ambiguous"]["target_first_pnl"] = round(sum(float(t.get("pnl") or 0) for t in bt), 2)
    return doc


def write(doc, out):
    import json
    import os
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "index.json")
    json.dump(doc, open(path, "w"), indent=1)
    return path
