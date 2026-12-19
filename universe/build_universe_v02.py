#!/usr/bin/env python3
"""Build the v02 universe: the 186 distinct "Both" names plus the official top-ten fill, ranked.

Inputs (paths are arguments; the defaults are the repository's own copies)
  --workbook  sources/comparison-workbook-2026-12-11.xlsx   the comparison workbook: Comparison
              sheet (column D holds the result), S&P 500 Shariah sheet, NASDAQ-100 Sharia sheet
              (delivered as /downloads/file-fa5bb32d.xlsx)
  --adtv      raw/adtv_raw.json   20-session average daily traded value per symbol. NOT in the
              11 Dec 2026 package: the ranking cannot be rebuilt from this repository until it is
              supplied or recomputed on SIP (which the manifest says must happen anyway).
  sources/AAOIFI-screen-2026-11-29.xlsx  the third-party AAOIFI screen (225 names), for the record
              only (delivered as /downloads/file-34bdb12b.xlsx)

Check mode (needs no liquidity data)
  python3 build_universe_v02.py --check
  confirms the delivered pool's membership against the workbook: the distinct Both tickers, plus
  the official top-ten names absent from Both, with one Alphabet class. Exit code 0 when it holds.

Rule applied, in his words: the pool is the names marked Both, plus the official S&P 500 Shariah
top-ten constituents that are absent from them. Nothing else is added, and nothing the intersection
dropped is quietly re-added.

Outputs (in --out, default this directory)
  universe_v02_top100.csv      the final 100, rank order, with the source of each name
  universe_v02_pool-190.csv    the whole pool before the cut, so the cut can be audited
  manifest_v02.json           counts, sources, hashes, the provisional statement

Not produced here: universe_v02_dropped.csv and the manifest's bucket_counts and dropped_named
blocks were added after this script ran, by a step that is not in the package. A rebuild keeps
those blocks from the existing manifest rather than dropping them.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_WORKBOOK = os.path.join(HERE, "sources", "comparison-workbook-2026-12-11.xlsx")
DEFAULT_ADTV = os.path.join(HERE, "raw", "adtv_raw.json")
POOL_NAME = "universe_v02_pool-190.csv"
TOP_NAME = "universe_v02_top100.csv"
ET = ZoneInfo("America/New_York")
NOW = datetime.now(ET)
CUT = 100

# S&P Dow Jones Indices, S&P 500 Shariah fact sheet dated 30 October 2026: the ten largest
# constituents by index weight.
OFFICIAL_TOP10 = ["AAPL", "NVDA", "MSFT", "AMZN", "GOOGL", "AVGO", "META", "GOOG", "LLY", "TSLA"]
OFFICIAL_SOURCE = ("S&P Dow Jones Indices, S&P 500 Shariah fact sheet dated 30 October 2026, top ten "
                   "constituents by index weight")

# Names for the official-fill tickers, which have no row in the Both set. These are the names the
# delivered CSVs carry. MSFT was missing here, which is why an earlier build wrote it with a blank
# company and why manifest_v02.json still held that build's hashes (fixed 12 Dec 2026).
COMPANY_FALLBACK = {
    "MSFT": "Microsoft Corp",
    "AMZN": "Amazon",
    "META": "Meta Platforms",
    "GOOGL": "Alphabet Inc. (Class A)",
    "GOOG": "Alphabet Inc. (Class C)",
}


def read_both(workbook):
    """(rows marked Both, {ticker: {company, indices}}) from the Comparison sheet."""
    wb = openpyxl.load_workbook(workbook, data_only=True, read_only=True)
    ws = wb["Comparison"]
    rows = []
    for r in ws.iter_rows(min_row=6, values_only=True):
        if not r or not r[1]:
            continue
        rows.append({"index": str(r[0] or "").strip(), "ticker": str(r[1]).strip(),
                     "company": str(r[2] or "").strip(), "result": str(r[3] or "").strip()})
    both_rows = [r for r in rows if r["result"] == "Both"]
    both = {}
    for r in both_rows:
        both.setdefault(r["ticker"], {"company": r["company"], "indices": []})
        if r["index"] and r["index"] not in both[r["ticker"]]["indices"]:
            both[r["ticker"]]["indices"].append(r["index"])
    return both_rows, both


def check_membership(workbook, pool_csv):
    """Does the delivered pool hold exactly the names the rule gives? Needs no liquidity data.

    Rule: the distinct Both tickers, plus the official top-ten names absent from Both, with
    Alphabet's two classes collapsed to the one the pool kept (the choice between them is made on
    liquidity, which this check does not have; it confirms only that exactly one is present)."""
    _rows, both = read_both(workbook)
    with open(pool_csv, newline="") as f:
        pool = [r["ticker"] for r in csv.DictReader(f)]
    fill = [t for t in OFFICIAL_TOP10 if t not in both]
    expected = set(both) | set(fill)
    alphabet = [t for t in ("GOOGL", "GOOG") if t in expected]
    kept = [t for t in alphabet if t in pool]
    if len(alphabet) > 1 and len(kept) == 1:
        expected -= set(alphabet) - set(kept)
    got = set(pool)
    res = {"ok": got == expected and len(pool) == len(got) and len(kept) <= 1,
           "pool_rows": len(pool), "distinct": len(got), "both_distinct": len(both),
           "official_fill": fill, "alphabet_class_kept": kept,
           "missing": sorted(expected - got), "extra": sorted(got - expected),
           "duplicates": sorted({t for t in pool if pool.count(t) > 1})}
    return res


def sha256(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workbook", default=DEFAULT_WORKBOOK)
    ap.add_argument("--adtv", default=DEFAULT_ADTV)
    ap.add_argument("--out", default=HERE, help="directory for the CSVs and the manifest")
    ap.add_argument("--check", action="store_true",
                    help="confirm the delivered pool's membership against the workbook and exit")
    a = ap.parse_args(argv)
    if a.check:
        res = check_membership(a.workbook, os.path.join(a.out, POOL_NAME))
        print(json.dumps(res, indent=1))
        return 0 if res["ok"] else 1
    if not os.path.exists(a.adtv):
        print("liquidity data not found: %s\n(the 11 Dec 2026 package did not include raw/adtv_raw.json; "
              "use --check to confirm membership, or supply the file)" % a.adtv, file=sys.stderr)
        return 2
    out_dir = a.out
    both_rows, both = read_both(a.workbook)
    # the Both set lists a company once per index it belongs to: collapse to distinct tickers
    duplicate_rows = len(both_rows) - len(both)

    adtv = json.load(open(a.adtv))

    # ---- the official fill
    absent = [t for t in OFFICIAL_TOP10 if t not in both]
    fills = []
    for t in absent:
        fills.append(t)

    # ---- two share classes of one company: keep the class the data actually trades
    class_notes = []
    kept = dict(both)
    alphabet = [t for t in ("GOOGL", "GOOG") if t in kept or t in fills]
    if len(alphabet) > 1:
        vals = {t: (adtv.get(t) or {}).get("adtv") or 0 for t in alphabet}
        keep = max(vals, key=vals.get)
        drop = [t for t in alphabet if t != keep]
        class_notes.append({
            "company": "Alphabet Inc.",
            "classes_compared": {t: round(vals[t]) for t in alphabet},
            "kept": keep,
            "dropped": drop,
            "why": "One company, two share classes. The class with the larger 20-session traded value "
                   "is kept so the company occupies one slot: %s at $%s a day against %s at $%s."
                   % (keep, format(vals[keep], ",.0f"),
                      ", ".join(drop), ", ".join(format(vals[d], ",.0f") for d in drop)),
        })
        for d in drop:
            if d in kept:
                del kept[d]
            if d in fills:
                fills.remove(d)

    pool = []
    for t, meta in kept.items():
        pool.append({"ticker": t, "company": meta["company"] or COMPANY_FALLBACK.get(t, ""),
                     "source": "Both", "indices": " + ".join(meta["indices"])})
    for t in fills:
        pool.append({"ticker": t, "company": COMPANY_FALLBACK.get(t, ""),
                     "source": "official fill",
                     "indices": "S&P 500 Shariah (official top ten, absent from the Both set)"})

    missing_data = []
    for p in pool:
        v = adtv.get(p["ticker"]) or {}
        if v.get("status") != "ok":
            missing_data.append(p["ticker"])
            p["adtv"] = None
        else:
            p["adtv"] = v["adtv"]
            p["last_close"] = round(v["last_close"], 2)
            p["window_first"] = v["first_session"]
            p["window_last"] = v["last_session"]

    ranked = [p for p in pool if p["adtv"] is not None]
    ranked.sort(key=lambda p: -p["adtv"])
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
    top = ranked[:CUT]

    cols = ["rank", "ticker", "company", "adtv_usd_20d", "source", "indices", "last_close",
            "window_first", "window_last"]
    top_path = os.path.join(out_dir, TOP_NAME)
    pool_path = os.path.join(out_dir, POOL_NAME)
    for path, rows_ in ((top_path, top), (pool_path, ranked)):
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for p in rows_:
                w.writerow({"rank": p.get("rank", ""), "ticker": p["ticker"],
                            "company": p["company"], "adtv_usd_20d": p.get("adtv", ""),
                            "source": p["source"], "indices": p.get("indices", ""),
                            "last_close": p.get("last_close", ""),
                            "window_first": p.get("window_first", ""),
                            "window_last": p.get("window_last", "")})

    manifest = {
        "generated_at": NOW.strftime("%Y-%m-%d %H:%M:%S ET"),
        "status": "PROVISIONAL LIQUIDITY RANKING",
        "provisional_because": "Ranked on consolidated daily bars from a public source, not on Alpaca SIP, "
                               "because the SIP subscription is not active yet. The membership of the pool is "
                               "settled by his instruction; the order and the cut are provisional and must be "
                               "recomputed on SIP before the first session.",
        "pool": {
            "both_rows_in_workbook": len(both_rows),
            "both_distinct_tickers": len(both),
            "duplicate_rows_collapsed": duplicate_rows,
            "why_duplicates": "The workbook lists a company once per index it belongs to, so the 49 "
                              "NASDAQ-100 rows are all companies already counted in the S&P 500 rows.",
            "official_fill_added": [p["ticker"] for p in pool if p["source"] == "official fill"],
            "pool_before_fill": len(both),
            "pool_after_fill": len(pool),
            "official_source": OFFICIAL_SOURCE,
            "official_top10": OFFICIAL_TOP10,
            "absent_from_both": absent,
        },
        "share_classes": class_notes,
        "ranked": len(ranked),
        "chosen": len(top),
        "missing_data": missing_data,
        "cut": {
            "rank_100": {"ticker": top[-1]["ticker"], "adtv_usd_20d": top[-1]["adtv"]},
            "rank_101": ({"ticker": ranked[CUT]["ticker"], "adtv_usd_20d": ranked[CUT]["adtv"]}
                         if len(ranked) > CUT else None),
            "margin_pct": round((top[-1]["adtv"] / ranked[CUT]["adtv"] - 1) * 100, 2)
            if len(ranked) > CUT else None,
        },
        "sources": {
            "membership": "Comparison workbook, sheet 'Comparison', column D = Both; his file dated "
                          "2026-12-11 (S&P Shariah screen as held by SPUS on 11 Dec 2026 against the "
                          "third-party AAOIFI screen of 29 Nov 2026). Neither is an official index list.",
            "fill": OFFICIAL_SOURCE,
            "liquidity": "Yahoo Finance daily bars, 20 completed sessions 2026-11-12 to 2026-12-10",
        },
        "not_added": {
            "only_in_his_file": 56,
            "only_in_this_file": 34,
            "neither_passes": 29,
            "note": "None of these were added. The 29 'Neither passes' and the names the intersection "
                    "dropped are not re-admitted; the only additions are the official top-ten constituents "
                    "absent from Both.",
        },
        "files": {
            TOP_NAME: {"sha256": sha256(top_path), "rows": len(top),
                       "bytes": os.path.getsize(top_path)},
            POOL_NAME: {"sha256": sha256(pool_path), "rows": len(ranked),
                        "bytes": os.path.getsize(pool_path)},
        },
    }
    # keep what a later step added (dropped list, bucket counts) instead of silently losing it
    old_path = os.path.join(out_dir, "manifest_v02.json")
    old = json.load(open(old_path)) if os.path.exists(old_path) else {}
    for k in ("bucket_counts", "dropped_named"):
        if k in old:
            manifest[k] = old[k]
    dropped = os.path.join(out_dir, "universe_v02_dropped.csv")
    if os.path.exists(dropped):
        with open(dropped) as fh:
            n = sum(1 for _ in fh) - 1
        manifest["files"]["universe_v02_dropped.csv"] = {"sha256": sha256(dropped), "rows": n,
                                                         "bytes": os.path.getsize(dropped)}
    json.dump(manifest, open(old_path, "w"), indent=1)
    print(json.dumps({"top100_sha256": manifest["files"]["universe_v02_top100.csv"]["sha256"],
                      "pool": manifest["pool"], "share_classes": class_notes,
                      "cut": manifest["cut"], "counts": {"ranked": len(ranked), "chosen": len(top)}},
                     indent=1))


if __name__ == "__main__":
    sys.exit(main())
