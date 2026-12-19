"""MR12: max drawdown is reported on the primary series, and on each part's own path (SPEC v10 §11.9).

§11.9 asks, per book and per account, for the "max drawdown", and for the compounded curve "with the
deepest drawdown on the way"; "Development window and holdout are reported separately, never
pooled." The report printed max drawdown only from the compounded pass, so a run without that pass
had no drawdown at all, and after an unseal the column was blank in both reports (the pass is one
path through both windows and each part refused it).

The spec gives no formula for the drawdown on the $100,000-per-day series. The choice made: the
peak-to-trough fall of the cumulative daily P&L, starting from 0 before the first session, in dollars
and as a % of the $100,000 start capital.

Hand check. Trades booked by the replay's own BookAccount (tests/test_replay_report_mr0_hand_checks.py):
a target is +249.948, a stop -139.974.
- Whole run, five sessions: target, stop, stop, none, target. Cumulative P&L 0, 249.948, 109.974,
  -30.000, -30.000, 219.948. Peak 249.948, trough -30.000: max DD -279.948 $, -0.279948 % of 100,000
  (printed -279.95 and -0.280).
- A loss first: stop, target. Cumulative 0, -139.974, 109.974: the peak is the start, max DD -139.974.
- After the unseal: development target, stop, stop; holdout stop, target, none.
  Primary, development: 0, 249.948, 109.974, -30.000 -> -279.948 $, -0.280 %.
  Primary, holdout: 0, -139.974, 109.974, 109.974 -> -139.974 $, -0.140 %.
  Compounded path of the pass: 100,000, 100,249.948, 100,109.974, 99,970.000 | 99,830.026,
  100,079.974, 100,079.974. Development's own: 99,970 / 100,249.948 - 1 = -0.27925 %, -279.948 $.
  Holdout's own, from the equity the development window ended with: 99,830.026 / 99,970 - 1
  = -0.14002 %, -139.974 $. (Pooled, the holdout would read 99,830.026 / 100,249.948 - 1 = -0.419 %.)
"""
import json
import os

import pytest

from monday.replay import books as B
from monday.replay import cli
from monday.replay import engine as R
from monday.replay import report as RPT

T, S = "target", "stop"


def _trade(kind):
    acct = B.BookAccount(B.BOOKS[0])
    acct.open("AAA", 100.00, 200, 99.35, 101.30, 11, meta={"offset": 0.02, "offset_cents": 2.0,
                                                           "offset_bps": 2.0}, bar=10)
    return acct.close("AAA", 101.30 if kind == T else 99.35, 20, kind, i=20)


def _results(days, kinds):
    out = []
    for d, k in zip(days, kinds):
        r = R.DayResult(d)
        r.trades = [_trade(k)] if k else []
        r.entries = [{"book": "V0", "symbol": "AAA", "i": 10, "ask": 100.0, "limit": 100.02,
                      "offset": 0.02, "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False,
                      "filled": True, "fill_price": 100.0, "fill_how": "on_arrival"}] if k else []
        out.append(r)
    return out


def test_the_primary_series_has_its_own_max_drawdown():
    days = ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08"]
    doc = RPT.build(_results(days, [T, S, S, None, T]))
    c = doc["curves"]["V0"]
    assert c.get("independent_max_drawdown_usd") == pytest.approx(-279.95, abs=0.005)
    assert c.get("independent_max_drawdown_pct") == pytest.approx(-0.280, abs=5e-4)
    md = RPT.render(doc)
    row = [line for line in md.splitlines() if line.startswith("| V0 | 4 | 50.0 |")][0]
    assert "-279.95" in row and "-0.28" in row


def test_a_loss_on_the_first_session_falls_from_the_start():
    doc = RPT.build(_results(["2024-03-04", "2024-03-05"], [S, T]))
    assert doc["curves"]["V0"].get("independent_max_drawdown_usd") == pytest.approx(-139.97, abs=0.005)


def test_after_the_unseal_each_part_has_its_own_drawdowns(tmp_path):
    dev_days = ["2025-12-08", "2025-12-09", "2025-12-10"]
    hold_days = ["2025-12-12", "2025-12-15", "2025-12-16"]
    results = _results(dev_days, [T, S, S]) + _results(hold_days, [S, T, None])
    bound = _results(dev_days, [T, S, S]) + _results(hold_days, [S, T, None])
    compound = {"source": "replay", "basis": "test", "sessions": 6, "days": dev_days + hold_days,
                "books": {"V0": {"equity": [100000.0, 100249.948, 100109.974, 99970.0,
                                            99830.026, 100079.974, 100079.974]}}}
    meta = {"holdout_start": "2025-12-12", "seal": {"unsealed": True}, "account_names": []}
    cli.write_reports(str(tmp_path), results, bound, meta, compound)
    dev = json.load(open(os.path.join(tmp_path, "report.json")))["curves"]["V0"]
    hold = json.load(open(os.path.join(tmp_path, "holdout", "report.json")))["curves"]["V0"]
    assert dev.get("independent_max_drawdown_usd") == pytest.approx(-279.95, abs=0.005)
    assert hold.get("independent_max_drawdown_usd") == pytest.approx(-139.97, abs=0.005)
    assert hold.get("independent_max_drawdown_pct") == pytest.approx(-0.140, abs=5e-4)
    assert dev["compounded_max_drawdown_pct"] == pytest.approx(-0.279, abs=5e-4)
    assert dev["compounded_max_drawdown_usd"] == pytest.approx(-279.95, abs=0.005)
    assert hold["compounded_max_drawdown_pct"] == pytest.approx(-0.140, abs=5e-4)
    assert hold["compounded_max_drawdown_usd"] == pytest.approx(-139.97, abs=0.005)
    hold_md = open(os.path.join(tmp_path, "holdout", "report.md")).read()
    assert "-0.42" not in hold_md
