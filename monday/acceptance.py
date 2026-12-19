#!/usr/bin/env python3
"""The acceptance runner: every item that can be checked by a command, one line each, one result file.

It runs each item as its own subprocess, so a slow item never eats another item's window, and it
merges into one JSON file (plus a Markdown table) so the verdict is a file rather than a set of
messages. Items that cannot run here say so with the reason instead of passing silently.

    python3 -m monday.acceptance --list
    python3 -m monday.acceptance --out acceptance.json --only fast,scenarios,contract
    python3 -m monday.acceptance --out acceptance.json --only day-sim-1
    python3 -m monday.acceptance --out acceptance.json --report acceptance.md
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
V06_TESTS = os.environ.get("V06_TESTS", "")


def item(item_id, name, kind, cmd, cwd=None, expect=None, note=None, timeout=600):
    return {"id": item_id, "name": name, "kind": kind, "cmd": cmd, "cwd": cwd or ROOT,
            "expect": expect, "note": note, "timeout": timeout}


def pytest_item(item_id, name, path, expect_pass=None, note=None):
    return item(item_id, name, "pytest", [sys.executable, "-m", "pytest", "-q", path],
                expect={"min_passed": expect_pass} if expect_pass else None, note=note)


def items():
    out = [
        item("fast", "The fast suite (every test under tests/)", "pytest",
             [sys.executable, "-m", "pytest", "-q"],
             expect={"min_passed": 200},
             note="pytest.ini sets testpaths = tests, so the earlier engine's day simulation under "
                  "legacy/tests is not collected: the --ignore that used to exclude it from tests/ went "
                  "with the legacy move"),
        item("scenarios", "The 20 replay scenarios of the earlier engine", "script",
             [sys.executable, "harness/run_all.py"], cwd=os.path.join(ROOT, "legacy", "engine"),
             expect={"contains": "20/20 scenarios pass"}),
    ]
    seeds = sorted({int(x) for x in (os.environ.get("DAY_SIM_SEEDS", "1,2,3,5,8,13").split(",")) if x.strip()})
    for seed in seeds:
        out.append(item("day-sim-%d" % seed, "The earlier engine's whole-day simulation, seed %d" % seed,
                        "pytest", [sys.executable, "-m", "pytest", "-q", "tests/test_day_simulation.py",
                                   "-k", "seed%d" % seed],
                        cwd=os.path.join(ROOT, "legacy"),
                        expect={"min_passed": 10, "zero_failed": True},
                        note="drives legacy/engine, not monday/. It is kept because the earlier engine is "
                             "still shipped and the recorded sessions still verify with it; it is not the "
                             "Monday gate. Run one seed per invocation: the whole file in one process "
                             "outruns a command window"))
    out.append(item("day-sim-forced", "The earlier engine's whole-day simulation, forced daily-stop day",
                    "pytest", [sys.executable, "-m", "pytest", "-q", "tests/test_day_simulation.py",
                               "-k", "forced_daily_stop"], cwd=os.path.join(ROOT, "legacy"),
                    expect={"min_passed": 1, "zero_failed": True},
                    note="drives legacy/engine, not monday/: not the Monday gate"))
    # the gate: the test file that walks MondayEngine through one whole session, pre-open to
    # confirmation, on a scripted market. This item runs that file and records its verdict. The day
    # itself lives in tests/test_monday_scripted_day.py; the item does not drive one.
    out.append(item("scripted-day", "The scripted day (runs tests/test_monday_scripted_day.py)",
                    "pytest", [sys.executable, "-m", "pytest", "-q", "tests/test_monday_scripted_day.py"],
                    expect={"min_passed": 3, "zero_failed": True}, timeout=600,
                    note="isolates and records the day the test file drives; it does not drive one. Six "
                         "assertions: no bar before its minute ends, the baseline covers the pool or the "
                         "session is refused, nothing left open after the flatten, a partial fill ends "
                         "with an OCO stop, a rebuild at 12:00 restores the legs and the stop, and the "
                         "code executing the day is monday/'s"))
    # the acceptance items with an automated check, each mapped to the tests that carry them
    checks = [
        ("3-15c", "Item 3 and 15c: limit offset, ceil and the tick under $33.33",
         ["tests/test_monday_quotes.py", "-k", "limit_rounds or morning_log"], 1),
        ("4", "Item 4: the 10 s window from acceptance, capped at the minute",
         ["tests/test_monday_entrywindow.py"], 5),
        ("5", "Item 5: partial fill at 10 s, remainder cancelled, OCO for the filled quantity",
         ["tests/test_monday_accounts.py", "-k", "partial"], 1),
        ("6", "Item 6: the missed book opens at the first ask after the cancel",
         ["tests/test_monday_books.py", "-k", "missed"], 1),
        ("7", "Item 7: B with an odd quantity and with one share",
         ["tests/test_monday_accounts.py", "-k", "single_share or odd"], 1),
        ("8", "Item 8: a stop rejected with 422 sold at once and logged with its prices",
         ["tests/test_monday_accounts.py", "-k", "422"], 1),
        ("9", "Item 9: the daily stop in one account only",
         ["tests/test_monday_accounts.py", "-k", "daily_stop"], 2),
        ("10", "Item 10: the 15:50 close and the 15:52 zero check",
         ["tests/test_monday_engine.py", "-k", "close"], 1),
        ("11-12", "Items 11 and 12: a stream drop over two minutes, a halt and a resume",
         ["tests/test_monday_safety.py"], 5),
        ("13", "Item 13: the guards, including the 5 s stale quote",
         ["tests/test_monday_instrumentation.py"], 5),
        ("14", "Item 14: the virtual books, the trade-triggered stop and the V6 floors",
         ["tests/test_monday_books.py"], 15),
        ("15", "Item 15: the chain verifies with per-file counts",
         ["tests/test_monday_chain.py"], 5),
        ("15a", "Item 15a: latency over entry-window minutes only, and the 07:00 check",
         ["tests/test_monday_latency.py"], 3),
        ("15b", "Item 15b: the four entry stage times",
         ["tests/test_monday_quotes.py", "-k", "stage"], 1),
        ("15d", "Item 15d: on-demand quotes, subscribe and drop",
         ["tests/test_monday_quotes.py", "-k", "interest or stream or snapshot"], 2),
        ("feed", "The feed gate: SIP requested, refusal instead of a silent fallback",
         ["tests/test_monday_feed.py"], 5),
        # each of the five behaviours the owner named as a gate gets its own id, so a failure names the
        # thing that failed instead of disappearing inside one line that runs the whole suite
        ("splits", "Gate: the split rule - condition 5 cannot pass because of a split alone",
         ["tests/test_monday_splits.py"], 3),
        ("data_gap", "Gate: a name-day that could not be evaluated is written with name, minute and reason",
         ["tests/test_monday_conditions.py", "-k", "data_gap or opening_range or bad_bar"], 2),
        ("costs", "Gate: costs on both sides of every execution",
         ["tests/test_monday_books.py", "-k", "costs_are_charged_on_both_sides"], 1),
        ("decision_quote", "Gate: the decision quote at candle close plus the declared latency",
         ["tests/test_monday_conditions.py", "-k", "decision_quote or old_quote_at_the_decision"], 2),
        ("ledger_gap", "Gate: the live ledger gets the minute bar's open, low and high; a gap fills at the open",
         ["tests/test_monday_conditions.py", "-k", "gap_fills_at_the_open_in_the_live or ledger_stop_never"], 2),
        ("c6_open", "Gate: a late open is exact and condition 6 is judged on it, for a name and for QQQ",
         ["tests/test_monday_conditions.py", "-k", "late_open or cancel_the_session or missing_0930_candle"], 3),
        ("no_price", "Gate: a name with no trade and no bars has no price (None, never 0); a ledger stop never fills above its level",
         ["tests/test_monday_conditions.py", "-k", "no_trade_and_no_bars or ledger_stop_never"], 2),
        ("bar_timestamps", "Gate: bars read by their own timestamp, never by list position (CL-5)",
         ["tests/test_monday_conditions.py", "-k", "0930_candle or snapshot_reports_the_0930"], 2),
        ("session_hours", "Gate: the flatten follows the exchange calendar; a failed calendar refuses the session",
         ["tests/test_monday_engine.py", "-k", "exchange_calendar or calendar_read_refuses or "
                                               "flat_and_confirm or quiet_feed_after_the_close"], 4),
        ("atr_buckets", "Gate: sparse finished five-minute buckets kept, the in-progress one excluded, ATR on the 5-minute series",
         ["tests/test_monday_atr_calibration.py", "-k", "sparse_finished_bucket or never_includes_the_decision_day or "
                                                       "five_minute_atr_not_the_one_minute"], 3),
        ("v2_k", "Gate: V2's k calibrated on the 100 tradable names, not on every name with an ATR",
         ["tests/test_monday_atr_calibration.py", "-k", "tradable_names_only"], 1),
        ("fill_prices", "Gate: the stop at bid/level/open and never above its level; the target at the target",
         ["tests/test_monday_books.py", "tests/test_monday_trigger_model.py", "-k",
          "stop_never_fills_above or target_fills_at_its_own_price or no_quote_at_all_fills_at_the_level"], 3),
    ]
    for item_id, name, argv, n in checks:
        out.append(item(item_id, name, "pytest",
                        [sys.executable, "-m", "pytest", "-q"] + list(argv),
                        expect={"min_passed": n}, timeout=300))
    if V06_TESTS and os.path.isdir(V06_TESTS):
        out.append(item("16-18-contract", "Items 16-18: the blind-replay contract (v06 reference checks)",
                        "pytest", [sys.executable, "-m", "pytest", "-q", "test_blind_replay_contract.py"],
                        cwd=V06_TESTS, expect={"min_passed": 4},
                        note="the reference checks proven against toy engines; our replay is wrapped separately"))
    else:
        out.append({"id": "16-18-contract", "name": "Items 16-18: the blind-replay contract",
                    "kind": "not-run", "cmd": None, "cwd": None, "expect": None,
                    "note": "V06_TESTS is not set to the v06 tests directory, so the reference checks "
                            "did not run here. Set V06_TESTS=/path/to/v06/paper-trading-orb/tests."})
    for extra in (
            ("15e", "Item 15e: ambiguous replay minutes and the target-first bound", "replay builder"),
            ("15f", "Item 15f: mean dollars at risk per book", "replay builder"),
            ("23", "Item 23: books entering on the §6 limit against the ask path", "replay builder"),
            ("1-16-17", "Items 1, 16 and 17: the 20 scenarios ported, run_day, and the two contract "
                        "tests shipped in our tree", "replay builder"),
            ("19", "Item 19: the holdout sealed by the frozen rules' sha256", "replay builder"),
            ("22", "Item 22: the per-group decision rule for the missed book", "replay builder"),
            ("vps", "15a live: a real 07:00 run on the VPS with the SIP stream", "needs the VPS"),
            ("relay", "Item 11 delivery: a mail or chat relay", "deployment, pending the watcher")):
        out.append({"id": extra[0], "name": extra[1], "kind": "not-run", "cmd": None, "cwd": None,
                    "expect": None, "note": "owned by the %s" % extra[2]})
    return out


def parse(output):
    """Pull the numbers out of pytest or the scenario runner."""
    res = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "deselected": 0}
    m = re.search(r"(\d+) passed", output)
    if m:
        res["passed"] = int(m.group(1))
    for key in ("failed", "error", "errors", "skipped", "deselected"):
        m = re.search(r"(\d+) %s" % key, output)
        if m:
            res["errors" if key in ("error", "errors") else key] = int(m.group(1))
    m = re.search(r"(\d+)/(\d+) scenarios pass", output)
    if m:
        res["scenarios"] = "%s/%s" % (m.group(1), m.group(2))
    return res


def judge(it, code, out, counts):
    exp = it.get("expect") or {}
    problems = []
    if code != 0:
        problems.append("exit %d" % code)
    if "contains" in exp and exp["contains"] not in out:
        problems.append("missing %r in the output" % exp["contains"])
    if "min_passed" in exp and counts.get("passed", 0) < exp["min_passed"]:
        problems.append("%d passed, expected at least %d" % (counts.get("passed", 0), exp["min_passed"]))
    if exp.get("zero_failed") and (counts.get("failed") or counts.get("errors")):
        problems.append("%d failed" % (counts.get("failed") or counts.get("errors")))
    return ("pass" if not problems else "fail"), problems


def current_tree(root=None):
    """The identity of the tree this invocation runs on: commit, tree sha, and the uncommitted state.

    GR-26: every result carries it, and a result whose identity is not this one is not counted. The
    key is the tree sha plus a hash of the uncommitted diff and the untracked names, because two
    dirty checkouts of one commit are two trees. None when git cannot say, and then no earlier result
    can be shown to be from this tree.
    """
    import hashlib
    root = root or ROOT
    try:
        def git(*args):
            return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True,
                                  check=True).stdout
        commit = git("rev-parse", "HEAD").strip()
        tree = git("rev-parse", "HEAD^{tree}").strip()
        status = git("status", "--porcelain")
        diff = git("diff", "HEAD", "--binary") if status.strip() else ""
        dirty = len(status.splitlines()) if status.strip() else 0
        key = tree if not dirty else "%s+%s" % (tree, hashlib.sha256(
            (status + "\0" + diff).encode("utf-8", "replace")).hexdigest()[:16])
        return {"commit": commit, "tree": tree, "dirty": dirty, "key": key}
    except Exception:                       # noqa: BLE001 - no git is no identity, never a guess
        return {"commit": None, "tree": None, "dirty": None, "key": None}


def run_one(it):
    started = time.time()
    if it["kind"] == "not-run":
        return dict(it, status="not run", seconds=0.0, counts={}, evidence=it.get("note"), problems=[])
    try:
        proc = subprocess.run(it["cmd"], cwd=it["cwd"], capture_output=True, text=True,
                              timeout=it.get("timeout", 600))
    except subprocess.TimeoutExpired as e:
        # GR-26: a timeout fails this item; it does not end the run and lose every other result
        out = ((e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes)
               else (e.stdout or ""))
        tail = [l for l in out.strip().splitlines() if l.strip()][-3:]
        return dict(it, status="fail", seconds=round(time.time() - started, 1), counts=parse(out),
                    evidence=" | ".join(tail) or "timed out",
                    problems=["timeout after %s s" % it.get("timeout", 600)])
    out = (proc.stdout or "") + (proc.stderr or "")
    counts = parse(out)
    status, problems = judge(it, proc.returncode, out, counts)
    tail = [l for l in out.strip().splitlines() if l.strip()][-3:]
    return dict(it, status=status, seconds=round(time.time() - started, 1), counts=counts,
                evidence=" | ".join(tail), problems=problems)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "acceptance.json"))
    ap.add_argument("--only", default="", help="comma-separated item ids")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--report", default=None, help="also write a Markdown table here")
    args = ap.parse_args(argv)
    all_items = items()
    if args.list:
        for it in all_items:
            print("%-14s %-8s %s" % (it["id"], it["kind"], it["name"]))
        return 0
    wanted = [s for s in args.only.split(",") if s]
    # A2B-54: a selector that matches nothing used to run no item, count the results already in the
    # file, print a pass and return 0. An unmatched selector is a mistake in the invocation, not a
    # passing acceptance run, and it says so instead of borrowing an earlier pass.
    known = {it["id"] for it in all_items}
    unknown = [s for s in wanted if s not in known]
    if unknown:
        print("no such item: %s (known ids: %s)"
              % (", ".join(unknown), ", ".join(sorted(known))), file=sys.stderr)
        return 2
    chosen = [it for it in all_items if not wanted or it["id"] in wanted]
    tree = current_tree()
    doc = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "python": sys.version.split()[0], "root": ROOT, "items": {}}
    if os.path.exists(args.out):
        try:
            doc = json.load(open(args.out))
            doc.setdefault("items", {})
            doc["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        except Exception:
            pass
    # GR-26: a result counts only on the tree it ran on. An earlier result from another tree (or one
    # that recorded none) is moved out of `items` into `excluded_other_tree`, with its tree, so the
    # summary and the verdict are over this tree's results and the file still says what was dropped.
    doc["tree"] = tree
    excluded = {}
    for item_id, r in list(doc["items"].items()):
        key = ((r or {}).get("tree") or {}).get("key")
        if tree.get("key") is None or key != tree.get("key"):
            excluded[item_id] = {"status": (r or {}).get("status"), "tree": (r or {}).get("tree"),
                                 "name": (r or {}).get("name")}
            doc["items"].pop(item_id)
    doc["excluded_other_tree"] = excluded
    for it in chosen:
        res = run_one(it)
        res["tree"] = tree
        doc["items"][it["id"]] = res
        doc["excluded_other_tree"].pop(it["id"], None)
        print("%-14s %-8s %s" % (it["id"], res["status"], res.get("evidence") or ""))
    doc["summary"] = {"pass": sum(1 for r in doc["items"].values() if r["status"] == "pass"),
                      "fail": sum(1 for r in doc["items"].values() if r["status"] == "fail"),
                      "not_run": sum(1 for r in doc["items"].values() if r["status"] == "not run"),
                      "total": len(doc["items"])}
    # A2B-54: the verdict says what this run measured. The counts are over every result in the file,
    # which is cumulative, so a subset run used to print "all automated checks pass" over one item and a
    # file that a later reader takes for a full acceptance run.
    ran = [it["id"] for it in chosen]
    doc["selection"] = {"only": wanted, "ran": ran, "of_total": len(all_items),
                        "complete": sorted(ran) == sorted(known),
                        "not_run_here": sorted(known - set(ran))}
    missing = sorted(known - set(doc["items"]))
    if doc["summary"]["fail"]:
        doc["verdict"] = "%d failing" % doc["summary"]["fail"]
    elif not doc["selection"]["complete"]:
        doc["verdict"] = ("partial: %d of %d items ran in this invocation (%s); %d of %d items have a "
                          "result in this file"
                          % (len(ran), len(all_items), ", ".join(ran), doc["summary"]["total"],
                             len(all_items)))
    elif missing:
        doc["verdict"] = ("incomplete: %d of %d items have no result (%s)"
                          % (len(missing), len(all_items), ", ".join(missing[:6])))
    elif doc["summary"]["pass"]:
        doc["verdict"] = "all automated checks pass"
    else:
        doc["verdict"] = "incomplete"
    if doc["excluded_other_tree"]:
        doc["verdict"] += ("; %d earlier result(s) from another tree not counted (%s)"
                           % (len(doc["excluded_other_tree"]),
                              ", ".join(sorted(doc["excluded_other_tree"]))))
    with open(args.out, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    if args.report:
        write_report(doc, args.report)
    print(json.dumps(doc["summary"]), doc["verdict"])
    return 0 if doc["summary"]["fail"] == 0 else 1


def write_report(doc, path):
    tree = doc.get("tree") or {}
    lines = ["# Acceptance, %s" % doc["generated_at"], "",
             "Verdict: **%s**  (%s)" % (doc["verdict"], json.dumps(doc["summary"])), "",
             "Tree: %s (commit %s, %s uncommitted file(s)). Only results from this tree are counted."
             % (tree.get("key"), tree.get("commit"), tree.get("dirty")), "",
             "| # | Item | Status | Number behind it |", "|---|---|---|---|"]
    for item_id, r in sorted(doc["items"].items()):
        counts = r.get("counts") or {}
        num = ", ".join("%s %s" % (k, v) for k, v in counts.items() if v) or (r.get("evidence") or "")
        lines.append("| %s | %s | %s | %s |" % (item_id, r["name"], r["status"], str(num)[:160]))
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
