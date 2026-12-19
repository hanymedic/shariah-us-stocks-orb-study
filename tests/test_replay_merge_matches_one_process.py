"""The merged report must say what a single-process run says.

`merge()` took shard 0's meta wholesale and re-summed a named list. `qqq_daily_returns` and `deployment`
are built per shard over the sessions that shard ran, so a merged run's QQQ block was computed on shard
0's sessions only - the §11.5 benchmark comparison wrong by about the shard factor. The same round trip
also dropped the day-level counters (`no_bid_exits` printed by the report when non-zero, `no_quote_exits`,
`quote_defect_exits`).

The test is the one that would have caught it: the same days through one process and through two shards
merged, compared field by field.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli as C          # noqa: E402
from monday.replay import engine as E       # noqa: E402

DAYS = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]


def _result(day, pnl):
    r = E.DayResult(day)
    r.trades = []
    r.entries = []
    r.decisions = []
    r.no_bid_exits = 3 if day == DAYS[0] else 0
    r.no_quote_exits = 1
    r.quote_defect_exits = 2
    r.flat_i = 379
    return r


def _meta_for(days):
    # keyed by the day itself, so a shard's slice carries the same value a single process would give
    return {"data_source": "sip",
            "qqq_daily_returns": {d: 0.001 * (DAYS.index(d) + 1) for d in days},
            "deployment": {"V0": {d: 0.5 for d in days}}}


def _write_shard(out, idx, days):
    doc = C._dump([_result(d, 10.0) for d in days], [])
    doc["meta"] = dict(_meta_for(days), sessions_run=len(days))
    p = os.path.join(out, "shard-%d.json" % idx)
    with open(p, "w") as f:
        json.dump(doc, f)
    return p


def test_two_shards_merged_give_the_same_meta_as_one_process(tmp_path, monkeypatch):
    out = str(tmp_path)
    _write_shard(out, 0, DAYS[:2])
    _write_shard(out, 1, DAYS[2:])
    # the merge writes a report and an index; keep them in the temp dir
    doc, md = C.merge(out, 2, {})
    meta = doc["meta"]

    one = _meta_for(DAYS)
    assert sorted(meta["qqq_daily_returns"]) == DAYS, sorted(meta["qqq_daily_returns"])
    assert meta["qqq_daily_returns"] == one["qqq_daily_returns"]
    assert sorted(meta["deployment"]["V0"]) == DAYS, sorted(meta["deployment"]["V0"])
    assert meta["deployment"] == one["deployment"]
    # and the §11.5 block sees all four sessions, not shard 0's two
    assert doc["qqq"]["days"] == len(DAYS), doc["qqq"]


def test_the_day_counters_survive_the_round_trip(tmp_path):
    out = str(tmp_path)
    p = _write_shard(out, 0, DAYS[:2])
    results, _bound = C._load(p)
    assert results[0].no_bid_exits == 3 and results[0].no_quote_exits == 1
    assert results[0].quote_defect_exits == 2
    assert results[1].no_bid_exits == 0


def test_the_missed_block_is_rebuilt_over_the_whole_run(tmp_path):
    """The §9 missed book is a property of the run: a shard's copy says "4 of 8 sessions" for a run of 8."""
    out = str(tmp_path)

    def shard(idx, days):
        results = []
        for d in days:
            r = _result(d, 0.0)
            r.missed_rows = [{"book": "V0", "symbol": "SYM00", "i": 20, "day": d, "group": "ran",
                              "return_pct": 0.1, "exit": "time", "b_pct": 0.1, "b_exit": "time",
                              "b_ambiguous": False, "limit": 100.0}]
            results.append(r)
        doc = C._dump(results, [])
        # a shard's meta carries the run-level blocks computed from its own slice, as run() does
        doc["meta"] = dict(_meta_for(days), sessions_run=len(days),
                           development_last_day=days[-1])
        p = os.path.join(out, "shard-%d.json" % idx)
        with open(p, "w") as f:
            json.dump(doc, f)

    shard(0, DAYS[:2])
    shard(1, DAYS[2:])
    doc, _md = C.merge(out, 2, {})
    missed = doc["meta"]["missed"]
    assert missed["sessions_seen"] == len(DAYS), missed.get("sessions_seen")
    # the gate's denominator is §9's ten-session minimum; its numerator is the run's sessions
    assert "closed: %d of 10 sessions" % len(DAYS) in missed["a"]["gate"], missed["a"]["gate"]
    assert doc["meta"]["development_last_day"] == DAYS[-1]
