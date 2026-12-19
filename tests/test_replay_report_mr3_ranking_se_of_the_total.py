"""MR3: the ranking's band uses the standard error of the TOTAL over the sessions (report.ranking).

The total of n independent session results has standard error sd x sqrt(n), where sd is the standard
deviation of one session's result. The code took the standard error of the MEAN (sd / sqrt(n)) and
multiplied it by sqrt(n), which gives sd: a band sqrt(n) times too narrow, so books that are not
separated were reported as separated. Over 1,000 sessions that is a band about 32 times too narrow.

Hand check, one book over four sessions with results +100, -100, +100, -100:
    total 0; sample sd = sqrt((4 x 100^2) / 3) = 115.470; SE of the total = 115.470 x sqrt(4) = 230.940;
    95% band = 0 +- 1.96 x 230.940 = -452.64 to +452.64.
And two books, V0 at +100/-100/+100/-100 plus 500 on a fifth day (total 500, mean 100, squared
deviations 0 + 40000 + 0 + 40000 + 160000 = 240000, sd = sqrt(240000 / 4) = 244.949, SE of the total
244.949 x sqrt(5) = 547.723, band 500 +- 1073.54 = -573.54 to 1573.54) and V1 flat (band 0 to 0):
V1's band reaches the leader's, so they are tied. The old band, 500 +- 1.96 x 244.949 = 19.90 to
980.10, excluded 0 and called V0 separated.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R  # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]


def _t(book, day, pnl):
    return {"book": book, "day": day, "pnl": pnl}


def test_the_band_is_the_se_of_the_total():
    results = [R.DayResult(d) for d in DAYS]
    trades = [_t("V0", d, p) for d, p in zip(DAYS, (100.0, -100.0, 100.0, -100.0))]
    row = RPT.ranking(results, trades, ["V0"])["rows"][0]
    assert row["pnl"] == pytest.approx(0.0)
    assert row["se_day"] == pytest.approx(115.470 / 2.0, abs=0.01)     # SE of the session mean
    assert row["se_total"] == pytest.approx(230.94, abs=0.01)
    assert row["band"][0] == pytest.approx(-452.64, abs=0.01)
    assert row["band"][1] == pytest.approx(452.64, abs=0.01)


def test_a_book_inside_the_leaders_band_is_tied():
    days = DAYS + ["2024-01-08"]
    results = [R.DayResult(d) for d in days]
    trades = [_t("V0", d, p) for d, p in zip(days, (100.0, -100.0, 100.0, -100.0, 500.0))]
    rk = RPT.ranking(results, trades, ["V0", "V1"])
    lead = rk["rows"][0]
    assert lead["book"] == "V0"
    assert lead["se_total"] == pytest.approx(547.72, abs=0.01)
    assert lead["band"][0] == pytest.approx(-573.54, abs=0.01)
    assert rk["verdict"]["separated"] is False
    assert rk["verdict"]["tied_with"] == ["V1"]
