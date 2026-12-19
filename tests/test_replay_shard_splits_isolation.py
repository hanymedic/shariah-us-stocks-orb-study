"""A shard writes its own splits log, never the run's.

The five-year run is four or five processes against one --out directory. Every one of them wrote
splits_applied.jsonl at the same path, so several processes truncated and rewrote one file at once.
The merge rewrites the run's file from the shard metas, which is why the final artifact was right
and the hazard was invisible: only a concurrent run that nobody watches would ever show it.
"""
import json
import os

from monday.replay import cli


def _store_on_disk(root):
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"])
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    return root


def test_a_shard_writes_its_own_splits_log_and_not_the_runs(tmp_path):
    root = _store_on_disk(str(tmp_path / "store"))
    out = str(tmp_path / "out")
    rc = cli.main(["--store", root, "--out", out, "--shard", "0/2", "--no-session-calendar",
                   "--no-holdout"])
    assert rc == 0
    assert os.path.exists(os.path.join(out, "splits_applied-shard-0.jsonl"))
    assert not os.path.exists(os.path.join(out, "splits_applied.jsonl")), \
        "a shard wrote the run's splits log; concurrent shards would truncate each other"
    meta = json.load(open(os.path.join(out, "shard-0.json")))["meta"]
    assert meta["splits_applied_file"] == "splits_applied-shard-0.jsonl", meta["splits_applied_file"]
