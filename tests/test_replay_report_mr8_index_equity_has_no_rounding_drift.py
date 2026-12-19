"""MR8: the index's running equity is the report's independent final, to the cent (no rounding drift).

out/index.json carries each book's end_equity per session; report.md carries the same account's
independent final. The index added each session's P&L AFTER rounding it to the cent, so the running
sum drifted from the exact total by up to half a cent a session - up to about $6 over 1,250 sessions -
and the two files published two different numbers for one account.

Hand check, V0 earning 0.004 on each of three sessions:
    exact total 0.012, so the end equity is round(100,000.012, 2) = 100,000.01 in both files.
    Rounded first, each session's 0.004 became 0.00 and the index ended at 100,000.00.
The per-session P&L the index prints stays rounded (0.00); only the running equity is exact.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R, index as IDX, report as RPT  # noqa: E402

DAYS = ["2025-01-02", "2025-01-03", "2025-01-06"]


def _results():
    out = []
    for d in DAYS:
        r = R.DayResult(d)
        r.trades = [{"book": "V0", "symbol": "AAA", "pnl": 0.004, "risk": 130.0, "r": 0.004 / 130.0,
                     "kind": "time", "ambiguous": False, "offset_over_r": 0.0}]
        r.entries, r.ambiguous, r.decisions = [], 0, []
        out.append(r)
    return out


def test_the_index_and_the_report_end_on_the_same_cent():
    results = _results()
    idx = IDX.build(results, meta={"data_source": "sip"})
    last = idx["days"][-1]["books"]["V0"]
    rpt = RPT.build(results)
    assert rpt["curves"]["V0"]["independent_final"] == pytest.approx(100000.01, abs=1e-6)
    assert last["end_equity"] == pytest.approx(100000.01, abs=1e-6)
    assert last["pnl"] == pytest.approx(0.0)
