"""EA-64 row 11: a deferred in-play set leaves a data_gap row, not only a preopen line.

`_inplay_fn` deferred the 09:35 declaration when no name had a bar in the 09:30-09:34 window, wrote
`inplay_deferred` to preopen.jsonl and returned `lambda sym: False`. Nothing went to data_gap, which is
the file the evidence reports read, so the names it could not rank vanished without a gap row.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402


def test_a_deferred_in_play_set_writes_one_gap_row_per_name_it_could_not_rank(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    # history exists for these names, so they are names the deferral was supposed to rank
    eng.state["open5_history"] = {"S001": {"mean_open5_volume": 1000.0},
                                  "S002": {"mean_open5_volume": 1000.0}}
    # and no bars at all in the window, which is what defers the declaration
    eng.market.load({}, {}, minute=base.at("09:35"))
    fn = eng._inplay_fn(base.at("09:35"))
    assert fn("S001") is False, "the deferral must still return the not-in-play function"

    path = os.path.join(eng.log_dir, "data_gap.jsonl")
    assert os.path.exists(path), "the deferral left no data_gap file at all"
    rows = [json.loads(x) for x in open(path)]
    gaps = [r for r in rows if r.get("reason") == "no_open5_bar"]
    assert {r["symbol"] for r in gaps} == {"S001", "S002"}, gaps
    assert all(r["minute"] == "09:35" for r in gaps), gaps
    # the preopen line is still there: the deferral is recorded in both files, not moved between them
    pre = [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]
    assert any(r.get("kind") == "inplay_deferred" for r in pre)
