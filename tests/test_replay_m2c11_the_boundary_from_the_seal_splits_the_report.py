"""M2-C11: after the unseal, the holdout is reported apart even when the boundary comes from the seal.

SPEC §11.9: "Development window and holdout are reported separately, never pooled." §11.5: the
boundary is the seal's, and a run need not type --holdout-start (C2/B2: it is read from the seal). The
run read the seal's boundary into its day filter but put it in the report's meta only when it had been
typed: `meta["holdout_start"]` was set from the argument BEFORE the seal was read. With the seal open
and no --holdout-start, write_reports found no boundary and wrote one report pooling the development
sessions with the holdout.

Hand check, the four-session fixture sealed at 2025-02-03 and opened with the frozen rules' hash, then
run with --rules only:
    development report (out/report.json):    2 sessions, 2025-02-01 .. 2025-02-02
    holdout report (out/holdout/report.json): 2 sessions, 2025-02-03 .. 2025-02-04
The defect wrote one report of 4 sessions, 2025-02-01 .. 2025-02-04, and no holdout report.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli, holdout                                           # noqa: E402
from monday.replay.gate import rules_sha256                                      # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY  # noqa: E402


def test_the_seals_boundary_splits_the_report(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    assert cli.main(["--store", root, "--out", str(tmp_path / "sealed"), "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    out = str(tmp_path / "final")
    assert cli.main(["--store", root, "--out", out, "--rules", str(rules)]) == 0
    dev = json.load(open(os.path.join(out, "report.json")))["meta"]
    assert (dev["sessions_run"], dev["first_day"], dev["last_day"]) == (2, "2025-02-01", "2025-02-02"), dev
    hold_path = os.path.join(out, "holdout", "report.json")
    assert os.path.exists(hold_path), "the holdout was pooled into the development report"
    hold = json.load(open(hold_path))["meta"]
    assert (hold["sessions_run"], hold["first_day"], hold["last_day"]) == (2, "2025-02-03", "2025-02-04")
