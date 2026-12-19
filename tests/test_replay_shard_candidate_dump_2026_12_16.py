"""16 December 2026 (CAND): the shards shared one candidate-dump folder, and the merge kept shard 0's counts.

The dump's files are named by year alone (candidates-2022.jsonl.gz, bars-2022.jsonl.gz). Every shard
of the five-year run was given the same --candidate-dump folder, so each opened the same files for
writing and truncated the others'; run two at a time, the second wave would have emptied the first's.
And the merge carried shard 0's meta, so the merged report stated a quarter of the run's candidate
rows. Each shard now writes under its own folder, and the merge states the counts of every shard.
"""
import gzip
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli                                             # noqa: E402
from test_replay_shard_keeps_what_the_report_reads_2026_12_16 import _unsealed   # noqa: E402

COUNTS = ("rows", "days", "by_year", "years", "by_day")


def _rows(folder):
    n = 0
    for name in sorted(os.listdir(folder)):
        if name.startswith("candidates-"):
            with gzip.open(os.path.join(folder, name), "rt") as f:
                n += sum(1 for _ in f)
    return n


def test_each_shard_writes_its_own_files_and_the_merge_counts_them_all(tmp_path):
    base = _unsealed(tmp_path)
    one = str(tmp_path / "one")
    assert cli.main(base + ["--out", one, "--candidate-dump", os.path.join(one, "cand")]) == 0
    want = json.load(open(os.path.join(one, "report.json")))["meta"]["candidate_dump"]
    sharded = str(tmp_path / "sharded")
    dump = os.path.join(sharded, "cand")
    for i in range(2):
        assert cli.main(base + ["--out", sharded, "--candidate-dump", dump, "--shard", "%d/2" % i]) == 0
    assert cli.main(["--out", sharded, "--merge", "2", "--holdout-start", "2025-02-03"]) == 0
    # no file at the top of the folder: every shard wrote under its own
    assert sorted(os.listdir(dump)) == ["shard-0", "shard-1"]
    assert _rows(os.path.join(one, "cand")) == (_rows(os.path.join(dump, "shard-0"))
                                                + _rows(os.path.join(dump, "shard-1")))
    got = json.load(open(os.path.join(sharded, "report.json")))["meta"]["candidate_dump"]
    assert want.get("rows"), "the fixture wrote no candidate rows, so the test compares nothing"
    for key in COUNTS:
        assert got.get(key) == want.get(key), key
    assert all(name.startswith(("shard-0/", "shard-1/")) for name in got["files"])


def test_a_shard_without_a_dump_leaves_the_merge_without_one():
    assert cli.merged_candidate_dump([{}, {}]) is None
