"""WARMUP: the development index has a row for account B on every session, warm-up included.

17 December 2026: the merged run's development index failed the portal's check: "19 sessions in all
are missing at least one declared book". The index listed B in `books` (it traded), but the writer
seeded idle rows only for the eight declared books, so B had no row on the warm-up sessions before
the first tradable day. The holdout has no warm-up and passed. The accounts the run measured are now
declared with the books, and both parts pass the same check the box runs.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "portal")):
    if p not in sys.path:
        sys.path.insert(0, p)

import performance                                                                       # noqa: E402
from monday.replay import cli                                                            # noqa: E402
from test_replay_report_mr12_max_drawdown_on_each_part import S, T, _results             # noqa: E402

WARMUP = ["2025-12-04", "2025-12-05"]
DEV = ["2025-12-08", "2025-12-09"]
HOLD = ["2025-12-12", "2025-12-15"]


def _with_b(days, kinds, b=True):
    out = _results(days, kinds)
    for r in out:
        if r.trades and b:
            r.trades = r.trades + [dict(t, book="B") for t in r.trades]
            r.entries = r.entries + [dict(e, book="B") for e in r.entries]
    return out


def _run(tmp_path, account_names=("B",)):
    def results():
        return (_with_b(WARMUP, [None, None], b=False) + _with_b(DEV, [T, S]) + _with_b(HOLD, [S, T]))
    meta = {"holdout_start": HOLD[0], "account_names": list(account_names),
            "seal": {"unsealed": True, "rules_final": True, "holdout_start": HOLD[0]}}
    cli.write_reports(str(tmp_path), results(), results(), meta, None)
    out = {}
    for part, path in (("development", tmp_path / "index.json"),
                       ("holdout", tmp_path / "holdout" / "index.json")):
        doc = json.load(open(str(path)))
        out[part] = (doc, performance.validate_index(doc, str(path.parent)))
    return out


def test_b_has_an_idle_row_on_every_warm_up_session(tmp_path):
    parts = _run(tmp_path)
    doc, _ = parts["development"]
    assert "B" in [b["id"] for b in doc["books"]]
    for row in doc["days"]:
        assert "B" in row["books"], row["day"]
    for row in doc["days"][:2]:
        b = row["books"]["B"]
        assert b["pnl"] == 0.0 and b["trades"] == 0 and b["end_equity"] == 100000.0


def test_the_development_index_passes_the_portal_check(tmp_path):
    parts = _run(tmp_path)
    _, check = parts["development"]
    assert check["ok"], check.get("errors")


def test_a_run_whose_account_never_traded_declares_no_account(tmp_path):
    parts = _run(tmp_path, account_names=("B", "C"))
    doc, check = parts["development"]
    assert "C" not in [b["id"] for b in doc["books"]]
    assert check["ok"], check.get("errors")
