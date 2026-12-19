"""The approved 190-name pool and the 100 that may be traded."""
import csv
import hashlib
import json
import os

import openpyxl
import pytest

from conftest import ROOT, UNIVERSE_DIR

POOL = os.path.join(UNIVERSE_DIR, "universe_v02_pool-190.csv")
TOP = os.path.join(UNIVERSE_DIR, "universe_v02_top100.csv")
DROPPED = os.path.join(UNIVERSE_DIR, "universe_v02_dropped.csv")
MANIFEST = os.path.join(UNIVERSE_DIR, "manifest_v02.json")
WORKBOOK = os.path.join(UNIVERSE_DIR, "sources", "comparison-workbook-2026-12-11.xlsx")

# The hashes quoted in the package README on 11 Dec 2026 18:40 ET, which the rules export relies on.
APPROVED = {
    "universe_v02_pool-190.csv": "ef1a08c007f6fe901e31887cd2db1e57a01182c3b9ad53c169ff42d2f60a80e6",
    "universe_v02_top100.csv": "04fdac1faaf553a81792e30d6c7c50b92fdc45f2c9bae524e1a1565bc7722b8f",
}


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@pytest.mark.parametrize("name", sorted(APPROVED))
def test_approved_files_are_untouched(name):
    assert sha(os.path.join(UNIVERSE_DIR, name)) == APPROVED[name]


def test_manifest_hashes_match_the_files():
    m = json.load(open(MANIFEST))
    names = {"universe_v02_top100.csv": TOP, "universe_v02_pool-190.csv": POOL,
             "universe_v02_dropped.csv": DROPPED}
    for name, path in names.items():
        assert m["files"][name]["sha256"] == sha(path), name
        assert m["files"][name]["rows"] == len(read(path)), name


def test_pool_shape():
    pool = read(POOL)
    assert len(pool) == 190
    tickers = [r["ticker"] for r in pool]
    assert len(set(tickers)) == 190, "no ticker twice"
    assert [int(r["rank"]) for r in pool] == list(range(1, 191))
    adtv = [float(r["adtv_usd_20d"]) for r in pool]
    assert adtv == sorted(adtv, reverse=True), "ranked by traded value"
    assert all(r["company"].strip() for r in pool), "every row names its company"


def test_top100_is_the_head_of_the_pool():
    assert read(TOP) == read(POOL)[:100]


def test_one_slot_per_company():
    tickers = {r["ticker"] for r in read(POOL)}
    assert not ({"GOOG", "GOOGL"} <= tickers), "Alphabet's two share classes collapse to one"


def test_membership_reproduces_from_the_workbook():
    """Pool = the distinct Both tickers of his workbook, plus the official top-ten fill, minus GOOG."""
    wb = openpyxl.load_workbook(WORKBOOK, data_only=True, read_only=True)
    both = set()
    for r in wb["Comparison"].iter_rows(min_row=6, values_only=True):
        if r and r[1] and str(r[3] or "").strip() == "Both":
            both.add(str(r[1]).strip())
    assert len(both) == 186
    expected = (both | {"MSFT", "AMZN", "GOOGL", "META"}) - {"GOOG"}
    assert {r["ticker"] for r in read(POOL)} == expected


def test_sources_and_counts():
    pool = read(POOL)
    fills = sorted(r["ticker"] for r in pool if r["source"] == "official fill")
    assert fills == ["AMZN", "GOOGL", "META", "MSFT"]
    assert sum(1 for r in pool if r["source"] == "Both") == 186


def test_dropped_names_are_not_in_the_pool_unless_marked():
    pool = {r["ticker"] for r in read(POOL)}
    for r in read(DROPPED):
        if r["in_the_pool"].startswith("yes"):
            assert r["ticker"] in pool
        else:
            assert r["ticker"] not in pool, r["ticker"]


def test_builder_check_mode_confirms_membership():
    import importlib.util
    spec = importlib.util.spec_from_file_location("builder", os.path.join(UNIVERSE_DIR, "build_universe_v02.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    res = mod.check_membership(WORKBOOK, POOL)
    assert res["ok"], res


def test_builder_reproduces_the_delivered_csvs_byte_for_byte(tmp_path):
    """The liquidity file the ranking was built from is not in the package. Feeding the builder the
    figures the CSVs themselves carry (plus GOOG's, recorded in the manifest) must give back the
    approved files exactly: that proves the builder in this repository is the one that made them."""
    import importlib.util
    import shutil
    spec = importlib.util.spec_from_file_location("builder", os.path.join(UNIVERSE_DIR, "build_universe_v02.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    adtv = {r["ticker"]: {"status": "ok", "adtv": float(r["adtv_usd_20d"]), "last_close": float(r["last_close"]),
                          "first_session": r["window_first"], "last_session": r["window_last"]} for r in read(POOL)}
    goog = json.load(open(MANIFEST))["share_classes"][0]["classes_compared"]["GOOG"]
    adtv["GOOG"] = {"status": "ok", "adtv": float(goog), "last_close": 0, "first_session": "", "last_session": ""}
    json.dump(adtv, open(tmp_path / "adtv.json", "w"))
    shutil.copy(MANIFEST, tmp_path / "manifest_v02.json")
    shutil.copy(DROPPED, tmp_path / "universe_v02_dropped.csv")
    assert mod.main(["--adtv", str(tmp_path / "adtv.json"), "--out", str(tmp_path)]) in (None, 0)
    for name, path in (("universe_v02_pool-190.csv", POOL), ("universe_v02_top100.csv", TOP)):
        assert open(tmp_path / name, "rb").read() == open(path, "rb").read(), name
