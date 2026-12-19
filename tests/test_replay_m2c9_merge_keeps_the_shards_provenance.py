"""M2-C9: the merged report states the rules and the boundary the shards ran under.

SPEC §11.5 and §11.9: the report and the index say which rules produced the number, whether the
holdout was bounded and whether the coverage gate cleared the run. The merge built its meta as
`dict(shard meta, **merge meta)`, and the merge invocation's own meta always carries `rules_sha: None`
(unless --rules is typed again at the merge), `holdout_unbounded: False` and `no_coverage_gate: False`.
So a sharded run reported no rules hash, a scratch run with no boundary (--no-holdout) was indexed as a
bounded one, and a run that skipped the gate was reported as gated - each the opposite of what the
shards did.

Hand check on the four-session fixture, two shards run with --rules R, --no-holdout and
--no-coverage-gate: the merged report's meta must carry sha256(R), holdout_unbounded true and
no_coverage_gate true; a merge typed with other rules is refused.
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

from monday.replay import cli, holdout                                 # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk   # noqa: E402


def _shards(tmp_path):
    root = _store_on_disk(tmp_path)
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"execution": {"entry_window_sec": 10}}))
    out = str(tmp_path / "out")
    for i in range(2):
        assert cli.main(["--store", root, "--out", out, "--no-holdout", "--no-coverage-gate",
                         "--rules", str(rules), "--shard", "%d/2" % i]) == 0
    return out, str(rules)


def test_the_merged_meta_names_the_shards_rules_and_boundary(tmp_path):
    out, rules = _shards(tmp_path)
    assert cli.main(["--out", out, "--merge", "2"]) == 0
    meta = json.load(open(os.path.join(out, "report.json")))["meta"]
    assert meta["rules_sha"] == holdout.rules_sha256(rules), meta.get("rules_sha")
    assert meta["holdout_unbounded"] is True, meta.get("holdout_unbounded")
    assert meta["no_coverage_gate"] is True, meta.get("no_coverage_gate")


def test_a_merge_under_other_rules_is_refused(tmp_path):
    out, _rules = _shards(tmp_path)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"execution": {"entry_window_sec": 20}}))
    with pytest.raises(SystemExit):
        cli.main(["--out", out, "--merge", "2", "--rules", str(other)])
