"""F8 (SPEC v10 §6.8, §12): `realized_net` means one thing - after commission and slippage - everywhere.

`save_state` wrote `realized_net` as the strategy's GROSS figure (the readiness check taken out, no costs
taken out), and the portal payload wrote `realized_net` as gross minus the §6.8 costs. One key, two
meanings, and the report published the state's "net" as if it were net. Now:
  - state.json: `realized_gross` is the strategy's gross, `costs` the §6.8 cost lines on both sides of
    the strategy's closed trades, `realized_net` = gross - costs; `realized` stays the account's raw
    running total, which the restart restores;
  - the payload and the report read those, so all three say the same net and the same gross.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import portal, report                                # noqa: E402
from monday.engine import MondayEngine                           # noqa: E402

COMMISSION = 2.0 * 100 * 0.005                                   # both sides, 100 shares
SLIPPAGE = 0.0002 * (100.0 + 101.0) * 100                        # 0.02% of entry and exit notional
NET = round(100.0 - COMMISSION - SLIPPAGE, 2)


def _engine(tmp_path):
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    eng = MondayEngine(str(tmp_path), cfg=cfg,
                       clients={"A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")})
    eng.attach_accounts()
    acc = eng.accounts["A"]
    acc.closed = [{"symbol": "S001", "qty": 100, "entry": 100.0, "exit": 101.0, "pnl": 100.0,
                   "rule": "target", "ts_et": "2026-12-14 10:30 ET"},
                  # EA-16: the readiness check's own trade is not the strategy's, gross or net
                  {"symbol": "AAPL", "qty": 1, "entry": 100.0, "exit": 101.0, "pnl": 1.0,
                   "rule": "target", "readiness_check": True, "ts_et": "2026-12-14 09:31 ET"}]
    acc.realized = 101.0
    acc.realized_readiness = 1.0
    eng.save_state(eng.clock())
    return eng


def test_the_state_file_writes_net_as_net_and_gross_beside_it(tmp_path):
    _engine(tmp_path)
    st = json.load(open(os.path.join(str(tmp_path), "state.json")))["accounts"]["A"]
    assert st["realized_gross"] == pytest.approx(100.0)
    assert st["costs"] == pytest.approx(round(COMMISSION + SLIPPAGE, 2), abs=0.01)
    assert st["realized_net"] == pytest.approx(NET, abs=0.01), \
        "state.json's realized_net is %r, the gross figure, not the net" % st["realized_net"]
    assert st["realized"] == pytest.approx(101.0), "the raw running total the restart restores moved"


def test_the_payload_and_the_report_publish_the_same_net(tmp_path):
    _engine(tmp_path)
    st = json.load(open(os.path.join(str(tmp_path), "state.json")))["accounts"]["A"]
    pay = portal.build_payload(str(tmp_path))["accounts"]["A"]
    assert pay["realized_net"] == pytest.approx(st["realized_net"], abs=0.001)
    assert pay["net_realized"] == pytest.approx(st["realized_net"], abs=0.001)
    assert pay["realized_gross"] == pytest.approx(100.0)
    doc = report.build(str(tmp_path))["accounts"]["A"]
    assert doc["realized_net"] == pytest.approx(NET, abs=0.01)
    assert doc["realized_gross"] == pytest.approx(100.0)
    assert sum(e["pnl"] for e in doc["exits"]) == pytest.approx(doc["realized_gross"]), \
        "the exits no longer reconcile to the gross figure beside them"
