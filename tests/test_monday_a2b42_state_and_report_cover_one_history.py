"""A2B-42: the account snapshot and the report cover the same history.

`save_state` wrote `"closed": acc.closed[-50:]` while `"realized"` was the full running total, so the
report counted the tail and published the full dollars: 51 one-dollar closes gave realized 51, count 50
and an exit sum of 50. A published P&L whose trade count and exit sum cannot reconcile to it is a number
that cannot be checked.

The snapshot now carries every close, plus `closed_count` and `realized_gross` (the strategy's figure,
without the readiness check's own trade, which EA-16 keeps out of `closed`). The report reads the gross
figure and the count from the snapshot, so the count, the exit sum and the published dollars are one
history. (F8: `realized_net` is that gross after the §6.8 costs, no longer the gross itself.)
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import report                                        # noqa: E402
from monday.engine import MondayEngine                           # noqa: E402

def _engine(tmp_path):
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    eng = MondayEngine(str(tmp_path), cfg=cfg,
                       clients={"A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")})
    eng.attach_accounts()
    return eng


def _closes(n=60, pnl=1.0):
    rows = [{"symbol": "S%03d" % i, "qty": 1, "entry": 100.0, "exit": 100.0 + pnl, "pnl": pnl,
             "rule": "target", "ts_et": "2026-12-14 10:%02d ET" % (i % 60)} for i in range(n)]
    rows.append({"symbol": "AAPL", "qty": 1, "entry": 100.0, "exit": 101.0, "pnl": 1.0,
                 "rule": "target", "readiness_check": True, "ts_et": "2026-12-14 09:31 ET"})
    return rows


def test_a_day_with_more_than_fifty_closes_reconciles(tmp_path):
    eng = _engine(tmp_path)
    acc = eng.accounts["A"]
    acc.closed = _closes()
    acc.realized = sum(c["pnl"] for c in acc.closed)          # includes the readiness trade, as the broker would
    acc.realized_readiness = 1.0
    eng.save_state(eng.clock())

    doc = report.build(str(tmp_path))
    row = doc["accounts"]["A"]
    assert row["trades"] == 60, row["trades"]
    assert len(row["exits"]) == 60, len(row["exits"])
    assert row["realized"] == pytest.approx(60.0), row["realized"]
    assert sum(e["pnl"] for e in row["exits"]) == pytest.approx(row["realized"]), (
        "the exit sum %.2f does not reconcile to the published realized %.2f"
        % (sum(e["pnl"] for e in row["exits"]), row["realized"]))


def test_the_snapshot_carries_the_count_and_the_net_figure(tmp_path):
    eng = _engine(tmp_path)
    acc = eng.accounts["A"]
    acc.closed = _closes()
    acc.realized = sum(c["pnl"] for c in acc.closed)
    acc.realized_readiness = 1.0
    eng.save_state(eng.clock())
    st = json.load(open(os.path.join(str(tmp_path), "state.json")))["accounts"]["A"]
    assert st["closed_count"] == 61, st.get("closed_count")
    assert len(st["closed"]) == 61, len(st["closed"])
    # F8: the strategy's gross is `realized_gross`; `realized_net` is that gross after the §6.8 costs
    # of the strategy's own closes (sixty one-share round trips at $100 -> $101)
    assert st["realized_gross"] == pytest.approx(60.0), st.get("realized_gross")
    costs = 60 * (2 * 0.005 + 0.0002 * (100.0 + 101.0))
    assert st["costs"] == pytest.approx(round(costs, 2), abs=0.01), st.get("costs")
    assert st["realized_net"] == pytest.approx(round(60.0 - costs, 2), abs=0.01), st.get("realized_net")
    assert st["realized"] == pytest.approx(61.0), st.get("realized")
