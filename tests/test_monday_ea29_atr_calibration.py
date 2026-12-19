"""EA-29: the calibration's ATR is the same series as the stop's, and a short name is not calibrated.

`atr_window` returned exactly `atr_bars` bars and `atr(bars, n)` measures n true ranges from n+1 bars,
so the calibration measured 13 true ranges where the live stop measured 14. And `calibrate_atr` accepted
a name with three five-minute bars - two true ranges - and put its k into the pool median.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import signals      # noqa: E402

DAY = "2026-12-14"


def _bars(closes, minute_step=5):
    """One bar per five-minute bucket, so each becomes its own five-minute bar."""
    out = []
    for i, c in enumerate(closes):
        hh, mm = 9 + (30 + i * minute_step) // 60, (30 + i * minute_step) % 60
        out.append({"t": "%sT%02d:%02d:00-05:00" % (DAY, hh, mm),
                    "o": c, "h": c + 0.5, "l": c - 0.5, "c": c, "v": 1000})
    return out


def test_the_calibration_measures_the_same_fourteen_true_ranges_the_stop_uses():
    # a gap on the second bar (a 10.5 true range) then flat one-dollar ranges: 14 true ranges are
    # [10.5, 1.0 x 13], whose mean is 1.678571, where 13 of them average 1.730769
    closes = [100.0] + [110.0] * 14
    cal = signals.calibrate_atr({"AAA": _bars(closes)}, atr_bars=14)
    assert cal["k"] is not None, cal
    expected = round((10.5 + 13 * 1.0) / 14.0 / 110.0 * 100.0, 4)
    assert cal["median_atr_pct"] == expected, (cal["median_atr_pct"], expected)
    thirteen = round((10.5 + 12 * 1.0) / 13.0 / 110.0 * 100.0, 4)
    assert cal["median_atr_pct"] != thirteen, "the calibration is still averaging thirteen true ranges"


def test_a_name_with_three_five_minute_bars_is_not_calibrated():
    cal = signals.calibrate_atr({"AAA": _bars([100.0, 101.0, 102.0])}, atr_bars=14)
    assert cal["k"] is None, cal
    assert cal["n"] == 0, cal
    assert cal["source"] == "insufficient history", cal
