"""MR0: the replay report's figures, hand-checked on a small known case (methodology review).

One book, V0, three sessions. Each trade is booked by the replay's own BookAccount, so the cost lines
are the ones the replay charges (§6.8: commission $0.005 a share, 0.02% slippage per execution).

Session 1, a target: 200 shares bought at 100.00 (stop 99.35, target 101.30), sold at 101.30.
    gross (101.30 - 100.00) x 200 = 260.000; commission 2 x 0.005 x 200 = 2.000;
    slippage 0.0002 x 100.00 x 200 + 0.0002 x 101.30 x 200 = 4.000 + 4.052 = 8.052;
    P&L 260 - 2 - 8.052 = 249.948; risk (100.00 - 99.35) x 200 = 130.00; R 249.948 / 130 = 1.922677.
Session 2, a stop: 200 shares at 100.00, sold at the stop 99.35.
    gross -130.000; commission 2.000; slippage 4.000 + 3.974 = 7.974; P&L -139.974; R -1.076723.
Session 3: no trade.

Totals: trades 2, win rate 50%, P&L 109.974, gross 130.000, commission 4.000, slippage 16.026, costs
20.026; before costs 130 / 100,000 = 0.130%, after costs 109.974 / 100,000 = 0.110%; R total 0.845954,
R mean 0.422977, mean $ at risk 130.00.
$100,000-a-day basis, every session a point (L25): mean 109.974 / 3 = 36.658, worst -139.974,
independent final 100,109.97.
Compounded (the second replay's path 100,000 -> 100,249.948 -> 100,109.974 -> 100,109.974): max
drawdown 100,109.974 / 100,249.948 - 1 = -0.13963%, -139.97 dollars.
Ranking band: session results 249.948, -139.974, 0; sd = sqrt(((213.290)^2 + (-176.632)^2 +
(-36.658)^2) / 2) = 197.529; SE of the total 197.529 x sqrt(3) = 342.131.
QQQ: first open 400, last close 398 -> -0.500%; deployment 40%, 20%, 0% on open-to-close moves +3%,
-2%, +1%, summed on the $100,000-a-day basis (D2, the owner's decision of 15 December 2026, decision
34): 1.2% - 0.4% + 0 = +0.800%, $800.00; mean deployment 20%. (Before D2 the figure compounded the
close-to-close moves: (1 + 0.012)(1 - 0.004)(1 + 0) - 1 = +0.795%.)
§9.3: filled set +0.1, -0.1, +0.1, -0.1 (mean 0, SE 0.057735); 20 netted ran rows alternating 0.4 and
0.6 (mean 0.5, SE 0.022942); the SE of the gap sqrt(0.022942^2 + 0.057735^2) = 0.062126 < 0.5 - 0 ->
the offset lever fires after 10 sessions; with 19 rows, or after 9 sessions, it does not.
§6.2: at an ask of 100.00 the offset is 2¢ = 2 bps; V5's is 5¢ = 5 bps.
"""
import math
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402
from monday.replay import engine as R  # noqa: E402
from monday.replay import missed as M  # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2024-03-04", "2024-03-05", "2024-03-06"]


def _trade(exit_px, kind):
    acct = B.BookAccount(B.BOOKS[0])
    acct.open("AAA", 100.00, 200, 99.35, 101.30, 11, meta={"offset": 0.02, "offset_cents": 2.0,
                                                           "offset_bps": 2.0}, bar=10)
    return acct.close("AAA", exit_px, 20, kind, i=20)


def _doc():
    t1, t2 = _trade(101.30, "target"), _trade(99.35, "stop")
    results = []
    for d, ts in zip(DAYS, ([t1], [t2], [])):
        r = R.DayResult(d)
        r.trades = ts
        r.entries = [{"book": "V0", "symbol": "AAA", "i": 10, "ask": 100.0, "limit": 100.02,
                      "offset": 0.02, "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False,
                      "filled": True, "fill_price": 100.0, "fill_how": "on_arrival"}] if ts else []
        results.append(r)
    compound = {"source": "replay", "basis": "test", "days": DAYS,
                "books": {"V0": {"equity": [100000.0, 100249.948, 100109.974, 100109.974]}}}
    meta = {"qqq_daily_returns": dict(zip(DAYS, (0.03, -0.02, 0.01))),
            "qqq_session_returns": dict(zip(DAYS, (0.03, -0.02, 0.01))), "qqq_first_open": 400.0,
            "qqq_last_close": 398.0, "deployment": {"V0": dict(zip(DAYS, (0.4, 0.2, 0.0)))}}
    return RPT.build(results, meta=meta, compound=compound)


def test_the_trade_lines_and_their_costs():
    t1, t2 = _trade(101.30, "target"), _trade(99.35, "stop")
    assert t1["pnl"] == pytest.approx(249.948) and t1["r"] == pytest.approx(1.922677, abs=1e-6)
    assert t2["pnl"] == pytest.approx(-139.974) and t2["r"] == pytest.approx(-1.076723, abs=1e-6)
    assert t1["costs"]["slippage"] == pytest.approx(8.052)
    assert t2["costs"]["commission"] == pytest.approx(2.0)


def test_the_book_summary():
    s = _doc()["books_summary"]["V0"]
    assert (s["trades"], s["wins"], s["losses"]) == (2, 1, 1)
    assert s["win_rate_pct"] == pytest.approx(50.0)
    assert s["pnl"] == pytest.approx(109.97, abs=0.005)
    assert s["gross_pnl"] == pytest.approx(130.0, abs=0.005)
    assert s["cost_commission"] == pytest.approx(4.0, abs=0.005)
    assert s["cost_slippage"] == pytest.approx(16.03, abs=0.005)
    assert s["before_cost_pct"] == pytest.approx(0.130, abs=5e-4)
    assert s["after_cost_pct"] == pytest.approx(0.110, abs=5e-4)
    assert s["r_total"] == pytest.approx(0.8460, abs=1e-4)
    assert s["r_mean"] == pytest.approx(0.4230, abs=1e-4)
    assert s["risk_mean"] == pytest.approx(130.0, abs=0.005)
    assert s["offset_bps_mean"] == pytest.approx(2.0)
    assert s["exits"]["real target"]["n"] == 1 and s["exits"]["real stop"]["n"] == 1


def test_the_two_curves():
    c = _doc()["curves"]["V0"]
    assert (c["days"], c["days_traded"]) == (3, 2)
    assert c["day_pnl_mean"] == pytest.approx(36.66, abs=0.005)
    assert c["worst_day"] == pytest.approx(-139.97, abs=0.005)
    assert c["independent_final"] == pytest.approx(100109.97, abs=0.005)
    assert c["compounded_max_drawdown_pct"] == pytest.approx(-0.140, abs=5e-4)
    assert c["compounded_max_drawdown_usd"] == pytest.approx(-139.97, abs=0.005)


def test_the_ranking_band():
    row = _doc()["ranking"]["rows"][0]
    sd = math.sqrt((213.290 ** 2 + 176.632 ** 2 + 36.658 ** 2) / 2)
    assert row["se_total"] == pytest.approx(sd * math.sqrt(3), abs=0.01)
    assert row["se_total"] == pytest.approx(342.13, abs=0.01)


def test_qqq_over_the_same_sessions():
    q = _doc()["qqq"]
    assert q["full_return_pct"] == pytest.approx(-0.5)
    assert q["per_book"]["V0"]["mean_deployment_pct"] == pytest.approx(20.0)
    assert q["per_book"]["V0"]["deployed_return_pct"] == pytest.approx(0.800, abs=1e-9)
    assert q["per_book"]["V0"]["deployed_return_usd"] == pytest.approx(800.00, abs=1e-6)


def test_the_9_3_decision_rule():
    filled = [0.1, -0.1, 0.1, -0.1]
    rows = [{"group": "ran", "return_pct": v, "net_pct": v} for v in [0.4, 0.6] * 10]
    out = M.decide(rows, filled, sessions_seen=10)
    g = out["groups"]["ran"]
    assert g["se"] == pytest.approx(0.022942, abs=1e-6)
    assert g["gap_se"] == pytest.approx(0.062126, abs=1e-6)
    assert g["fires"] is True and out["offset_bps"] == 5.0
    assert M.decide(rows[:19], filled, sessions_seen=10)["groups"]["ran"]["fires"] is False
    assert M.decide(rows, filled, sessions_seen=9)["groups"]["ran"]["fires"] is False


def test_the_entry_offset():
    assert B.entry_limit(100.00)["offset_bps"] == pytest.approx(2.0)
    assert B.entry_limit(100.00, widened=True)["offset_bps"] == pytest.approx(5.0)
