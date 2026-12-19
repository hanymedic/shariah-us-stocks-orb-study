"""A2B-47: a shard's QQQ day was measured against the previous close in that shard.

`--shard i/n` takes every n-th session, so a shard's sessions are not adjacent in the calendar: its
"previous close" is n sessions back, and every per-day move it recorded was really a multi-session
move. `merge()` then unioned those maps, so an interleaved run compounded a series of jumps and
reported both §11.5 figures - the full QQQ return and the return on the deployment - wrong. The
endpoints came from shard zero as well, so the buy-and-hold figure ended on a price from the middle
of the run.

The existing merge test builds `qqq_daily_returns` in advance and gives each shard a contiguous
group, so the series it compares is one no shard ever computes. This test drives the producer: the
same four days through `note_qqq_day`, once in one meta and once as two interleaved shards, and
compares the merged series and the §11.5 block against the single-process run field by field.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from monday.replay import cli as C          # noqa: E402
from monday.replay import report as RPT     # noqa: E402
from test_replay_merge_matches_one_process import _result   # noqa: E402

DAYS = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]
# the auditor's four dates: opened at 100, 110, 120, 130 and closed one higher
OPENS = [100.0, 110.0, 120.0, 130.0]
CLOSES = [101.0, 111.0, 121.0, 131.0]


def _bars(o, c):
    """QQQ's day as `note_qqq_day` reads it: the first bar's open and the last bar's close."""
    return [{"i": 0, "o": o, "c": o}, {"i": 1, "o": o, "c": c}]


def _single_process_meta(deployment=0.2):
    """One process over all four days, with the same deployment each shard records."""
    meta = {}
    for k, day in enumerate(DAYS):
        C.note_qqq_day(meta, day, _bars(OPENS[k], CLOSES[k]))
    meta["deployment"] = {"V0": {d: deployment for d in DAYS}}
    return meta


def _shard_meta(positions, deployment=0.2):
    meta = {}
    for k in positions:
        C.note_qqq_day(meta, DAYS[k], _bars(OPENS[k], CLOSES[k]))
    meta["sessions_run"] = len(positions)
    meta["deployment"] = {"V0": {DAYS[k]: deployment for k in positions}}
    return meta


def _write_shard(out, idx, positions):
    doc = C._dump([_result(DAYS[k], 10.0) for k in positions], [])
    doc["meta"] = _shard_meta(positions)
    with open(os.path.join(out, "shard-%d.json" % idx), "w") as f:
        json.dump(doc, f, default=str)


def test_two_interleaved_shards_report_the_qqq_series_of_one_process(tmp_path):
    one = _single_process_meta()
    out = str(tmp_path)
    # interleaved, which is what `--shard i/n` selects: 0 and 2 in one shard, 1 and 3 in the other
    _write_shard(out, 0, [0, 2])
    _write_shard(out, 1, [1, 3])
    doc, _md = C.merge(out, 2, {})
    got = doc["meta"]["qqq_daily_returns"]

    assert sorted(got) == DAYS, sorted(got)
    for day in DAYS:
        assert got[day] == pytest.approx(one["qqq_daily_returns"][day]), (
            "%s: the merged run says %.4f%%, one process says %.4f%%"
            % (day, got[day] * 100.0, one["qqq_daily_returns"][day] * 100.0))


def test_the_endpoints_are_the_runs_own_first_open_and_last_close(tmp_path):
    out = str(tmp_path)
    _write_shard(out, 0, [0, 2])
    _write_shard(out, 1, [1, 3])
    doc, _md = C.merge(out, 2, {})
    meta = doc["meta"]
    assert meta["qqq_first_open"] == pytest.approx(OPENS[0]), meta.get("qqq_first_open")
    assert meta["qqq_last_close"] == pytest.approx(CLOSES[-1]), (
        "the buy-and-hold figure ended on shard zero's last close, not the run's")


def test_the_section_11_5_block_is_the_same_after_sharding(tmp_path):
    one = _single_process_meta()
    out = str(tmp_path)
    _write_shard(out, 0, [0, 2])
    _write_shard(out, 1, [1, 3])
    doc, _md = C.merge(out, 2, {})
    a = RPT.qqq_block(one, ["V0"])
    b = RPT.qqq_block(doc["meta"], ["V0"])
    assert b["days"] == a["days"] == len(DAYS)
    assert b["full_return_pct"] == pytest.approx(a["full_return_pct"]), (b, a)
    assert b["per_book"]["V0"]["deployed_return_pct"] == pytest.approx(
        a["per_book"]["V0"]["deployed_return_pct"]), (b, a)
