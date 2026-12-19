"""16 December 2026 (SHARDMEM): the shards of the five-year run grew past the compounded pass.

The second full run, on a9f709d, lost shard 1 to the kernel at 3.54 GB after 13 sessions; the three
others were at 2.8 GB after 33 sessions and still growing, while the compounded pass held flat at
2.5 GB. The compounded pass keeps a few numbers a session. A shard kept both of a session's results
whole until its report: every decision row (entry_unfilled, entry_refused, exit, ...), every entry of
the target-first run, and the per-minute deployment series it had already folded into the meta. The
merge then read all of that back for every session of the run.

After a session the results now keep what the report, the index and the merge read (`keep_for_report`).
These tests hold that nothing anybody reads changed: a one-process run and a sharded run with its merge
write the same files, to the byte, as the run that kept everything, and the kinds kept are the kinds
the report and the index read.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli, holdout                                    # noqa: E402
from monday.replay.gate import rules_sha256                               # noqa: E402
import test_replay_missed_book_streamed_2026_12_16 as STREAMED            # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY   # noqa: E402

SHARD_FILE = re.compile(r"(^|/)shard-\d+\.json$")
# the one field that names when a file was written, not what the run found
STAMP = re.compile(rb'"generated_at": "[^"]*"')


def _keep_all(res, bound=False):
    return res


def _files(out):
    got = {}
    for base, _dirs, names in os.walk(out):
        for n in names:
            p = os.path.join(base, n)
            rel = os.path.relpath(p, out)
            if SHARD_FILE.search(rel):
                continue
            got[rel] = STAMP.sub(b'"generated_at": ""', open(p, "rb").read())
    return got


def _same(want, got):
    assert sorted(got) == sorted(want)
    for rel in want:
        assert got[rel] == want[rel], rel


def test_a_one_process_run_writes_the_same_files(tmp_path, monkeypatch):
    store = STREAMED._store_on_disk(str(tmp_path / "store"))
    days = store.days[21:]
    ref, new = str(tmp_path / "ref"), str(tmp_path / "new")
    with monkeypatch.context() as m:
        m.setattr(cli, "keep_for_report", _keep_all)
        cli.run(days, store, ref, dict(STREAMED.META), quiet=True)
        ref_results, ref_bound = cli._last
    cli.run(days, store, new, dict(STREAMED.META), quiet=True)
    results, bound = cli._last
    _same(_files(ref), _files(new))
    # the run did have rows to drop, so the comparison above compared something
    assert sum(len(r.decisions) for r in ref_results) > sum(len(r.decisions) for r in results)
    assert any(r.entries for r in ref_bound) and not any(r.entries for r in bound)
    assert [r.entries for r in results] == [r.entries for r in ref_results]
    assert [r.trades for r in bound] == [r.trades for r in ref_bound]
    for r in results + bound:
        assert all(cli._read_decision(d) for d in r.decisions)
        assert r.deployment == {}


def _unsealed(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    base = ["--store", root, "--rules", str(rules), "--holdout-start", BOUNDARY]
    assert cli.main(base + ["--out", str(tmp_path / "seal-run")]) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    return base


def _sharded(base, out):
    for i in range(2):
        assert cli.main(base + ["--out", out, "--shard", "%d/2" % i]) == 0
    assert cli.main(["--out", out, "--merge", "2", "--holdout-start", BOUNDARY]) == 0


def test_a_sharded_run_and_its_merge_write_the_same_files(tmp_path, monkeypatch):
    base = _unsealed(tmp_path)
    ref, new = str(tmp_path / "ref"), str(tmp_path / "new")
    with monkeypatch.context() as m:
        m.setattr(cli, "keep_for_report", _keep_all)
        _sharded(base, ref)
    _sharded(base, new)
    want, got = _files(ref), _files(new)
    assert "report.md" in want and os.path.join("holdout", "report.md") in want
    _same(want, got)
    for i in range(2):
        ref_doc = json.load(open(os.path.join(ref, "shard-%d.json" % i)))
        new_doc = json.load(open(os.path.join(new, "shard-%d.json" % i)))
        assert new_doc["meta"] == ref_doc["meta"]
        for key in ("results", "bound"):
            assert [r["trades"] for r in new_doc[key]] == [r["trades"] for r in ref_doc[key]]
        assert [r["entries"] for r in new_doc["results"]] == [r["entries"] for r in ref_doc["results"]]


def test_the_kinds_kept_are_the_kinds_read():
    """A new reader of a decision kind must add it to READ_DECISION_KINDS, or a shard drops its rows."""
    read = set()
    for mod in ("report.py", "index.py"):
        src = open(os.path.join(ROOT, "monday", "replay", mod)).read()
        read |= set(re.findall(r"""get\(["']kind["']\)\s*==\s*["'](\w+)["']""", src))
        read |= set(re.findall(r"""get\(["']event["']\)\s*==\s*["'](\w+)["']""", src))
    assert read, "the pattern found no reader: the guard would pass on nothing"
    assert read <= set(cli.READ_DECISION_KINDS), read - set(cli.READ_DECISION_KINDS)
