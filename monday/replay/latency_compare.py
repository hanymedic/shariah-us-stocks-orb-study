"""EA-20: the same sessions replayed at three order-arrival delays, side by side.

The delay from sending an entry order to the broker having it is not measured yet. The owner's
decision of 13 Dec 2026: the headline run uses a pre-declared, conservative 500 ms, and the same
sessions are replayed at 0, 250 and 500 ms. If the five-year result holds in all three, it does not
rest on the assumption; if it moves a lot, that movement is the most important number in the report.

    python3 -m monday.replay.latency_compare --run out-0 --run out-250 --run out-500 --out compare.md

Each --run is a replay --out folder. The development report is <run>/report.json and, after the
unseal, the holdout report is <run>/holdout/report.json (H-1: they are never pooled). The runs must
have replayed the same sessions under the same rules, or the comparison is refused.
"""
import argparse
import json
import os
import sys

from . import engine as R

HEADLINE_S = R.ORDER_ARRIVAL_S
OPTIMISTIC_S = 0.0


def _load(path):
    with open(path) as f:
        return json.load(f)


def load_run(folder):
    """{arrival_s, development, holdout} for one replay --out folder."""
    dev_p = os.path.join(folder, "report.json")
    if not os.path.exists(dev_p):
        raise SystemExit("%s has no report.json: run the replay into it first" % folder)
    dev = _load(dev_p)
    hold_p = os.path.join(folder, "holdout", "report.json")
    hold = _load(hold_p) if os.path.exists(hold_p) else None
    arrival = (dev.get("meta") or {}).get("arrival_s")
    if arrival is None:
        raise SystemExit("%s/report.json does not record its order arrival delay (meta.arrival_s): it "
                         "was made before EA-20 and cannot be compared" % folder)
    return {"folder": folder, "arrival_s": float(arrival), "development": dev, "holdout": hold}


def _same(runs, key):
    vals = {json.dumps((r["development"].get("meta") or {}).get(key), sort_keys=True) for r in runs}
    return len(vals) == 1


def _label(arrival_s):
    ms = int(round(arrival_s * 1000))
    if abs(arrival_s - HEADLINE_S) < 1e-9:
        return "%d ms (headline, pre-declared)" % ms
    if abs(arrival_s - OPTIMISTIC_S) < 1e-9:
        return "%d ms (optimistic)" % ms
    return "%d ms" % ms


def _cell(summary, key, nd=2):
    v = (summary or {}).get(key)
    if v is None:
        return "-"
    return ("%." + str(nd) + "f") % float(v) if isinstance(v, float) else str(v)


def build(runs):
    """The comparison document: one row per account or book per run, development and holdout."""
    if len(runs) < 2:
        raise ValueError("a comparison needs at least two runs")
    arrivals = [r["arrival_s"] for r in runs]
    if len(set(arrivals)) != len(arrivals):
        raise ValueError("two runs share the arrival delay %s; each run must use its own" % arrivals)
    for part in ("development", "holdout"):
        sess = {json.dumps((r[part] or {}).get("sessions")) for r in runs}
        if len(sess) != 1:
            raise ValueError("the runs did not replay the same %s sessions, so their results are not "
                             "comparable" % part)
    if not _same(runs, "rules_sha"):
        raise ValueError("the runs were made under different rules (rules_sha differs)")
    runs = sorted(runs, key=lambda r: r["arrival_s"])
    names = runs[0]["development"].get("all_names") or runs[0]["development"].get("books") or []
    rows = []
    for name in names:
        for r in runs:
            d = (r["development"].get("books_totals") or {}).get(name) or {}
            h = ((r["holdout"] or {}).get("books_totals") or {}).get(name) if r["holdout"] else None
            rows.append({"name": name, "arrival_s": r["arrival_s"], "label": _label(r["arrival_s"]),
                         "development": d, "holdout": h})
    return {"arrivals_s": [r["arrival_s"] for r in runs], "headline_s": HEADLINE_S,
            "optimistic_s": OPTIMISTIC_S, "names": names, "rows": rows,
            "folders": [r["folder"] for r in runs],
            "holdout_present": any(r["holdout"] for r in runs)}


def render(doc):
    L = ["# Order arrival delay: the same sessions at %s"
         % ", ".join("%d ms" % int(round(a * 1000)) for a in doc["arrivals_s"]), ""]
    L.append("The delay from sending an entry order to the broker having it is **an assumption, not a "
             "measurement**. %d ms is the pre-declared headline; 0 ms fills every entry at the exact "
             "ask the decision saw and is optimistic. If a result holds across the rows below it does "
             "not rest on the assumption; if it moves, the movement is the finding."
             % int(round(doc["headline_s"] * 1000)))
    L.append("")
    for part, title in (("development", "Development window (the five-year result)"),
                        ("holdout", "Holdout")):
        if part == "holdout" and not doc["holdout_present"]:
            L.append("## Holdout")
            L.append("")
            L.append("Not in these runs: the holdout is sealed, or was not replayed.")
            L.append("")
            continue
        L.append("## " + title)
        L.append("")
        L.append("| account / book | arrival delay | trades | $ P&L | after costs % | R total | attempts "
                 "| filled on arrival | filled after waiting | cancelled | fill minus decision ask, c |")
        L.append("|" + "---|" * 11)
        for row in doc["rows"]:
            s = row[part] or {}
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                     % (row["name"], row["label"], _cell(s, "trades"), _cell(s, "pnl"),
                        _cell(s, "after_cost_pct", 3), _cell(s, "r_total", 3), _cell(s, "attempts"),
                        _cell(s, "fills_on_arrival"), _cell(s, "fills_waited"), _cell(s, "cancelled"),
                        _cell(s, "fill_over_decision_cents_mean", 3)))
        L.append("")
    L.append("Runs: " + ", ".join(doc["folders"]))
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", action="append", required=True,
                    help="a replay --out folder; give one per arrival delay")
    ap.add_argument("--out", required=True, help="the markdown file to write; a .json is written beside it")
    a = ap.parse_args(argv)
    try:
        doc = build([load_run(f) for f in a.run])
    except ValueError as e:
        raise SystemExit("refused: %s" % e)
    with open(a.out, "w") as f:
        f.write(render(doc))
    with open(os.path.splitext(a.out)[0] + ".json", "w") as f:
        json.dump(doc, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
