"""M2-C7: a sharded run after the unseal carries the holdout days' benchmark and deployment.

SPEC §11.5: after an authorized unseal every invocation replays the holdout too; §11.9: the holdout is
reported apart, with QQQ over the same days. A shard wrote, as its meta, the meta of the report it had
just written - and once a shard holds holdout days that report is the DEVELOPMENT part, whose meta has
been cut to the development days (`_part_meta`): QQQ's opens and closes, the deployment series and the
session count of the holdout days were gone before the merge read them. A one-process run kept them,
so the five-year holdout report, which is always sharded, lost its QQQ comparison.

Hand check on the four-session fixture, boundary 2025-02-03, two shards (0: 02-01, 02-03; 1: 02-02,
02-04): the merged holdout report must carry QQQ closes for exactly 2025-02-03 and 2025-02-04, the same
two closes (and the same daily returns) as the one-process run's holdout report.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli, holdout                                    # noqa: E402
from monday.replay.gate import rules_sha256                               # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY   # noqa: E402


def _unsealed(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    base = ["--store", root, "--rules", str(rules), "--holdout-start", BOUNDARY]
    assert cli.main(base + ["--out", str(tmp_path / "seal-run")]) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    return base


def _hold_meta(out):
    return json.load(open(os.path.join(out, "holdout", "report.json")))["meta"]


def test_the_merged_holdout_report_has_its_own_qqq_days(tmp_path):
    base = _unsealed(tmp_path)
    one = str(tmp_path / "one")
    assert cli.main(base + ["--out", one]) == 0
    sharded = str(tmp_path / "sharded")
    for i in range(2):
        assert cli.main(base + ["--out", sharded, "--shard", "%d/2" % i]) == 0
    assert cli.main(["--out", sharded, "--merge", "2", "--holdout-start", BOUNDARY]) == 0
    want = _hold_meta(one)
    got = _hold_meta(sharded)
    assert sorted(want["qqq_closes"]) == ["2025-02-03", "2025-02-04"], want.get("qqq_closes")
    assert got.get("qqq_closes") == want["qqq_closes"], got.get("qqq_closes")
    assert got.get("qqq_daily_returns") == want["qqq_daily_returns"]
    for book, per_day in (want.get("deployment") or {}).items():
        assert got.get("deployment", {}).get(book) == per_day, book
