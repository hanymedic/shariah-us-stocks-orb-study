"""B4, live: a half day's post-close prints feed neither the baseline, nor k, nor the prior ATR bars.

The live engine filtered prior-session minutes to 09:30-15:59, which keeps 13:00-15:59 on a half day:
prints after the exchange closed. §2.7: only a session's own calendar hours are session minutes. The
closes now come from /v2/calendar over the window, and a window whose calendar cannot be read is
refused like any other baseline that cannot be built (§8.4 and the baseline refusals).
"""
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                              # noqa: E402

from monday import marketdata, signals                                     # noqa: E402
from test_monday_engine import at                                          # noqa: E402
import test_monday_engine as base                                          # noqa: E402
from test_monday_vol_baseline_window import _engine                        # noqa: E402

HALF = "2026-11-30"                        # the last session of the fixture's window


def _minutes(day, start, n, h, l, v):
    t0 = datetime.fromisoformat("%sT%s:00" % (day, start)).replace(tzinfo=ZoneInfo("America/New_York"))
    return [{"t": (t0 + timedelta(minutes=m)).isoformat(), "o": 100.0, "h": h, "l": l, "c": 100.0,
             "v": v, "vw": 100.0} for m in range(n)]


def _session_rows(day_count=20, post_close=False):
    """`day_count` sessions ending on HALF, 09:30-12:59 each; HALF closes at 13:00."""
    last = datetime(2026, 11, 30)
    rows = []
    for d in range(day_count):
        day = (last - timedelta(days=day_count - 1 - d)).strftime("%Y-%m-%d")
        rows += _minutes(day, "09:30", 210, 100.1, 99.9, 1000 + d)
    if post_close:
        # after the 13:00 close: wide ranges and heavy prints, none of them a session minute
        rows += _minutes(HALF, "13:00", 60, 104.0, 96.0, 1000000)
    return {"S001": rows, "QQQ": list(rows)}


def _built(tmp_path, monkeypatch, post_close):
    tmp_path.mkdir(parents=True, exist_ok=True)
    eng = _engine(tmp_path)
    eng.cfg["vol_baseline"] = {"build": True, "days": 30}
    eng.state.pop("vol_base", None)
    eng.clients["data"].calendar = [{"date": HALF, "open": "09:30", "close": "13:00"}]
    rows = _session_rows(post_close=post_close)
    monkeypatch.setattr(marketdata, "fetch_bars", lambda *a, **k: {s: list(r) for s, r in rows.items()})
    eng._build_vol_baseline(at("09:25"))
    return eng


def test_the_baseline_ignores_the_minutes_after_a_half_days_close(tmp_path, monkeypatch):
    clean = _built(tmp_path / "c", monkeypatch, post_close=False)
    dirty = _built(tmp_path / "d", monkeypatch, post_close=True)
    assert dirty.state["vol_base"]["S001"] == clean.state["vol_base"]["S001"], \
        "post-close prints moved the 20-session baseline"


def test_k_ignores_them(tmp_path, monkeypatch):
    clean = _built(tmp_path / "c", monkeypatch, post_close=False)
    dirty = _built(tmp_path / "d", monkeypatch, post_close=True)
    assert dirty.state["atr_calibration"]["k"] == clean.state["atr_calibration"]["k"]
    assert dirty.state["atr_calibration"].get("median_atr_pct") == \
        clean.state["atr_calibration"].get("median_atr_pct")


def test_a_calendar_that_cannot_be_read_refuses_the_baseline(tmp_path, monkeypatch):
    eng = _engine(tmp_path)
    eng.cfg["vol_baseline"] = {"build": True, "days": 30}
    eng.state.pop("vol_base", None)
    eng.clients["data"].calendar = "fail"
    rows = _session_rows()
    monkeypatch.setattr(marketdata, "fetch_bars", lambda *a, **k: rows)
    with pytest.raises(marketdata.BaselineUnavailable):
        eng._build_vol_baseline(at("09:25"))


def test_the_prior_atr_bars_stop_at_the_half_days_close(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    sym = eng.tradeable[0]
    prior = "2026-12-11"
    session = [fakes.minute_bar(prior, "%02d:%02d" % ((11 * 60 + 40 + 5 * i) // 60, (40 + 5 * i) % 60),
                                100.0, 100.2, 99.8, 100.0, 1000) for i in range(16)]       # 11:40-12:55
    after = [fakes.minute_bar(prior, "%02d:%02d" % ((13 * 60 + 5 * i) // 60, (5 * i) % 60),
                              100.0, 104.0, 96.0, 100.0, 1000) for i in range(16)]         # 13:00-14:15
    eng.clients["data"].intraday_bars = {sym: session + after}
    eng.clients["data"].calendar = [{"date": prior, "open": "09:30", "close": "13:00"}]
    kept = eng.load_prior_session_bars(base.at("09:45"), names=[sym])[sym]
    assert len(kept) == 16
    assert all(signals.bar_dt(b).strftime("%H:%M") < "13:00" for b in kept), \
        [signals.bar_dt(b).strftime("%H:%M") for b in kept][-3:]
