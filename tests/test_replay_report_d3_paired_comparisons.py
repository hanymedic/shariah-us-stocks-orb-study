"""D3 (the owner's decision of 15 December 2026, decision 34): comparing books by a paired test.

(a) The ranking's tie is a paired test of each book against the book above it: the per-session
    difference, its mean, SE = sd / sqrt(n), t = mean / SE; tied when |t| < 1.96. It was "the two
    books' own 95% bands overlap", which is weak because the books trade the same signals.
(b) A V5 - V0 line: total difference, mean a session, SE of the mean difference, t, 95% band.
(c) Accounts A and B leave the ranking and are each compared with V0 by the same test (§8.1).

Hand check, four sessions, P&L in dollars:
    V0  100, -50, 200,    0   total  250
    V5  150, -20, 180,   30   total  340
    V1 -100,-200,   0, -150   total -450
    A   120, -40, 210,   10   (account)
    B    90, -60, 230,  -20   (account)
Ranking of the books: V5 340, V0 250, V1 -450 (A and B are not in it).
V0 against V5 (V5 - V0): 50, 30, -20, 30. Total 90, mean 22.5; squared deviations 756.25 + 56.25 +
    1806.25 + 56.25 = 2675; sd = sqrt(2675 / 3) = 29.861; SE = 29.861 / 2 = 14.930; t = 1.507 -> tied.
    95% band 22.5 +- 1.96 x 14.930 = -6.763 to 51.763 a session; on the total 4 x that = -27.05 to
    207.05. This is also the V5 - V0 line.
V1 against V0 (V0 - V1): 200, 150, 200, 150. Mean 175; squared deviations 4 x 625 = 2500;
    sd = sqrt(2500 / 3) = 28.868; SE 14.434; t = 12.124 -> separated.
    The old overlap test called this pair tied: V0's band 250 +- 1.96 x 110.868 x 2 = -184.60 to
    684.60, V1's band -450 +- 1.96 x 85.391 x 2 = -784.73 to -115.27; they overlap.
A - V0: 20, 10, 10, 10. Mean 12.5; squared deviations 56.25 + 3 x 6.25 = 75; sd 5; SE 2.5; t 5.0 ->
    separated.
B - V0: -10, -10, 30, -20. Mean -2.5; squared deviations 56.25 + 56.25 + 1056.25 + 306.25 = 1475;
    sd = sqrt(1475 / 3) = 22.174; SE 11.087; t = -0.2255 -> tied.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R  # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2024-05-06", "2024-05-07", "2024-05-08", "2024-05-09"]
PNL = {"V0": (100.0, -50.0, 200.0, 0.0), "V5": (150.0, -20.0, 180.0, 30.0),
       "V1": (-100.0, -200.0, 0.0, -150.0), "A": (120.0, -40.0, 210.0, 10.0),
       "B": (90.0, -60.0, 230.0, -20.0)}


def _trade(book, pnl):
    return {"book": book, "symbol": "AAA", "entry": 100.0, "exit": 101.3, "shares": 200,
            "pnl": pnl, "risk": 130.0, "r": pnl / 130.0, "kind": "target", "ambiguous": False,
            "offset_cents": 2.0, "offset_bps": 2.0, "offset_over_r": 0.03, "below_33_33": False,
            "entry_minute": 10, "exit_minute": 20}


def _results(books):
    out = []
    for k, d in enumerate(DAYS):
        r = R.DayResult(d)
        r.trades = [_trade(b, PNL[b][k]) for b in books if PNL[b][k]]
        out.append(r)
    return out


def _doc():
    return RPT.build(_results(["V0", "V5", "V1", "A", "B"]), meta={"account_names": ["A", "B"]})


def test_the_ranking_is_of_the_books_and_each_pair_is_paired():
    rk = _doc()["ranking"]
    assert [r["book"] for r in rk["rows"]] == ["V5", "V0", "V1"]
    v0 = rk["rows"][1]["vs_above"]
    assert v0["above"] == "V5"
    assert v0["total_diff"] == pytest.approx(90.0)
    assert v0["mean_diff"] == pytest.approx(22.5)
    assert v0["se_mean_diff"] == pytest.approx(14.930, abs=1e-3)
    assert v0["t"] == pytest.approx(1.507, abs=1e-3)
    assert v0["tied"] is True
    v1 = rk["rows"][2]["vs_above"]
    assert v1["above"] == "V0"
    assert v1["mean_diff"] == pytest.approx(175.0)
    assert v1["se_mean_diff"] == pytest.approx(14.434, abs=1e-3)
    assert v1["t"] == pytest.approx(12.124, abs=1e-3)
    assert v1["tied"] is False
    assert rk["verdict"]["leader"] == "V5" and rk["verdict"]["tied_with"] == ["V0"]


def test_a_leader_the_overlap_test_called_tied_is_separated_by_the_pair():
    """V0 over V1 alone: the bands overlap, the paired t is 12.1."""
    rk = RPT.build(_results(["V0", "V1"]))["ranking"]
    lead, second = rk["rows"]
    assert lead["band"][0] <= second["band"][1]                  # the bands overlap
    assert rk["verdict"]["separated"] is True and rk["verdict"]["tied_with"] == []
    md = RPT.render(RPT.build(_results(["V0", "V1"])))
    assert "Leader: V0, separated" in md and "paired test" in md
    assert "|t| < 1.96" in md


def test_the_v5_minus_v0_line():
    doc = _doc()
    v = doc["v5_minus_v0"]
    assert v["total_diff"] == pytest.approx(90.0)
    assert v["mean_diff"] == pytest.approx(22.5)
    assert v["se_mean_diff"] == pytest.approx(14.930, abs=1e-3)
    assert v["t"] == pytest.approx(1.507, abs=1e-3)
    assert v["band_mean"][0] == pytest.approx(-6.763, abs=1e-3)
    assert v["band_mean"][1] == pytest.approx(51.763, abs=1e-3)
    assert v["band_total"][0] == pytest.approx(-27.05, abs=0.01)
    assert v["band_total"][1] == pytest.approx(207.05, abs=0.01)
    assert v["tied"] is True
    md = RPT.render(doc)
    assert "## V5 - V0" in md and "total difference 90.00" in md


def test_the_accounts_are_compared_with_v0_only():
    doc = _doc()
    rows = doc["accounts_vs_v0"]["rows"]
    assert sorted(rows) == ["A", "B"]
    assert rows["A"]["mean_diff"] == pytest.approx(12.5)
    assert rows["A"]["se_mean_diff"] == pytest.approx(2.5)
    assert rows["A"]["t"] == pytest.approx(5.0)
    assert rows["A"]["tied"] is False
    assert rows["B"]["mean_diff"] == pytest.approx(-2.5)
    assert rows["B"]["se_mean_diff"] == pytest.approx(11.087, abs=1e-3)
    assert rows["B"]["t"] == pytest.approx(-0.2255, abs=1e-3)
    assert rows["B"]["tied"] is True
    md = RPT.render(doc)
    assert "## Accounts A and B against V0" in md and "| A - V0 |" in md
