"""Splits inside the baseline window must not manufacture signals (SPEC v04 §4 condition 5, §8 V2).

A 10:1 split multiplies the share count by ten. A raw same-minute average then sits at a tenth of
today's shares, so condition 5 passes on the split itself, on exactly the names a breakout strategy
trades. The live baseline is pulled split-adjusted; the replay keeps raw prices and adjusts each day
only by the splits effective on or before that day.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes

from monday import marketdata                                        # noqa: E402

from monday import signals                                          # noqa: E402

DAY = "2026-12-14"


def day_rows(day, volume, price=100.0):
    hi, lo = round(price * 1.005, 2), round(price * 0.995, 2)
    return [fakes.minute_bar(day, "09:%02d" % (30 + m), price, hi, lo, price, volume) for m in range(30)]


def test_a_ten_for_one_split_does_not_multiply_the_baseline_by_ten():
    rows = {}
    # R5: the baseline is over 20 SESSIONS, so the fixture carries 20 of them - 18 pre-split and 2
    # post-split, which is what a split inside the window looks like
    for i in range(18):
        d = "2026-11-%02d" % (1 + i)                  # 1st to 18th: before the split
        rows.setdefault("AAA", []).extend(day_rows(d, 1000, 100.0))
    for d in ("2026-11-24", "2026-11-25"):            # after a 10:1 split: 10,000 shares at 10
        rows.setdefault("AAA", []).extend(day_rows(d, 10000, 10.0))
    raw = signals.build_vol_baseline(rows, sessions=20)
    fixed = signals.build_vol_baseline(rows, sessions=20,
                                       splits_by_symbol={"AAA": [("2026-11-22", 10.0)]})
    # raw, the same minute averages 1,000 and 10,000 together over the 20 sessions: neither number
    assert raw["AAA"]["09:30"] == pytest.approx((18 * 1000.0 + 2 * 10000.0) / 20.0)
    # adjusted, the pre-split days restate to 10,000 shares at 10: one baseline, not a blend
    assert fixed["AAA"]["09:30"] == pytest.approx(10000.0)


def test_a_normal_volume_day_after_a_split_does_not_pass_condition_five():
    """The defect this test exists for: 10,000 shares a minute is normal after a 10:1, not a signal."""
    rows = {"AAA": []}
    for i in range(20):
        rows["AAA"].extend(day_rows("2026-11-%02d" % (1 + i), 10000, 10.0))   # 20 normal sessions
    base = signals.build_vol_baseline(rows, sessions=20)
    cfg = {"volume_mult": 1.5, "ema_period": 9, "max_spread_pct": 0.30, "max_quote_age_sec": 5}
    today = day_rows(DAY, 10000, 10.0)                        # exactly normal volume today
    snap = {"bid": 9.99, "ask": 10.01, "last": 10.0, "vwap": 9.0, "open": 9.0,
            "quote_ts": "2026-12-14T10:00:00-05:00"}
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-14T10:00:00-05:00")
    sig = signals.compute_signal("AAA", today, snap, base, -1.0, cfg, now, rank=1)
    assert sig["cond"]["c5"] is False, "normal volume is not 1.5x normal volume"
    # and the old, unadjusted baseline is what would have said otherwise
    wrong = {sym: {hh: v / 10.0 for hh, v in per.items()} for sym, per in base.items()}
    sig_old = signals.compute_signal("AAA", today, snap, wrong, -1.0, cfg, now, rank=1)
    assert sig_old["cond"]["c5"] is True, "this is the false signal the raw baseline produced"


def test_the_atr_calibration_is_not_distorted_by_a_split_either():
    rows = {}
    for d in ("2026-11-20", "2026-11-21"):
        rows.setdefault("AAA", []).extend(day_rows(d, 1000, 100.0))
    for d in ("2026-11-24", "2026-11-25"):
        rows.setdefault("AAA", []).extend(day_rows(d, 10000, 10.0))
    cal = signals.calibrate_atr(rows, splits_by_symbol={"AAA": [("2026-11-22", 10.0)]})
    assert cal["n"] > 0 and cal["stop_width_pct"]["median"] == pytest.approx(0.65, abs=0.2)


def test_the_live_baseline_asks_alpaca_for_split_adjusted_bars(tmp_path):
    from test_monday_engine import build
    eng, cfg, symbols = build(tmp_path)
    calls = []
    class Data(fakes.FakeAccountClient):
        def get(self, path, params=None, data=False):
            if data and path == "/v2/stocks/bars":
                calls.append(dict(params or {}))
            return fakes.FakeAccountClient.get(self, path, params, data)
    eng.clients["data"] = Data("data", daily_bars={})
    eng.cfg["vol_baseline"] = {"build": True}
    # the fake answers with no bars, so the baseline is empty - and an empty baseline refuses the
    # session now instead of sailing through with `names_with_full_baseline: 0`. What this test is
    # about is the REQUEST, which is why the assertion below still reads `calls`.
    with pytest.raises(marketdata.BaselineUnavailable):
        eng._build_vol_baseline(eng.clock())
    assert calls and all(c.get("adjustment") == "split" for c in calls), calls
