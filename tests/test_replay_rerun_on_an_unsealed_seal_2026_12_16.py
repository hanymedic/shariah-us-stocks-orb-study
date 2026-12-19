"""16 December 2026: the full run died before it wrote a report, after the holdout was opened.

The holdout is opened once. The seal at the data root already records `unsealed`, so the rerun is a
plain run with no --unseal: the sealed boundary still splits the report into the development part
and holdout/, every session is replayed, and nothing writes to the seal. A second --unseal is refused
before anything is replayed, with a message and not a traceback.

The seal file is made read-only in these tests and its sha256 is compared before and after, so a
write fails the test even where the tests run as root, as the seal is root:root 0644 on the box.
"""
import hashlib
import json
import os
import stat
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import cli, holdout                                           # noqa: E402
from monday.replay.gate import rules_sha256                                      # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY  # noqa: E402

SERVE = os.path.join(ROOT, "portal", "serve.py")


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _check_index(path, seal_dir):
    env = dict(os.environ, PORTAL_SEAL_DIR=str(seal_dir))
    proc = subprocess.run([sys.executable, SERVE, "--check-index", str(path)],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)


@pytest.fixture
def opened(tmp_path):
    """A data root whose holdout was sealed, then opened once, as on the box at 03:58:32Z."""
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    first = str(tmp_path / "sealed-run")
    assert cli.main(["--store", root, "--out", first, "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    seal_path = os.path.join(root, "HOLDOUT-SEAL.json")
    os.chmod(seal_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)   # as root:root 0644 is to papertrade
    yield root, str(rules), seal_path
    os.chmod(seal_path, stat.S_IRUSR | stat.S_IWUSR)


def _both_reports(out, root):
    dev = json.load(open(os.path.join(out, "report.json")))
    hold = json.load(open(os.path.join(out, "holdout", "report.json")))
    assert dev["meta"]["last_day"] < BOUNDARY <= hold["meta"]["last_day"]
    assert hold["meta"]["last_day"] == "2025-02-04"
    for sub in ("", "holdout"):
        _check_index(os.path.join(out, sub, "index.json"), root)
    return dev, hold


def test_a_fresh_run_on_an_opened_seal_writes_both_reports_without_unseal(opened, tmp_path):
    root, rules, seal_path = opened
    before = _sha(seal_path)
    out = str(tmp_path / "rerun")
    assert cli.main(["--store", root, "--out", out, "--rules", rules]) == 0
    _both_reports(out, root)
    assert _sha(seal_path) == before
    seal = json.load(open(seal_path))
    assert seal["unsealed"] is True
    assert len([k for k in seal if k.startswith("unseal")]) >= 1


def test_the_sharded_rerun_with_its_compound_pass_and_merge_needs_no_unseal(opened, tmp_path):
    root, rules, seal_path = opened
    before = _sha(seal_path)
    out = str(tmp_path / "sharded")
    base = ["--store", root, "--out", out, "--rules", rules, "--no-coverage-gate"]  # as on the box
    for i in range(2):
        assert cli.main(base + ["--shard", "%d/2" % i]) == 0
    assert cli.main(base + ["--compound-pass"]) == 0
    assert cli.main(base + ["--merge", "2"]) == 0
    _both_reports(out, root)
    assert _sha(seal_path) == before


def test_a_second_unseal_is_refused_before_anything_runs(opened, tmp_path):
    root, rules, seal_path = opened
    before = _sha(seal_path)
    out = str(tmp_path / "again")
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", out, "--rules", rules,
                  "--unseal", rules_sha256(rules)])
    msg = str(e.value)
    assert "already opened" in msg and "Nothing was run" in msg and "without --unseal" in msg
    assert not os.path.exists(os.path.join(out, "report.json"))
    assert not os.path.exists(os.path.join(out, "holdout", "report.json"))
    assert _sha(seal_path) == before
