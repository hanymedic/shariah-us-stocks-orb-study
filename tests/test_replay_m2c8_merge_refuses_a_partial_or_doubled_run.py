"""M2-C8: the merge refuses a run whose shards miss a day, repeat one, or ran under other parameters.

SPEC §11.7: "The day list comes from the store's `days.json`. `--day`, `--days`, `--start` and
`--limit` select from it." A sharded run is that list split by `--shard i/n`, and `--merge n` puts it
back. The merge read shard-0 .. shard-(n-1) and concatenated them with no check that they were the
run's list, once each:
  - `--merge 1` after a two-shard run reported half the sessions as the whole run;
  - a shard file present twice (a re-run copied over another index) counted its days twice;
  - shards run under different rules (the §9.3 window, the declared latency, the sealed rules) were
    pooled into one number; only the arrival delay was checked.

Hand check on the four-session fixture (02-01 .. 02-04), --shard 0/2 = {02-01, 02-03},
--shard 1/2 = {02-02, 02-04}:
    --merge 2                    -> 4 sessions, each once
    --merge 1                    -> refused (02-02 and 02-04 are not in the merge)
    shard-1 replaced by shard-0  -> refused (02-01 and 02-03 twice)
    shard-1 run at 20 s, shard-0 at 10 s -> refused
"""
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli                                         # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk  # noqa: E402


def _rules(tmp_path, window):
    p = tmp_path / ("rules-%d.json" % window)
    p.write_text(json.dumps({"execution": {"entry_window_sec": window}}))
    return str(p)


def _shards(tmp_path, windows=(10, 10)):
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out")
    for i, w in enumerate(windows):
        assert cli.main(["--store", root, "--out", out, "--no-holdout", "--rules",
                         _rules(tmp_path, w), "--shard", "%d/2" % i]) == 0
    return out


def _sessions(out):
    return json.load(open(os.path.join(out, "report.json")))["meta"]["sessions_run"]


def test_the_whole_merge_has_every_session_once(tmp_path):
    out = _shards(tmp_path)
    assert cli.main(["--out", out, "--merge", "2"]) == 0
    assert _sessions(out) == 4


def test_a_merge_that_leaves_a_shard_out_is_refused(tmp_path):
    out = _shards(tmp_path)
    with pytest.raises(SystemExit):
        cli.main(["--out", out, "--merge", "1"])


def test_a_shard_present_twice_is_refused(tmp_path):
    out = _shards(tmp_path)
    shutil.copy(os.path.join(out, "shard-0.json"), os.path.join(out, "shard-1.json"))
    with pytest.raises(SystemExit):
        cli.main(["--out", out, "--merge", "2"])


def test_shards_under_two_windows_are_refused(tmp_path):
    out = _shards(tmp_path, windows=(10, 20))
    with pytest.raises(SystemExit):
        cli.main(["--out", out, "--merge", "2"])
