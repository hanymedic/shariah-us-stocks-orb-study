"""A2B-48: the benchmark's session ends with the exchange's, not with the last row in the store.

`note_qqq_day` took `bars[-1]["c"]` from the whole QQQ series, and on the half days the store's bars run on
to index 379 on post-close prints. The books stopped at the calendar's close while the comparator kept
trading: the auditor's calendar close of 209 with a later print at 109 turned a 1% session into 9%.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday.replay import cli


def _qqq(closes_by_index):
    return [{"i": i, "o": 100.0, "h": max(c, 100.0), "l": min(c, 100.0), "c": c, "v": 90000}
            for i, c in sorted(closes_by_index.items())]


def test_a_post_close_print_does_not_set_the_session_return():
    bars = _qqq({0: 100.0, 209: 101.0, 230: 109.0})
    meta = {}
    cli.note_qqq_day(meta, "2025-11-28", bars, end_i=209)
    got = meta["qqq_daily_returns"]["2025-11-28"]
    assert got == pytest.approx(0.01), (
        "the benchmark's return used the post-close print: %.4f, not the session's 1%%" % (got,))
    assert meta["qqq_last_close"] == 101.0


def test_the_next_day_still_compounds_from_the_session_close():
    bars = _qqq({0: 100.0, 209: 101.0, 230: 109.0})
    meta = {}
    cli.note_qqq_day(meta, "2025-11-28", bars, end_i=209)
    cli.note_qqq_day(meta, "2025-12-01", _qqq({0: 102.0, 209: 103.02}), end_i=209)
    assert meta["qqq_daily_returns"]["2025-12-01"] == pytest.approx(0.02), meta["qqq_daily_returns"]


def test_a_day_the_calendar_does_not_name_keeps_the_whole_series():
    bars = _qqq({0: 100.0, 209: 101.0, 230: 109.0})
    meta = {}
    cli.note_qqq_day(meta, "2025-11-28", bars, end_i=None)
    assert meta["qqq_last_close"] == 109.0


def test_a_real_run_reports_the_benchmark_to_the_calendar_close(tmp_path):
    """The wiring, not just the function: a half day with post-close prints, run end to end.

    The day's bars run to 389; the calendar says the session closed at 209. The reported benchmark return
    must be the move to bar 209, not to the last row in the store.
    """
    import json
    from monday.replay import synth
    from test_replay_13_5_audit import _store_with_days

    root, days = _store_with_days(tmp_path, 25, calendar={})
    day = days[21]
    cal = {d: 209 for d in days}                      # every session an early close, so the probe is one
    json.dump(cal, open(root / "session-overrides.json", "w"))
    out = str(tmp_path / "out")
    rc = cli.main(["--store", str(root), "--out", out, "--day", day, "--holdout-start", days[23]])
    assert rc == 0
    doc = json.load(open(os.path.join(out, "report.json")))
    meta = doc["meta"]
    qqq = synth.make_day(seed=days.index(day) + 1, symbols=3)["QQQ"]
    expect = qqq[209]["c"] / qqq[0]["o"] - 1.0
    whole = qqq[-1]["c"] / qqq[0]["o"] - 1.0
    assert abs(expect - whole) > 1e-6, "the fixture's post-close prints do not move the price"
    got = meta["qqq_daily_returns"][day]
    assert got == pytest.approx(expect, rel=1e-9), (
        "the reported benchmark return is %r: the session's close gives %r, the last row in the store "
        "gives %r" % (got, expect, whole))
