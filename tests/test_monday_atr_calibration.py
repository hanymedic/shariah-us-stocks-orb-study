"""V2's k: the stop divided by the median ATR%, measured at the previous close.

SPEC v04 §8, DECIDED 12 Dec. Two properties, and the earlier code broke both of them: it took the
median of the ratio (0.65% of price / ATR) instead of 0.65% divided by the median ATR%, and it read
the first 14 bars of each prior session instead of the 14 most recent bars ending at the close.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import signals                                       # noqa: E402


def five_minute_run(day, start="14:20", buckets=16, px=100.0, spread=0.10, vol=1000):
    """`buckets` five-minute bars, written as one-minute bars, each with a true range of `spread`.

    Sixteen, not fourteen: EA-29's window is fourteen TRUE RANGES, which takes fifteen bars, so a
    fixture that made exactly fourteen bars no longer describes the series the calibration measures.

    A2B-26: the run starts at 14:20 rather than 14:50 so that all eighty minutes of it are inside the
    regular session. The window is measured at the previous close, so rows after 15:59 are not part of
    it - a fixture that wrote them was describing a session that does not exist.
    """
    out = []
    h, m = [int(x) for x in start.split(":")]
    for i in range(int(buckets) * 5):
        minute = m + i
        out.append(fakes.minute_bar(day, "%02d:%02d" % (h + minute // 60, minute % 60),
                                    px, px + spread / 2.0, px - spread / 2.0, px, vol))
    return out


def test_k_is_the_stop_divided_by_the_median_atr_pct_not_the_median_of_the_ratio():
    """The median of k x ATR% is 0.65% only when k = 0.65% / median(ATR%).

    The median of the ratio is not the ratio of the medians, so the earlier code produced a width
    that was not the approved stop. On these four names the ratio-of-medians gives 0.65% and the
    median-of-ratios gives 0.81%.
    """
    rows = {}
    for sym, atr_pct in (("AAA", 0.20), ("BBB", 0.40), ("CCC", 0.60), ("DDD", 3.00)):
        rows[sym] = five_minute_run("2026-12-11", spread=100.0 * atr_pct / 100.0)
    cal = signals.calibrate_atr(rows)
    assert cal["n"] == 4
    assert cal["median_atr_pct"] == pytest.approx(0.50)
    assert cal["k"] == pytest.approx(0.65 / 0.50, abs=1e-4)
    assert cal["median_stop_width_pct"] == pytest.approx(0.65, abs=1e-3)
    # what the median-of-ratios produced, and why it is not the same number
    ratios = sorted(0.65 / p for p in (0.20, 0.40, 0.60, 3.00))
    old_k = ratios[len(ratios) // 2]
    assert old_k == pytest.approx(1.625)
    assert old_k != pytest.approx(cal["k"])
    assert old_k * 0.50 != pytest.approx(0.65, abs=0.01)


def test_the_atr_is_measured_at_the_close_not_over_the_opening_range():
    """Opening-range volatility is a different regime; calibrating a stop width on it changes every
    V2 stop. One session with a 2% opening range and a 0.10% closing range: the ATR is the closing
    one, so k = 0.65 / 0.10 = 6.5, not 0.65 / 2.00 = 0.325.
    """
    rows = {"AAA": (five_minute_run("2026-12-11", start="09:30", buckets=14, spread=2.00)
                    + five_minute_run("2026-12-11", start="10:40", buckets=14, spread=0.10))}
    cal = signals.calibrate_atr(rows)
    assert cal["median_atr_pct"] == pytest.approx(0.10, abs=1e-6)
    assert cal["k"] == pytest.approx(6.5, abs=1e-3)
    assert cal["median_stop_width_pct"] == pytest.approx(0.65, abs=1e-3)


def test_the_atr_window_spans_into_the_previous_session_when_the_last_one_is_short():
    """A half session (6 five-minute bars) cannot fill a 14-bar window on its own, so the window
    reaches back into the session before it, and the ATR is built from all 14 bars.
    """
    prior = five_minute_run("2026-12-10", start="15:00", buckets=10, spread=1.00)
    short_day = five_minute_run("2026-12-11", start="09:30", buckets=6, spread=0.10)
    win = signals.atr_window(prior + short_day)
    # EA-29: fifteen bars, which is fourteen true ranges - the same series the live stop measures
    assert len(win) == 15
    assert str(win[0]["t"]).startswith("2026-12-10")
    assert str(win[-1]["t"]).startswith("2026-12-11")
    trs = [max(b["h"] - b["l"], abs(b["h"] - prev["c"]), abs(b["l"] - prev["c"]))
           for prev, b in zip(win, win[1:])]
    assert len(trs) == 14
    # the composition, hard-coded: nine bars of the prior session (eight true ranges at 1.00), the
    # boundary range across the gap at 0.10, and six bars of the short day (five ranges at 0.10). A
    # computed expectation from this same window cannot tell a window that spans back from one that
    # does not; this number can, and it is the assertion that has teeth.
    assert signals.atr(win, 14) == pytest.approx((8 * 1.00 + 6 * 0.10) / 14.0, abs=1e-9)
    # the computed mean stays as a cross-check on the arithmetic above
    assert signals.atr(win, 14) == pytest.approx(sum(trs) / 14.0, abs=1e-9)
    cal = signals.calibrate_atr({"AAA": prior + short_day})
    assert cal["median_atr_pct"] == pytest.approx(sum(trs) / 14.0 / win[-1]["c"] * 100.0, abs=1e-4)


def test_the_live_engines_v2_k_is_calibrated_on_the_100_tradable_names_only(tmp_path, monkeypatch):
    """v06 §8: k is set so the median of k x ATR% across the 100 TRADABLE names equals 0.65%. The
    live engine used to pass every name it had bars for, shadow names included, which sets the traded
    book's stop width from names it never trades."""
    from datetime import datetime

    from test_monday_engine import build
    from monday import engine as engine_mod

    eng, cfg, symbols = build(tmp_path)
    eng.state.pop("vol_base", None)
    eng.cfg["vol_baseline"] = {"build": True, "days": 30}
    tradeable = list(eng.tradeable)
    assert len(tradeable) == 100
    seen = {}

    def fake_fetch(client, syms, start, feed=None, timeframe=None, log=None, adjustment=None,
                   strict=False, max_pages=50):
        # bars for every name it asks about, so the filter is what decides, not the data
        # 25 sessions, not 15: a window that holds fewer than `vol_lookback_days` sessions produces
        # no baseline at all, and since an empty baseline now refuses the session this test would be
        # measuring the refusal instead of the k filter it is about
        rows = {s: [{"t": "2026-11-%02dT15:00:00Z" % d, "o": 10.0, "h": 10.2, "l": 9.8, "c": 10.0,
                     "v": 1000, "vw": 10.0} for d in range(1, 26)] for s in syms}
        # GR-5: the baseline reads the pool in batches, so one call is one batch, not the pool
        seen.setdefault("asked", []).extend(syms)
        return rows

    def fake_cal(bars_by_symbol, *a, **k):
        seen["calibrated"] = sorted(bars_by_symbol)
        return {"k": 1.0, "n": len(bars_by_symbol), "source": "calibrated",
                "stop_width_pct": {"median": 0.65}}

    monkeypatch.setattr(engine_mod.marketdata, "fetch_bars", fake_fetch)
    monkeypatch.setattr(engine_mod.signals, "calibrate_atr", fake_cal)
    eng._build_vol_baseline(datetime.fromisoformat("2026-12-14T09:25:00-05:00"))

    assert len(set(seen["asked"])) == 190, "the baseline is built over the whole pool"
    assert seen["calibrated"] == sorted(tradeable), "k is calibrated on the 100 tradable names only"
    cal = eng.state["atr_calibration"]
    assert cal["calibrated_on"] == "the 100 tradable names" and cal["calibrated_symbols"] == 100
    for name in ("V2", "V4"):
        assert eng.books.books[name].variant["atr_mult"] == 1.0


DAY = "2026-12-14"


def _bars(hhmm_from, n, day=None):
    from datetime import datetime, timedelta
    t0 = datetime.fromisoformat("%sT%s:00-05:00" % (day or DAY, hhmm_from))
    return [{"t": (t0 + timedelta(minutes=i)).isoformat(), "o": 10.0, "h": 10.2 + 0.01 * i,
             "l": 9.8 - 0.01 * i, "c": 10.0, "v": 100, "vw": 10.0} for i in range(n)]


def test_a_sparse_finished_bucket_is_kept_and_the_in_progress_one_is_excluded():
    """Two different things are called "incomplete". A sparse but FINISHED five-minute bucket is a real
    bar and is kept (SPEC v06 §2, CL-5). A bucket still forming at the decision moment is excluded
    (§8: the 14 most recent COMPLETED bars)."""
    from datetime import datetime
    sparse = [b for b in _bars("09:30", 5) if b["t"][14:16] not in ("32", "33")]
    forming = _bars("09:35", 3)
    now = datetime.fromisoformat("%sT09:38:00-05:00" % DAY)
    fives = signals.five_minute_bars(sparse + forming, now=now)
    assert [b["t"][11:16] for b in fives] == ["09:30"], "sparse kept, forming excluded"
    assert [b["t"][11:16] for b in signals.five_minute_bars(sparse + forming)] == ["09:30", "09:35"]
    later = datetime.fromisoformat("%sT09:40:00-05:00" % DAY)
    assert [b["t"][11:16] for b in signals.five_minute_bars(sparse + forming, now=later)] == \
        ["09:30", "09:35"]


def test_the_calibration_window_never_includes_the_decision_day():
    """§8's window is the previous sessions. A first start after 09:30 would otherwise put today's
    opening-range buckets into the tail of the window."""
    rows = _bars("09:30", 60, day="2026-12-11") + _bars("09:30", 30, day=DAY)
    win_all = signals.atr_window(rows, atr_bars=14, sessions=14)
    win_excl = signals.atr_window(rows, atr_bars=14, sessions=14, exclude_day=DAY)
    assert win_all and win_excl
    assert all(b["t"][:10] == "2026-12-11" for b in win_excl), "today is excluded"
    assert any(b["t"][:10] == DAY for b in win_all), "and it would have been included otherwise"


def test_v2s_stop_is_built_on_the_completed_five_minute_atr_not_the_one_minute():
    """SPEC v06 §8: V2's stop is k x ATR(14) on five-minute bars, and k is calibrated on that same
    series. A one-minute ATR multiplied by a k fitted to five-minute ranges is neither 0.65% nor
    k x ATR5."""
    from datetime import datetime
    bars = _bars("09:30", 40)
    now = datetime.fromisoformat("%sT10:10:30-05:00" % DAY)
    sig = signals.compute_signal("AAA", bars, {"bid": 9.99, "ask": 10.01, "last": 10.0,
                                               "quote_ts": now.isoformat()},
                                 {}, 0.5, {}, now=now)
    assert sig["atr14"] == pytest.approx(signals.atr_5min(bars, 14, now=now), rel=1e-6)
    assert sig["atr14"] != pytest.approx(sig["atr_1min"], rel=1e-6), "not the one-minute ATR"
    assert sig["atr_1min"] == pytest.approx(signals.atr(bars), rel=1e-6), "kept as a reading"
