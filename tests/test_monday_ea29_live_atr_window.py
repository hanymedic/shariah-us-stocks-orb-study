"""EA-29's last part: the live ATR measures the series the calibration measures.

The calibration is fourteen true ranges on five-minute bars, spanning into the previous session when
the last one is short. The live stop measured today's bars only, so at 09:45 it had one or two true
ranges: the same count of ranges and a different series.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
import monday_fakes as fakes               # noqa: E402
from monday import signals                 # noqa: E402

PRIOR = "2026-12-11"


def _five_minute_run(day, start="14:20", buckets=16, px=100.0, spread=0.40):
    """A RAMP, not a flat run: every bar has a different range, so a window of 14 bars and a window of 16
    give different ATRs and an off-by-one prior window cannot pass the parity test.

    A2B-26: it starts at 14:20 so all eighty minutes are inside the regular session; the calibration is
    measured at the previous close and rows after 15:59 are not part of the window."""
    out = []
    for i in range(buckets):
        p = px + i * 0.5
        sp = spread + i * 0.10
        out.append(fakes.minute_bar(day, "%02d:%02d" % (14 + (20 + i * 5) // 60, (20 + i * 5) % 60),
                                    p, p + sp / 2.0, p - sp / 2.0, p, 1000))
    return out


def test_the_live_atr_at_the_open_is_the_series_the_calibration_measured():
    rows = _five_minute_run(PRIOR)
    cal = signals.calibrate_atr({"AAA": rows}, atr_bars=14, exclude_day=base.DAY)
    assert cal["k"] is not None, cal
    calibration_atr = signals.atr(signals.atr_window(rows, 14), 14)
    # the live path at the open: no bar of today yet, the prior session's tail in hand
    live_atr = signals.atr_5min([], 14, now=base.at("09:30"), prior=rows)
    assert live_atr == calibration_atr, (live_atr, calibration_atr)
    # and without the prior bars it is the defect: a series that does not exist yet
    assert signals.atr_5min([], 14, now=base.at("09:30")) is None


def test_the_prior_read_keeps_sixteen_five_minute_bars_and_no_today_bars(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    sym = eng.tradeable[0]
    rows = _five_minute_run(PRIOR, buckets=20) + [fakes.minute_bar(base.DAY, "09:35", 100.0, 100.1, 99.9, 100.0, 10)]
    eng.clients["data"].intraday_bars = {sym: rows}
    prior = eng.load_prior_session_bars(base.at("09:45"), names=[sym])
    kept = prior[sym]
    assert len(kept) == 16, len(kept)
    assert all(signals.bar_dt(b).strftime("%Y-%m-%d") == PRIOR for b in kept), \
        [signals.bar_dt(b).strftime("%Y-%m-%d") for b in kept][-2:]
    # with one bar of today the ATR is built from the prior window and not from that one bar alone
    today = [fakes.minute_bar(base.DAY, "09:40", 100.0, 100.5, 99.5, 100.0, 10)]
    with_prior = signals.atr_5min(today, 14, now=base.at("09:45"), prior=kept)
    without = signals.atr_5min(today, 14, now=base.at("09:45"))
    assert with_prior, with_prior
    assert without is None, without          # one true range is not an ATR(14), which is the defect
    # and the window length is load-bearing: a shorter prior window gives a different ATR
    short = signals.atr_5min(today, 14, now=base.at("09:45"), prior=kept[-13:])
    assert short != with_prior, (short, with_prior)
