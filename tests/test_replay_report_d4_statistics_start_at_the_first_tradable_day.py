"""D4 (the owner's decision of 15 December 2026, decision 34): the per-session statistics start at the
first tradable day.

The first sessions of a run cannot trade by construction: the ranking needs 20 prior sessions. They
were counted as zeros in the per-session mean, SE, t, best and worst day and in the paired tests,
which shrinks the mean and the SE together. They are now left out of those statistics; the totals,
the curve and the drawdown path still run over every session.

Hand check, V0 over five sessions, two of them warm-up (first tradable day 2024-05-08):
    0, 0 | 100, -50, 200
    over the three: mean 250 / 3 = 83.33; squared deviations 277.78 + 17777.78 + 13611.11 = 31666.67;
    sd = sqrt(31666.67 / 2) = 125.83; SE = 125.83 / sqrt(3) = 72.65; t = 83.33 / 72.65 = 1.147;
    worst -50, best 200.
    over all five (the old figures): mean 50.00, SE 45.28, t 1.104, worst -50.
V5 0, 0 | 150, -20, 180 -> V5 - V0 over the three: 50, 30, -20: mean 20.00, sd 36.06, SE 20.82,
    t 0.961 (over five it read mean 12.00, SE 12.41).
Total P&L 250 and the drawdown are unchanged.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R  # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2024-05-06", "2024-05-07", "2024-05-08", "2024-05-09", "2024-05-10"]
PNL = {"V0": (0.0, 0.0, 100.0, -50.0, 200.0), "V5": (0.0, 0.0, 150.0, -20.0, 180.0)}


def _trade(book, pnl):
    return {"book": book, "symbol": "AAA", "entry": 100.0, "exit": 101.3, "shares": 200,
            "pnl": pnl, "risk": 130.0, "r": pnl / 130.0, "kind": "target", "ambiguous": False,
            "offset_cents": 2.0, "offset_bps": 2.0, "offset_over_r": 0.03, "below_33_33": False,
            "entry_minute": 10, "exit_minute": 20}


def _results():
    out = []
    for k, d in enumerate(DAYS):
        r = R.DayResult(d)
        r.trades = [_trade(b, PNL[b][k]) for b in PNL if PNL[b][k]]
        out.append(r)
    return out


def _build(first=None):
    meta = {"account_names": []}
    if first:
        meta["first_tradable_day"] = first
    return RPT.build(_results(), meta=meta)


def test_the_day_statistics_count_only_the_tradable_sessions():
    c = _build("2024-05-08")["curves"]["V0"]
    assert c["day_pnl_mean"] == pytest.approx(83.33, abs=0.01)
    assert c["day_pnl_se"] == pytest.approx(72.65, abs=0.01)
    assert c["t_stat"] == pytest.approx(1.147, abs=0.001)
    assert c["worst_day"] == -50.0 and c["best_day"] == 200.0
    assert c["statistics_days"] == 3 and c["warmup_excluded"] == 2
    assert c["days"] == 5                       # the curve still holds every session


def test_totals_and_drawdown_are_unchanged():
    a, b = _build("2024-05-08"), _build()
    for k in ("independent_final", "independent_max_drawdown_usd", "days"):
        assert a["curves"]["V0"][k] == b["curves"]["V0"][k]
    assert a["books_summary"]["V0"]["pnl"] == b["books_summary"]["V0"]["pnl"] == 250.0


def test_the_paired_v5_line_counts_only_the_tradable_sessions():
    line = _build("2024-05-08")["v5_minus_v0"]
    assert line["sessions"] == 3
    assert line["mean_diff"] == pytest.approx(20.0, abs=0.01)
    assert line["se_mean_diff"] == pytest.approx(20.82, abs=0.01)
    assert line["t"] == pytest.approx(0.961, abs=0.001)


def test_without_a_first_tradable_day_every_session_counts_and_the_report_says_so():
    rep = _build()
    c = rep["curves"]["V0"]
    assert c["day_pnl_mean"] == pytest.approx(50.0, abs=0.01)
    assert c["statistics_days"] == 5 and c["warmup_excluded"] is None
    assert "first tradable day unknown" in RPT.render(rep)


def test_the_report_states_the_population():
    text = RPT.render(_build("2024-05-08"))
    assert "from the first tradable day 2024-05-08" in text
