"""EA-42: the QQQ buy-and-hold figure includes the overnight moves the label claims.

`cli.py` stored `close / open - 1` per session and `report.py` compounded those, under a docstring
that calls the result buy-and-hold from the first session's open to the last session's close.
Compounding open-to-close moves drops every overnight gap in both directions.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli, report      # noqa: E402

# three sessions with an overnight gap up after the first, and a quiet one after the second
DAYS = [("2026-12-01", 100.0, 101.0), ("2026-12-02", 110.0, 111.0), ("2026-12-03", 111.0, 112.0)]


def _meta():
    meta = {}
    for day, o, c in DAYS:
        cli.note_qqq_day(meta, day, [{"o": o, "c": c}])
    return meta


def test_the_full_return_is_the_last_close_over_the_first_open():
    meta = _meta()
    # close to close, not open to close: day two carries the overnight 101 -> 110 gap
    assert round(meta["qqq_daily_returns"]["2026-12-02"], 6) == round(111.0 / 101.0 - 1.0, 6)
    assert meta["qqq_first_open"] == 100.0 and meta["qqq_last_close"] == 112.0
    block = report.qqq_block(meta, [])
    assert block["full_return_pct"] == 12.0, block          # 112.00 over the first open of 100.00
    # the old figure compounded open-to-close moves and would have said 3.06%
    old = (1.01 * (111.0 / 110.0) * (112.0 / 111.0) - 1.0) * 100.0
    assert abs(block["full_return_pct"] - old) > 8.0, (block["full_return_pct"], old)


def test_the_label_and_the_number_agree_on_a_single_session():
    meta = {}
    cli.note_qqq_day(meta, "2026-12-01", [{"o": 100.0, "c": 101.0}])
    block = report.qqq_block(meta, [])
    assert block["full_return_pct"] == 1.0, block
