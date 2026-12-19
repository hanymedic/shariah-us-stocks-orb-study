"""18 December: the study with V7 beside every book (SPEC v16 section 11.15) and the check of a later
run's books against the published run's, session by session.

V7 is scored on V4's session list and statistics population, from the rows of its own run, and its
grid must equal monday.replay.retest's report on the same rows. Hand check, development window of the
hand-made run (20 sessions): a filled row of +30 on every even session and -10 on every odd one, a
skipped row (0) on each session: 10 x 30 - 10 x 10 = $200; 20 trades, 10 wins, profit factor 300 / 100 = 3.
"""
import json
import os
import shutil

import pytest

from monday.replay import retest as T
from monday.replay import study

from tests.test_replay_study_2026_12_17 import _alt, _run


def _rows(days):
    rows = []
    for k, d in enumerate(days):
        pnl = 30.0 if k % 2 == 0 else -10.0
        rows.append({"day": d, "symbol": "AAA", "signal_i": 20, "outcome": "filled", "shares": 100,
                     "fill_price": 50.0, "stop": 49.5, "pnl": pnl, "gross": pnl + 2.0, "costs": 2.0,
                     "v4_pnl": 5.0, "v4_fill_price": 50.02, "missing_candles": 0,
                     "priced_without_quote": k == 3, "quote_defect": False})
        rows.append({"day": d, "symbol": "BBB", "signal_i": 30, "outcome": "no_retest", "shares": 100,
                     "fill_price": None, "stop": 49.5, "pnl": 0.0, "gross": 0.0, "costs": 0.0,
                     "v4_pnl": -4.0, "v4_fill_price": 50.0, "missing_candles": 1,
                     "priced_without_quote": False, "quote_defect": False})
    return rows


def _v7(tmp_path, out):
    dev = [r["day"] for r in json.load(open(os.path.join(out, "index.json")))["days"]]
    hold = [r["day"] for r in json.load(open(os.path.join(out, "holdout", "index.json")))["days"]]
    rows = _rows(dev + hold)
    v7 = tmp_path / "v7"
    v7.mkdir()
    rep = T.build(rows, [], dev + hold, hold[0])
    (v7 / "v7-report.json").write_text(json.dumps(rep))
    (v7 / "v7-rows.json").write_text(json.dumps(rows))
    return str(v7), dev, hold


def test_v7_stands_beside_every_book_on_v4s_sessions(tmp_path):
    out, _to, _doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, -200.0))
    v7, dev, hold = _v7(tmp_path, out)
    to, doc = study.write(out, to=str(tmp_path / "s"), v7_dir=v7)
    assert doc["names"].index("V7") == doc["names"].index("V6b") + 1
    assert doc["names"][-1] == "B"
    f = doc["development"]["V7"]
    assert f["pnl"] == pytest.approx(200.0)
    assert (f["trades"], f["signals"]) == (20, 40)
    assert f["win_rate_pct"] == pytest.approx(50.0)
    assert f["profit_factor"] == pytest.approx(3.0)
    assert f["cost_commission"] == pytest.approx(20 * 2 * 0.005 * 100)
    assert f["cost_slippage"] == pytest.approx(20 * 2.0 - 20.0)
    assert f["no_quote_exits"] == 1
    assert f["r_mean"] == pytest.approx((10 * 30.0 / 50 - 10 * 10.0 / 50) / 20)
    assert f["compounded_return_pct"] is None and "shadow" in f["compounded_status"]
    assert [d for d, _ in f["_series"]] == dev
    assert doc["holdout"]["V7"]["pnl"] == pytest.approx(200.0)
    v7rows = [r for rows in doc["integrity"].values() for r in rows if r["name"] == "V7"]
    assert len(v7rows) == 2 and all(r["ok"] for r in v7rows)
    md = open(os.path.join(to, "study.md")).read()
    assert "V7, the retest entry (SPEC v16 section 11.15)" in md
    assert "| V7 |" in md
    assert os.path.exists(os.path.join(to, "charts", "book-V7.svg"))
    assert any(r["name"] == "V7" for r in doc["ladders"]["holdout"])
    assert set(doc["inputs"]) >= {"V7 rows", "V7 report"}


def test_a_v7_grid_that_disagrees_with_its_report_fails_the_study(tmp_path):
    out, _to, _doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, -200.0))
    v7, _dev, _hold = _v7(tmp_path, out)
    rep = json.load(open(os.path.join(v7, "v7-report.json")))
    rep["development"]["v7"]["total_usd"] += 50.0
    json.dump(rep, open(os.path.join(v7, "v7-report.json"), "w"))
    assert study.main(["--out", out, "--to", str(tmp_path / "s"), "--v7", v7]) == 1


def test_the_books_are_checked_against_the_published_run_to_the_cent(tmp_path):
    out, _to, _doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, -200.0))
    pub = str(tmp_path / "published")
    shutil.copytree(out, pub)
    assert study.main(["--out", out, "--to", str(tmp_path / "s1"), "--published", pub]) == 0
    _to, doc = study.write(out, to=str(tmp_path / "s2"), published=pub)
    assert doc["published"]["development"]["ok"] and doc["published"]["holdout"]["ok"]
    idx = json.load(open(os.path.join(pub, "holdout", "index.json")))
    idx["days"][4]["books"]["B"]["pnl"] += 0.02
    json.dump(idx, open(os.path.join(pub, "holdout", "index.json"), "w"))
    _to, doc = study.write(out, to=str(tmp_path / "s3"), published=pub)
    assert doc["published"]["holdout"]["differences"] == 1
    assert doc["published"]["holdout"]["first_differences"][0][1] == "B"
    assert study.main(["--out", out, "--to", str(tmp_path / "s4"), "--published", pub]) == 1


def test_the_retest_report_writes_every_row_for_the_study(tmp_path):
    rows = [{"day": "2025-12-15", "symbol": "B", "signal_i": 9, "pnl": -1.0, "v4_pnl": 2.0,
             "outcome": "filled", "gross": 0.0, "costs": 1.0, "missing_candles": 0,
             "fill_price": 99.0, "v4_fill_price": 99.1},
            {"day": "2024-01-02", "symbol": "A", "signal_i": 9, "pnl": 0.0, "v4_pnl": -5.0,
             "outcome": "no_retest", "gross": 0.0, "costs": 0.0, "missing_candles": 0,
             "fill_price": None, "v4_fill_price": 99.1}]
    doc = {"meta": {"retest": "V7"},
           "results": [{"day": r["day"], "retest_rows": [r], "trades": [{"book": "V4", "pnl": r["v4_pnl"]}]}
                       for r in rows]}
    (tmp_path / "shard-0.json").write_text(json.dumps(doc))
    assert T.main(["--shards", str(tmp_path), "--n", "1", "--holdout-start", "2025-12-12"]) == 0
    got = json.loads((tmp_path / "v7-rows.json").read_text())
    assert [r["day"] for r in got] == ["2024-01-02", "2025-12-15"]
    assert got[1]["outcome"] == "filled"


def test_the_merge_of_a_v7_run_gives_the_books_of_a_run_without_it(tmp_path):
    """The v05 study is built from the merge of the V7 run's own shards: every book there must equal
    the run without V7, session by session, and the study's published check must pass on them."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
    from monday.replay import cli
    from test_replay_m2c7_sharded_holdout_keeps_its_benchmark import _unsealed, BOUNDARY
    base = _unsealed(tmp_path)
    plain, v7 = str(tmp_path / "plain"), str(tmp_path / "v7")
    for i in range(2):
        assert cli.main(base + ["--out", plain, "--shard", "%d/2" % i]) == 0
        assert cli.main(base + ["--out", v7, "--shard", "%d/2" % i, "--retest-v7"]) == 0
    for out in (plain, v7):
        assert cli.main(["--out", out, "--merge", "2", "--holdout-start", BOUNDARY]) == 0
    for part in ("", "holdout"):
        a = json.load(open(os.path.join(plain, part, "index.json")))["days"]
        b = json.load(open(os.path.join(v7, part, "index.json")))["days"]
        assert [(r["day"], r["books"]) for r in a] == [(r["day"], r["books"]) for r in b]
    assert study.published_check(v7, plain)["development"]["ok"]
    assert study.published_check(v7, plain)["holdout"]["ok"]
