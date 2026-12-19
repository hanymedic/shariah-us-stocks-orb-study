"""M2-C10: after the unseal, a holdout day is replayed only under the frozen rules.

SPEC §11.5: "the gate refuses holdout days unless an unseal token equals the sha256 of the frozen rules
file", and "No parameter is tuned after unsealing." The run handed the gate the seal's own hash as the
token whenever the seal recorded the unseal, so the check compared the seal with itself: every run after
the unseal replayed the holdout whatever rules it ran - with no --rules at all it ran the code's default
latency and window and still wrote a holdout report. (A run typed with other rules stopped only by
accident, on a traceback from re-sealing.)

Hand check, the four-session fixture, sealed at 2025-02-03 with rules R and opened with sha256(R):
    a run with --rules R            -> the holdout (02-03, 02-04) is replayed and reported apart
    a run with no --rules           -> refused, nothing written
    a run with --rules R' (not R)   -> refused with a message, not a traceback
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli, holdout                                           # noqa: E402
from monday.replay.gate import rules_sha256                                      # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY  # noqa: E402


def _opened(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    assert cli.main(["--store", root, "--out", str(tmp_path / "sealed"), "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    return root, str(rules)


def test_the_frozen_rules_replay_the_holdout(tmp_path):
    root, rules = _opened(tmp_path)
    out = str(tmp_path / "final")
    assert cli.main(["--store", root, "--out", out, "--rules", rules,
                     "--holdout-start", BOUNDARY]) == 0
    hold = json.load(open(os.path.join(out, "holdout", "report.json")))["meta"]
    assert hold["sessions_run"] == 2


def test_no_rules_does_not_open_the_holdout(tmp_path):
    root, _rules = _opened(tmp_path)
    out = str(tmp_path / "norules")
    with pytest.raises(SystemExit):
        cli.main(["--store", root, "--out", out])
    assert not os.path.exists(os.path.join(out, "holdout", "report.json"))


def test_other_rules_are_refused_with_a_message(tmp_path):
    root, _rules = _opened(tmp_path)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"position_pct": 25}))
    with pytest.raises(SystemExit):
        cli.main(["--store", root, "--out", str(tmp_path / "other"), "--rules", str(other)])
