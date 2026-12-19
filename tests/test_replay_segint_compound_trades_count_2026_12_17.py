"""SEGINT: the merge cuts a compounded pass whose `trades` is a count (17 December 2026).

`CompoundRun.block()` writes `books[name].trades` as an int (A2B-52), and every `compound.json` on the
box holds that shape. `segment()` (MR12) cut `trades` as a list of records, so the box's first merge
of a run with a compounded pass stopped at `_cut("development")` with "'int' object is not
iterable". No test sent a real block through the cut. These do: the block is made by
`CompoundRun` itself, written and read back the way the merge reads it, and cut by `write_reports`
into the development report and the holdout report.
"""
import json
import os

import pytest

from monday.replay import books as B
from monday.replay import cli
from monday.replay import compound as C
from monday.replay import engine as R

from tests.test_replay_report_mr12_max_drawdown_on_each_part import S, T, _results

DEV = ["2025-12-08", "2025-12-09", "2025-12-10"]
HOLD = ["2025-12-12", "2025-12-15", "2025-12-16"]
KINDS = [T, S, S, S, T, None]


def _box_block(tmp_path):
    """The pass as the box writes it: CompoundRun over six sessions, through compound.json."""
    by_day = dict(zip(DEV + HOLD, _results(DEV + HOLD, KINDS)))

    def simulate(day, _bars, _history, **_kw):
        return by_day[str(day)]
    run = C.CompoundRun([B.BOOKS[0]], simulate=simulate)
    for d in DEV + HOLD:
        run.day(d, {}, {}, {})
    path = C.write(run.block(), os.path.join(str(tmp_path), "compound.json"))
    block = C.load(path)
    assert isinstance(block["books"]["V0"]["trades"], int) and block["books"]["V0"]["trades"] == 5
    return block


def test_segment_cuts_a_block_whose_trades_is_a_count(tmp_path):
    block = _box_block(tmp_path)
    dev = C.segment(block, lambda d: d < "2025-12-12")
    hold = C.segment(block, lambda d: d >= "2025-12-12")
    assert dev["books"]["V0"]["trades"] == 3
    assert hold["books"]["V0"]["trades"] == 2
    assert dev["books"]["V0"]["equity"][0] == pytest.approx(100000.0)
    assert hold["books"]["V0"]["equity"][0] == pytest.approx(dev["books"]["V0"]["equity"][-1])
    assert len(hold["books"]["V0"]["equity"]) == len(HOLD) + 1


def test_a_count_with_nothing_per_session_is_no_number():
    block = {"days": DEV, "books": {"V0": {"equity": [1.0, 2.0, 3.0, 4.0], "trades": 7}}}
    assert C.segment(block, lambda d: d >= "2025-12-09")["books"]["V0"]["trades"] is None


def test_an_older_block_with_trade_records_is_still_cut_by_day():
    block = {"days": DEV, "books": {"V0": {"equity": [1.0, 2.0, 3.0, 4.0],
                                           "trades": [{"day": DEV[0]}, {"day": DEV[2]}]}}}
    assert C.segment(block, lambda d: d >= DEV[1])["books"]["V0"]["trades"] == [{"day": DEV[2]}]


def test_the_merge_writes_both_reports_from_the_box_shaped_pass(tmp_path):
    block = _box_block(tmp_path)
    results = _results(DEV + HOLD, KINDS)
    bound = _results(DEV + HOLD, KINDS)
    meta = {"holdout_start": "2025-12-12", "seal": {"unsealed": True}, "account_names": []}
    cli.write_reports(str(tmp_path), results, bound, meta, block)
    dev = json.load(open(os.path.join(str(tmp_path), "report.json")))["curves"]["V0"]
    hold = json.load(open(os.path.join(str(tmp_path), "holdout", "report.json")))["curves"]["V0"]
    assert dev["compounded_sessions"] == 3 and hold["compounded_sessions"] == 3
    assert dev["compounded_start"] == pytest.approx(100000.0)
    assert hold["compounded_start"] == pytest.approx(dev["compounded_final"])
    assert dev["compounded_max_drawdown_usd"] == pytest.approx(-279.95, abs=0.005)
    assert hold["compounded_max_drawdown_usd"] == pytest.approx(-139.97, abs=0.005)
    assert R.DayResult is not None
