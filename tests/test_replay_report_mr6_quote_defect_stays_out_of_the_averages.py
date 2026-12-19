"""MR6: a quote-defect exit is not merged into a book's per-trade averages (SPEC v10 §7.12).

§7.12: "In every report, each quote_defect exit and each halt sits on its own line, with its count
and its result, and is not merged into the averages." The exit-class table gave it its own line, but
book_summary's win rate, mean win and loss in dollars and in R, R mean and its SE, mean dollars at risk
and mean dollars per trade all averaged over every trade, quote-defect exits included. The totals -
the trade count, the P&L, the costs and the R total - still carry it: money a book made or lost is in
its result whatever class the exit was.

Hand check, V0 with three trades, each entered with $130 at risk:
    target       +130.00  R +1.00
    stop          -91.00  R -0.70
    quote defect -260.00  R -2.00
Totals: trades 3, P&L -221.00, R total -1.70.
Averages over the two trades that are not quote defects: win rate 1/2 = 50%, mean win +130.00,
mean loss -91.00, mean win R +1.00, mean loss R -0.70, R mean (1.00 - 0.70) / 2 = +0.15,
mean $ at risk 130.00, mean $ per trade (130 - 91) / 2 = 19.50; one quote-defect exit left out.
(Merged, the R mean read (1.00 - 0.70 - 2.00) / 3 = -0.5667 and the win rate 33.3%.)
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import report as RPT  # noqa: E402


def _t(kind, pnl):
    return {"book": "V0", "symbol": "AAA", "kind": kind, "pnl": pnl, "risk": 130.0, "r": pnl / 130.0,
            "gross": pnl, "costs": {"commission": 0.0, "slippage": 0.0}, "offset_over_r": 0.0}


TRADES = [_t("target", 130.0), _t("stop", -91.0), _t("quote-defect", -260.0)]


def test_totals_keep_the_quote_defect_exit():
    s = RPT.book_summary(TRADES, [], "V0")
    assert s["trades"] == 3
    assert s["pnl"] == pytest.approx(-221.0)
    assert s["r_total"] == pytest.approx(-1.70)


def test_averages_leave_the_quote_defect_exit_out():
    s = RPT.book_summary(TRADES, [], "V0")
    assert s["quote_defect_excluded"] == 1
    assert s["win_rate_pct"] == pytest.approx(50.0)
    assert s["mean_win_usd"] == pytest.approx(130.0)
    assert s["mean_loss_usd"] == pytest.approx(-91.0)
    assert s["mean_win_r"] == pytest.approx(1.0)
    assert s["mean_loss_r"] == pytest.approx(-0.70)
    assert s["r_mean"] == pytest.approx(0.15)
    assert s["risk_mean"] == pytest.approx(130.0)
    assert s["pnl_mean"] == pytest.approx(19.5)


def test_the_quote_defect_exit_keeps_its_own_line():
    s = RPT.book_summary(TRADES, [], "V0")
    row = s["exits"]["quote defect"]
    assert row["n"] == 1 and row["pnl"] == pytest.approx(-260.0)
    assert row["mean_r"] == pytest.approx(-2.0)
