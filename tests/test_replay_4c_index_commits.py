"""4c: the index carries the sealed commit, the run commit, the commits between and the tree.

The reviewer's finding (13 Dec 2026, part 2): the index carried `rules_sha256` and nothing about
the code. Two trees can serve the same rules, so an index that names only the hash cannot say
which code produced the number, and the sealed commit could not be recovered from the file.

The provenance is read from the record that owns each fact: the run commit and tree from the tree
that ran, the sealed commit from the seal (or, for a seal written before it carried one, from the
commit whose rules copy hashes to the sealed sha256). When the two disagree the index refuses.

This test fails at dbb8900 and passes after the fix.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli as C                # noqa: E402
from monday.replay import index as IDX            # noqa: E402


def _git(root, *args):
    return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True,
                          check=True).stdout.strip()


def _commit(root, message):
    subprocess.run(["git", "-C", root, "add", "-A"], check=True)
    subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "-m", message], check=True)
    return _git(root, "rev-parse", "HEAD")


def _repo(tmp_path):
    """A checkout whose rules file is frozen at the first commit, with two commits after it."""
    root = str(tmp_path / "repo")
    os.makedirs(os.path.join(root, "monday"))
    _git(root, "init", "-q")
    rules = os.path.join(root, "monday", "config.json")
    json.dump({"execution": {"decision_latency_declared_sec": 2.0}}, open(rules, "w"))
    sealed = _commit(root, "rules frozen")
    sha = hashlib.sha256(open(rules, "rb").read()).hexdigest()
    open(os.path.join(root, "notes.txt"), "w").write("one\n")
    _commit(root, "second")
    open(os.path.join(root, "notes.txt"), "w").write("two\n")
    run = _commit(root, "third")
    return root, sealed, run, sha


def _meta(root, sealed_commit, sha):
    trees = {"replay": C.tree_commits(root)}
    seal = {"rules_sha256": sha, "holdout_start": "2025-12-12", "unsealed": False,
            "commit": sealed_commit, "tree": _git(root, "rev-parse", "%s^{tree}" % sealed_commit)}
    return {"trees": trees, "seal": seal, "rules_sha": sha}


def test_the_index_carries_the_sealed_commit_the_run_commit_the_between_and_the_tree(tmp_path):
    root, sealed, run, sha = _repo(tmp_path)
    doc = IDX.build([], None, _meta(root, sealed, sha), root=root)
    p = doc["provenance"]
    assert p["sealed"]["commit"] == sealed
    assert p["run"]["commit"] == run
    assert p["run"]["tree"] == _git(root, "rev-parse", "%s^{tree}" % run)
    assert p["sealed"]["tree"] == _git(root, "rev-parse", "%s^{tree}" % sealed)
    assert p["between"]["count"] == 2
    assert [c["subject"] for c in p["between"]["commits"]] == ["third", "second"]
    assert p["sealed"]["rules_sha256"] == sha


def test_a_seal_without_a_commit_is_resolved_from_the_rules_hash_and_says_so(tmp_path):
    root, sealed, run, sha = _repo(tmp_path)
    meta = _meta(root, sealed, sha)
    meta["seal"]["commit"] = None
    meta["seal"]["tree"] = None
    p = IDX.build([], None, meta, root=root)["provenance"]
    assert p["sealed"]["commit"] == sealed
    assert "hashes to the sealed sha256" in p["sealed"]["source"]


def test_a_run_that_does_not_descend_from_the_seal_is_refused(tmp_path):
    root, sealed, run, sha = _repo(tmp_path)
    # a tree that never saw the sealed commit: an orphan branch with the same rules file
    _git(root, "checkout", "-q", "--orphan", "other")
    open(os.path.join(root, "monday", "config.json"), "w").write("{}\n")
    other = _commit(root, "other root")
    meta = _meta(root, sealed, sha)
    meta["trees"]["replay"] = C.tree_commits(root)
    assert meta["trees"]["replay"]["commit"] == other
    with pytest.raises(IDX.ProvenanceError):
        IDX.build([], None, meta, root=root)


def test_the_seal_records_the_commit_it_was_written_from(tmp_path, monkeypatch):
    root, sealed, run, sha = _repo(tmp_path)
    home = str(tmp_path / "home")
    os.makedirs(home)
    rules = os.path.join(root, "monday", "config.json")
    from monday.replay import holdout
    doc = holdout.seal(rules, home, "2025-12-12")
    assert doc["commit"] == run
    assert doc["tree"] == _git(root, "rev-parse", "%s^{tree}" % run)
