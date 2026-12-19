#!/usr/bin/env python3
"""Run every replay scenario. This is the gate: a new or changed path passes here before it goes live.

Exit code 0 means every scenario passed and every log it produced verified. Anything else means do
not ship the change.

    python3 harness/run_all.py            # all scenarios
    python3 harness/run_all.py -q         # failures only
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, SRC)

import replay          # noqa: E402
import scenarios       # noqa: E402


def main(argv):
    quiet = "-q" in argv
    engine = replay.load_engine()
    order = ["flatten_1550", "partial_fill_settlement", "cancel_then_sell",
             "quote_validity_gate", "quote_validity_gate_fires", "entry_7_of_7", "rejection_6_of_7"]
    order += [k for k in sorted(scenarios.SCENARIOS) if k not in order]
    rows = []
    for name in order:
        scen, checks = scenarios.SCENARIOS[name]
        art = replay.run_case(name, scen, engine=engine)
        res = replay.run_checks(art, checks)
        if art.error:
            res.append({"check": "engine ran without raising", "ok": False, "detail": art.error})
        chain_ok = art.chain["ok"]
        ok = all(r["ok"] for r in res) and chain_ok
        rows.append({"scenario": name, "ok": ok, "checks": res,
                     "chain": {"ok": chain_ok, "head": art.chain["head"],
                               "records": art.chain["records_in_head_chain"],
                               "error": art.chain["error"]},
                     "orders": len(art.posts()), "exits": len([b for b in art.blotter
                                                               if str(b.get("side")).upper() == "SELL"])})
        if not quiet or not ok:
            print("%s  %-26s %d/%d checks  chain %s  orders %d"
                  % ("PASS" if ok else "FAIL", name, sum(1 for r in res if r["ok"]), len(res),
                     "ok" if chain_ok else "BROKEN", rows[-1]["orders"]))
            for r in res:
                if not r["ok"] or not quiet:
                    print("      %s %s" % ("ok  " if r["ok"] else "FAIL", r["check"]))
                    if r["detail"] and not r["ok"]:
                        print("           %s" % r["detail"])
            if not chain_ok:
                print("           chain error: %s" % art.chain["error"])
        shutil.rmtree(art.root, ignore_errors=True)

    out = os.path.join(HERE, "out")
    os.makedirs(out, exist_ok=True)
    json.dump(rows, open(os.path.join(out, "replay_results.json"), "w"), indent=1)
    bad = [r for r in rows if not r["ok"]]
    print()
    print("%d/%d scenarios pass" % (len(rows) - len(bad), len(rows)))
    if bad:
        print("BLOCKED: " + ", ".join(r["scenario"] for r in bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
