#!/usr/bin/env python3
"""Prove the chain fix: the old verifier passes on a tampered log, the new one does not.

The old verifier is reproduced here verbatim, exactly as it shipped in engine.py on 11 Dec 2026,
so the comparison is against the code that certified the session rather than against a description
of it. It is kept only for this proof and is not used by anything that runs.

Four cases, each on a throwaway copy of the session logs:
  baseline      nothing touched
  one byte      one character changed in the content of a record, stored hash left alone
  deleted line  one record removed from the middle of a file
  wrong head    head.json pointed at an older record instead of the newest one

Run: python3 harness/prove_chain.py [--log DIR] [--out DIR]
"""
import argparse
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
FILES = ("decisions.jsonl", "rejections.jsonl", "fills.jsonl", "shadow.jsonl",
         "system.jsonl", "equity.jsonl", "quotes.jsonl")


def load_engine():
    spec = importlib.util.spec_from_file_location("engine", os.path.join(SRC, "engine.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- the pre-fix verifier, verbatim
def verify_chain_old(log_dir):
    """Verbatim from engine.py before this fix. Walks pointers; never hashes anything."""
    def _head():
        try:
            with open(os.path.join(log_dir, "head.json")) as f:
                return json.load(f).get("head", "genesis")
        except Exception:
            return "genesis"

    head = _head()
    recs = {}
    for name in FILES:
        path = os.path.join(log_dir, name)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("hash"):
                    recs[r["hash"]] = r
    cur = head
    n = 0
    first = None
    while cur in recs:
        r = recs[cur]
        n += 1
        first = r
        cur = r.get("prev")
    return (cur == "genesis" or cur in ("", None)), n, first


# ---------------------------------------------------------------- tampering
def edit_one_byte(log_dir):
    """Change one character in the content of one record, leaving its stored hash untouched.

    The target is the META exit record in decisions.jsonl: its realised P&L, -64.67, becomes
    -64.07. One character, and the day reads $0.60 better than it was.
    """
    path = os.path.join(log_dir, "decisions.jsonl")
    lines = open(path).read().splitlines()
    for i, line in enumerate(lines):
        if '"symbol":"META"' in line and '"kind":"exit"' in line:
            before = line
            after = line.replace('"pnl":-64.67', '"pnl":-64.07', 1)
            if after == before:            # the record stores the pnl elsewhere: fall back to the reason
                after = line.replace("680.00", "680.09", 1)
            assert after != before, "no byte to change in the target record"
            lines[i] = after
            open(path, "w").write("\n".join(lines) + "\n")
            changed = sum(1 for a, b in zip(before, after) if a != b)
            return {"file": "decisions.jsonl", "line": i + 1, "bytes_changed": changed,
                    "field": "pnl" if '"pnl":-64.67' in before else "reason",
                    "was": before[:0] + ("-64.67" if '"pnl":-64.67' in before else "680.00"),
                    "now": "-64.07" if '"pnl":-64.67' in before else "680.09"}
    raise SystemExit("target record not found")


def delete_a_line(log_dir):
    path = os.path.join(log_dir, "decisions.jsonl")
    lines = open(path).read().splitlines()
    keep = [l for i, l in enumerate(lines) if i != len(lines) - 2]
    open(path, "w").write("\n".join(keep) + "\n")
    return {"file": "decisions.jsonl", "line": len(lines) - 1,
            "removed": json.loads(lines[len(lines) - 2]).get("kind") or "record"}


def wrong_head(log_dir):
    """Point head.json at an older record: what a truncated tail or a stale backup looks like."""
    path = os.path.join(log_dir, "head.json")
    head = json.load(open(path))
    rows = [json.loads(l) for l in open(os.path.join(log_dir, "equity.jsonl")) if l.strip()]
    older = rows[-2]["hash"]
    json.dump({"head": older, "at": rows[-2].get("ts_et"), "file": "equity.jsonl"}, open(path, "w"))
    return {"file": "head.json", "was": head.get("head"), "now": older}


# ---------------------------------------------------------------- run
def fresh_copy(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst


def run_case(engine, name, mutate, log_dir, out_dir):
    work = fresh_copy(log_dir, os.path.join(tempfile.mkdtemp(prefix="chainproof-"), "log"))
    detail = mutate(work) if mutate else None
    old_ok, old_n, _ = verify_chain_old(work)
    rep = engine.verify_report(work)
    row = {"case": name, "tamper": detail,
           "old_verifier": {"ok": bool(old_ok), "records": old_n},
           "new_verifier": {"ok": bool(rep["ok"]), "head": rep["head"],
                            "head_chain": rep["records_in_head_chain"],
                            "total_records": rep["total_records"],
                            "error": rep["error"]},
           "old_caught_it": (not old_ok), "new_caught_it": (not rep["ok"])}
    shutil.rmtree(os.path.dirname(work), ignore_errors=True)
    return row


def main():
    ap = argparse.ArgumentParser()
    default = os.path.join(SRC, "log") if os.path.isdir(os.path.join(SRC, "log")) else os.path.join(os.path.dirname(SRC), "logs")
    ap.add_argument("--log", default=default)
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    engine = load_engine()

    rows = [
        run_case(engine, "baseline (untouched log)", None, a.log, a.out),
        run_case(engine, "one byte changed in a record", edit_one_byte, a.log, a.out),
        run_case(engine, "one record deleted from the middle", delete_a_line, a.log, a.out),
        run_case(engine, "head.json pointed at an older record", wrong_head, a.log, a.out),
    ]

    print("chain verification, old against new")
    print("%-38s %-18s %-18s %s" % ("case", "old verifier", "new verifier", "who caught it"))
    print("-" * 96)
    for r in rows:
        o = "VERIFIED ok=%d" % r["old_verifier"]["records"] if r["old_verifier"]["ok"] else "FAILED"
        n = "VERIFIED %d" % r["new_verifier"]["head_chain"] if r["new_verifier"]["ok"] else "FAILED"
        who = ("new only" if r["new_caught_it"] and not r["old_caught_it"]
               else ("both" if r["new_caught_it"] else "neither"))
        print("%-38s %-18s %-18s %s" % (r["case"], o, n, who))
        if r["new_verifier"]["error"]:
            print("    new: %s" % r["new_verifier"]["error"])
        if r["tamper"]:
            print("    tamper: %s" % json.dumps(r["tamper"]))

    json.dump(rows, open(os.path.join(a.out, "chain_proof.json"), "w"), indent=1)

    bad = [r for r in rows if r["case"] != "baseline (untouched log)" and not r["new_caught_it"]]
    missed = [r for r in rows if r["case"] != "baseline (untouched log)" and not r["old_caught_it"]]
    print()
    print("new verifier caught every tampered case: %s" % (not bad))
    print("old verifier missed: %d of %d" % (len(missed), len(rows) - 1))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
