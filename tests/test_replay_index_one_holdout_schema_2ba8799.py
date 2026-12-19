"""Audit external-audit-code-2ba8799 row 1: one schema for the seal and the holdout.

The smoke month of 16 December 2026 (19 sessions, 995ca53) wrote its index exactly as the replay's
writer and docs/RULE-holdout.md say: the holdout at the top level, `holdout`, and nothing under
`meta`. The portal's `holdout_of` asked for two copies, `holdout` and `meta.seal`, and refused a file
with one: `--check-index` failed with "the index carries `holdout` but not `meta.seal`; the page will
not pick one of two places to read the holdout from", and the replay view drew nothing. The tests
that should have caught it ran the checker at `/srv/paper/portal/serve.py` and skip wherever that
path does not exist, which is everywhere but an old box layout.

Now: `holdout` is the index's holdout and is enough alone; `meta.seal` is an optional second copy,
written from 16 December with the same values report.json carries, and refused only when it
disagrees with `holdout` or stands without it. The seal file at the data root is cross-checked
either way. These tests run the repository's own checker, so they cannot skip.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests"), os.path.join(ROOT, "portal")):
    if p not in sys.path:
        sys.path.insert(0, p)

import performance                                                               # noqa: E402
from monday.replay import cli, holdout                                           # noqa: E402
from monday.replay import index as IDX                                           # noqa: E402
from monday.replay.gate import rules_sha256                                      # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY  # noqa: E402

SERVE = os.path.join(ROOT, "portal", "serve.py")
SHA = "3ceeea83" + "0" * 56


class _Day:
    def __init__(self, day):
        self.day = day
        self.trades = []
        self.entries = []
        self.decisions = []
        self.ambiguous = 0


def _seal(**kw):
    s = {"rules_sha256": SHA, "holdout_start": "2025-12-12", "holdout_end": "2026-12-11",
         "unsealed": False, "commit": None, "tree": None}
    s.update(kw)
    return s


def _index(seal, days=("2025-11-03", "2025-11-04")):
    meta = {"data_source": "sip", "rules_sha": SHA, "seal": seal}
    return IDX.build([_Day(d) for d in days], meta=meta, declared=["V0"])


def _check(doc, tmp_path, seal_dir=None):
    """The runbook's command, from this repository: `serve.py --check-index`."""
    path = tmp_path / "index.json"
    path.write_text(json.dumps(doc))
    env = dict(os.environ)
    env.pop("PORTAL_SEAL_DIR", None)
    if seal_dir:
        env["PORTAL_SEAL_DIR"] = str(seal_dir)
    proc = subprocess.run([sys.executable, SERVE, "--check-index", str(path)],
                          capture_output=True, text=True, env=env)
    assert proc.returncode in (0, 1), proc.stderr
    return json.loads(proc.stdout), proc.returncode


def test_the_writer_puts_the_seal_beside_the_holdout_and_they_agree():
    seal = _seal()
    doc = _index(seal)
    assert doc["meta"]["seal"] == seal              # the same values report.json carries
    assert doc["holdout"]["start"] == seal["holdout_start"]
    assert doc["holdout"]["end"] == seal["holdout_end"]
    assert performance.holdout_of(doc)["conflict"] is None


def test_a_run_with_no_seal_writes_no_meta_seal():
    meta = {"data_source": "sip", "holdout_start": "2025-12-12"}
    doc = IDX.build([_Day("2025-11-03")], meta=meta, declared=["V0"])
    assert "meta" not in doc
    assert doc["holdout"]["start"] == "2025-12-12"


def test_an_index_as_995ca53_wrote_it_passes_the_check(tmp_path):
    """The smoke run's shape: `holdout` at the top, no `meta`. It passes as it is, with no rerun."""
    doc = _index(_seal())
    doc.pop("meta")
    v, rc = _check(doc, tmp_path)
    assert rc == 0 and v["ok"] is True, v["errors"]
    assert v["holdout"]["start"] == "2025-12-12"


def test_the_old_shape_is_still_cross_checked_against_the_seal_file(tmp_path):
    doc = _index(_seal())
    doc.pop("meta")
    root = tmp_path / "root"
    root.mkdir()
    (root / "HOLDOUT-SEAL.json").write_text(json.dumps(
        {"rules_sha256": SHA, "holdout_start": "2025-12-15", "holdout_end": "2026-12-11"}))
    v, rc = _check(doc, tmp_path, seal_dir=root)
    assert rc == 1 and any("2025-12-15" in e for e in v["errors"]), v


def test_the_old_shape_against_the_seal_file_it_came_from_passes(tmp_path):
    doc = _index(_seal())
    doc.pop("meta")
    root = tmp_path / "root"
    root.mkdir()
    (root / "HOLDOUT-SEAL.json").write_text(json.dumps(
        {"rules_sha256": SHA, "holdout_start": "2025-12-12", "holdout_end": "2026-12-11"}))
    v, rc = _check(doc, tmp_path, seal_dir=root)
    assert rc == 0 and v["ok"], v["errors"]


def test_two_copies_that_disagree_are_still_refused(tmp_path):
    doc = _index(_seal())
    doc["meta"]["seal"]["holdout_start"] = "2025-12-15"
    v, rc = _check(doc, tmp_path)
    assert rc == 1 and any("disagree" in e for e in v["errors"]), v


def test_a_meta_seal_without_the_holdout_is_refused(tmp_path):
    doc = _index(_seal())
    doc.pop("holdout")
    v, rc = _check(doc, tmp_path)
    assert rc == 1 and any("`meta.seal` but not `holdout`" in e for e in v["errors"]), v


def test_the_development_window_still_may_not_reach_the_boundary(tmp_path):
    doc = _index(_seal(), days=("2025-12-11", "2025-12-12"))
    v, rc = _check(doc, tmp_path)
    assert rc == 1 and any("inside the holdout window" in e for e in v["errors"]), v


def test_tonights_sequence_seal_unseal_run_checks_clean_on_both_reports(tmp_path):
    """Seal, open with the frozen rules' hash through holdout.unseal, run: both indexes pass, read
    against the seal at the data root, as the box runs it (PORTAL_SEAL_DIR is the data root)."""
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    assert cli.main(["--store", root, "--out", str(tmp_path / "sealed"), "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    sealed = json.load(open(tmp_path / "sealed" / "index.json"))
    assert sealed["meta"]["seal"]["holdout_start"] == BOUNDARY
    v, rc = _check(sealed, tmp_path / "sealed", seal_dir=root)
    assert rc == 0, v["errors"]

    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    out = tmp_path / "final"
    assert cli.main(["--store", root, "--out", str(out), "--rules", str(rules)]) == 0
    for part in (out, out / "holdout"):
        doc = json.load(open(part / "index.json"))
        rep = json.load(open(part / "report.json"))
        assert doc["meta"]["seal"] == rep["meta"]["seal"]
        v, rc = _check(doc, part, seal_dir=root)
        assert rc == 0 and v["ok"], (str(part), v["errors"])
        # and as 995ca53 wrote it, with no meta.seal, the same file passes too
        doc.pop("meta")
        v, rc = _check(doc, part, seal_dir=root)
        assert rc == 0 and v["ok"], (str(part), v["errors"])


def test_git_that_cannot_answer_is_not_a_refusal(tmp_path):
    """A commit git does not hold (a tree with no repository, or a seal commit from another clone)
    is not "does not descend": only git's own 'not an ancestor' answer refuses the index."""
    meta = {"trees": {"replay": {"commit": "a" * 40, "tree": "b" * 40}},
            "seal": {"commit": "c" * 40, "rules_sha256": SHA}}
    p = IDX.provenance(meta, root=str(tmp_path))
    assert p["sealed"]["commit"] == "c" * 40 and p["run"]["commit"] == "a" * 40


def test_tree_commits_falls_back_to_the_deploy_record(tmp_path):
    """The box's smoke report said "replay tree not recorded": git refused the served tree. When
    git cannot answer, DEPLOYED names the commit, and the header says which record it read."""
    (tmp_path / "DEPLOYED").write_text("commit %s\nbranch main\ntree_hash %s\n" % ("9" * 40, "8" * 40))
    got = cli.tree_commits(str(tmp_path))
    assert got == {"commit": "9" * 40, "tree": "8" * 40, "dirty": None, "source": "DEPLOYED"}
    from monday.replay import report as R
    text = R._trees_and_seal({"trees": {"replay": got}})
    assert "replay tree 999999999999 (from DEPLOYED" in text


def test_tree_commits_with_neither_git_nor_a_deploy_record_says_not_recorded(tmp_path):
    assert cli.tree_commits(str(tmp_path)) == {"commit": None, "tree": None, "dirty": None}


@pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
                    reason="no git")
def test_tree_commits_reads_a_repository(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "f").write_text("x")
    subprocess.run(["git", "-C", str(tmp_path), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-qm", "x"], check=True)
    got = cli.tree_commits(str(tmp_path))
    assert set(got) == {"commit", "tree", "dirty"} and len(got["commit"]) == 40 and got["dirty"] == 0


def _opened_index(days=("2025-12-12", "2025-12-15")):
    """What 995ca53 writes when one invocation opens the holdout with --unseal and replays it:
    `unsealed` and `rules_frozen` true, `rules_final` false (derived before the unseal)."""
    doc = _index(_seal(unsealed=True), days=days)
    doc["holdout"]["rules_final"] = False
    doc.pop("meta")
    assert doc["holdout"]["unsealed"] and doc["holdout"]["rules_frozen"]
    return doc


def test_a_run_that_unseals_in_the_same_invocation_writes_rules_final_true(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    assert cli.main(["--store", root, "--out", str(tmp_path / "sealed"), "--rules", str(rules),
                     "--holdout-start", BOUNDARY]) == 0
    out = tmp_path / "final"
    assert cli.main(["--store", root, "--out", str(out), "--rules", str(rules),
                     "--unseal", rules_sha256(str(rules))]) == 0
    for part in (out, out / "holdout"):
        doc = json.load(open(part / "index.json"))
        assert doc["holdout"]["rules_final"] is True, doc["holdout"]
        v, rc = _check(doc, part, seal_dir=root)
        assert rc == 0 and v["ok"], (str(part), v["errors"])


def test_an_opened_holdout_index_from_995ca53_passes_against_the_opened_seal(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "HOLDOUT-SEAL.json").write_text(json.dumps(
        {"rules_sha256": SHA, "holdout_start": "2025-12-12", "holdout_end": "2026-12-11",
         "unsealed": True, "unseals": [{"at": "2026-12-16T04:00:00Z", "reason": "cli"}]}))
    v, rc = _check(_opened_index(), tmp_path, seal_dir=root)
    assert rc == 0 and v["ok"], v["errors"]
    assert v["holdout"]["rules_final"] is True


def test_an_opened_holdout_index_against_a_sealed_seal_file_is_refused(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "HOLDOUT-SEAL.json").write_text(json.dumps(
        {"rules_sha256": SHA, "holdout_start": "2025-12-12", "holdout_end": "2026-12-11",
         "unsealed": False}))
    v, rc = _check(_opened_index(), tmp_path, seal_dir=root)
    assert rc == 1 and any("records it sealed" in e for e in v["errors"]), v


def test_unsealed_without_frozen_rules_is_not_final(tmp_path):
    doc = _opened_index()
    doc["holdout"]["rules_frozen"] = False
    v, rc = _check(doc, tmp_path)
    assert rc == 1 and any("inside the holdout window" in e for e in v["errors"]), v
