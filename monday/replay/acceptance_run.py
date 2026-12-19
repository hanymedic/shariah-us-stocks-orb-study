"""The replay side's items, merged into the live builder's one acceptance file.

Their runner (monday/acceptance.py) declares the replay items as "not run, owned by the replay
builder" and cannot be edited from here, so this runs them and writes the result into the same
acceptance.json in the same schema, then re-renders the same acceptance.md with their own writer.
No file of theirs is touched.

    python3 -m monday.replay.acceptance_run --out acceptance.json --report acceptance.md
    python3 -m monday.replay.acceptance_run --only 23,15e,15f          # one part at a time

A part that cannot run in this sandbox is written as "not run" with the reason, never as a pass.
"""

import argparse
import json
import os
import sys
import time

from monday import acceptance as A
from monday.replay import acceptance_items as R


def my_items():
    return R.items(A.item, pytest_item=A.pytest_item)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(A.ROOT, "acceptance.json"))
    ap.add_argument("--report", default=None)
    ap.add_argument("--only", default="", help="comma-separated item ids of the replay side")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)

    chosen = my_items()
    if args.list:
        for it in chosen:
            print("%-14s %-8s %s" % (it["id"], it["kind"], it["name"]))
        return 0
    wanted = [s for s in args.only.split(",") if s]
    if wanted:
        chosen = [it for it in chosen if it["id"] in wanted]
        missing = sorted(set(wanted) - {it["id"] for it in chosen})
        if missing:
            ap.error("unknown replay item(s): %s" % ", ".join(missing))

    doc = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "python": sys.version.split()[0], "root": A.ROOT, "items": {}}
    if os.path.exists(args.out):
        try:
            doc = json.load(open(args.out))
            doc.setdefault("items", {})
            doc["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        except Exception:
            pass
    for it in chosen:
        res = A.run_one(it)
        doc["items"][it["id"]] = res
        print("%-14s %-8s %s" % (it["id"], res["status"], res.get("evidence") or ""))
    doc["summary"] = {"pass": sum(1 for r in doc["items"].values() if r["status"] == "pass"),
                      "fail": sum(1 for r in doc["items"].values() if r["status"] == "fail"),
                      "not_run": sum(1 for r in doc["items"].values() if r["status"] == "not run"),
                      "total": len(doc["items"])}
    doc["verdict"] = ("all automated checks pass"
                      if doc["summary"]["fail"] == 0 and doc["summary"]["pass"] else
                      ("%d failing" % doc["summary"]["fail"] if doc["summary"]["fail"]
                       else "incomplete"))
    with open(args.out, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    if args.report:
        A.write_report(doc, args.report)
    print(json.dumps(doc["summary"]), doc["verdict"])
    return 0 if doc["summary"]["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
