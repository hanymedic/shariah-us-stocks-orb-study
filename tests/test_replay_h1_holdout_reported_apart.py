"""H-1 (external auditor v02): after the unseal, the holdout is reported apart, never pooled.

One invocation replays the development window and the holdout together (A2B-53). The report used
to total them as one and still print "The holdout is not in this report". SPEC v07 §11.9:
"Development window and holdout are reported separately, never pooled."
"""
import json
import os

from monday.replay import cli, holdout
from monday.replay.gate import rules_sha256
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY


def _open_run(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out")
    args = ["--store", root, "--out", out, "--rules", str(rules), "--holdout-start", BOUNDARY]
    assert cli.main(args) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")     # B2: the data root's seal
    assert cli.main(args) == 0
    return out


def test_development_and_holdout_are_two_reports_with_no_shared_session(tmp_path):
    out = _open_run(tmp_path)
    dev = json.load(open(os.path.join(out, "report.json")))
    hold = json.load(open(os.path.join(out, "holdout", "report.json")))
    assert dev["meta"]["last_day"] < BOUNDARY <= hold["meta"]["first_day"]
    assert dev["meta"]["sessions_run"] == 2 and hold["meta"]["sessions_run"] == 2
    assert dev["meta"]["report_part"] == "development"
    assert hold["meta"]["report_part"] == "holdout"
    assert os.path.exists(os.path.join(out, "holdout", "index.json")) or \
        os.listdir(os.path.join(out, "holdout"))


def test_the_header_says_what_happened(tmp_path):
    out = _open_run(tmp_path)
    dev_md = open(os.path.join(out, "report.md")).read()
    hold_md = open(os.path.join(out, "holdout", "report.md")).read()
    assert "was opened and replayed in this run" in dev_md
    assert "sealed and were not replayed" not in dev_md
    assert "This is the holdout report" in hold_md
    assert "sealed and were not replayed" not in hold_md


def test_a_sealed_run_writes_one_report_as_before(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out")
    assert cli.main(["--store", root, "--out", out, "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    assert not os.path.exists(os.path.join(out, "holdout"))
    md = open(os.path.join(out, "report.md")).read()
    assert "sealed and were not replayed" in md
    assert "(2 session(s) held back)" in md
