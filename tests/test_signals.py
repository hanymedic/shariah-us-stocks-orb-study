"""The seven entry conditions, one at a time, and the helpers they rest on."""
from datetime import datetime, timezone

import pytest

from conftest import at, bar


def rising_bars(n=15, start=100.0, step=0.10, vol=1000.0, last_vol=3000.0, last_green=True):
    """09:30 onwards, each candle a little higher; the last one green with heavy volume."""
    out = []
    px = start
    for i in range(n):
        hh = f"09:{30 + i:02d}"
        o, c = px, px + step
        v = last_vol if i == n - 1 else vol
        if i == n - 1 and not last_green:
            o, c = c, o
        out.append(bar(hh, o, max(o, c) + 0.02, min(o, c) - 0.02, c, v))
        px += step
    return out


def snap(last, bid=None, ask=None, day_open=100.0, vwap=100.5, prev_close=99.0):
    bid = last - 0.01 if bid is None else bid
    ask = last + 0.01 if ask is None else ask
    return {"latestQuote": {"bp": bid, "ap": ask, "t": "2026-12-11T14:45:05.123456789Z"},
            "latestTrade": {"p": last, "t": "2026-12-11T14:45:04Z"},
            "dailyBar": {"o": day_open, "vw": vwap, "c": last},
            "prevDailyBar": {"c": prev_close}}


@pytest.fixture
def ready(eng, cfg):
    """A setup where all seven conditions hold at 09:45:30."""
    rows = rising_bars()
    last_c = rows[-1]["c"]
    eng.VOL_BASE = {"TEST": {f"09:{30 + i:02d}": 1000.0 for i in range(15)}}
    s = snap(last=last_c + 0.01)
    return eng, cfg, rows, s


def score(eng, cfg, rows, s, now=None, qqq=0.10):
    return eng.compute_signal("TEST", s, rows, now or at("09:45").replace(second=30), qqq, cfg)


def test_all_seven(ready):
    eng, cfg, rows, s = ready
    sig = score(eng, cfg, rows, s)
    assert sig["ready"], sig["detail"]
    assert sig["score"] == 7 and sig["fail"] == []


def test_opening_range_uses_0930_to_0934_only(ready):
    eng, cfg, rows, s = ready
    sig = score(eng, cfg, rows, s)
    or_bars = [b for b in rows if b["t"][11:16] in ("14:30", "14:31", "14:32", "14:33", "14:34")]
    assert sig["orh"] == round(max(b["h"] for b in or_bars), 2)
    assert sig["orl"] == round(min(b["l"] for b in or_bars), 2)


def test_c1_fails_when_close_not_above_range(ready):
    eng, cfg, rows, s = ready
    rows[-1]["c"] = 99.0
    rows[-1]["o"] = 98.9
    sig = score(eng, cfg, rows, s)
    assert "c1" in sig["fail"]


def test_c1_needs_the_ask_above_the_range_too(ready):
    eng, cfg, rows, s = ready
    sig0 = score(eng, cfg, rows, s)
    s2 = snap(last=sig0["orh"] - 0.5, ask=sig0["orh"] - 0.4, bid=sig0["orh"] - 0.6)
    sig = score(eng, cfg, rows, s2)
    assert "c1" in sig["fail"]


def test_c2_below_vwap(ready):
    eng, cfg, rows, s = ready
    s["dailyBar"]["vw"] = 200.0
    assert "c2" in score(eng, cfg, rows, s)["fail"]


def test_c3_below_ema9(ready):
    eng, cfg, rows, s = ready
    s = snap(last=100.2, vwap=99.0)          # live price back near the start, under the EMA
    assert "c3" in score(eng, cfg, rows, s)["fail"]


def test_c3_needs_nine_candles(ready):
    eng, cfg, rows, s = ready
    sig = score(eng, cfg, rows[:8], s, now=at("09:38").replace(second=30))
    assert sig["ema9"] is None and "c3" in sig["fail"]


def test_c4_red_candle(eng, cfg):
    rows = rising_bars(last_green=False)
    eng.VOL_BASE = {"TEST": {f"09:{30 + i:02d}": 1000.0 for i in range(15)}}
    sig = score(eng, cfg, rows, snap(last=rows[-1]["o"] + 0.01))
    assert "c4" in sig["fail"]


def test_c5_volume_below_multiple(ready):
    eng, cfg, rows, s = ready
    rows[-1]["v"] = 1400.0                    # 1.4x, the bar is 1.5x
    assert "c5" in score(eng, cfg, rows, s)["fail"]


def test_c5_volume_exactly_at_multiple_passes(ready):
    eng, cfg, rows, s = ready
    rows[-1]["v"] = 1500.0
    assert "c5" not in score(eng, cfg, rows, s)["fail"]


def test_c5_missing_baseline_fails(ready):
    eng, cfg, rows, s = ready
    eng.VOL_BASE = {}
    sig = score(eng, cfg, rows, s)
    assert "c5" in sig["fail"] and sig["vol_ratio"] is None


def test_c6_weaker_than_qqq(ready):
    eng, cfg, rows, s = ready
    assert "c6" in score(eng, cfg, rows, s, qqq=50.0)["fail"]


def test_c6_missing_qqq_fails(ready):
    eng, cfg, rows, s = ready
    assert "c6" in score(eng, cfg, rows, s, qqq=None)["fail"]


def test_c7_wide_spread(ready):
    eng, cfg, rows, s = ready
    last = s["latestTrade"]["p"]
    s2 = snap(last=last, bid=last - 0.5, ask=last + 0.5)
    assert "c7" in score(eng, cfg, rows, s2)["fail"]


def test_c7_spread_formula(ready):
    eng, cfg, rows, s = ready
    s2 = snap(last=101.6, bid=101.5, ask=101.7)
    sig = score(eng, cfg, rows, s2)
    assert sig["spread_pct"] == round(0.2 / 101.6 * 100, 3)


def test_forming_candle_is_ignored(ready):
    eng, cfg, rows, s = ready
    # 09:44 candle closes at 09:45:00; at 09:45:30 it is only 30 s old and must not be read
    sig = score(eng, cfg, rows, s, now=at("09:44").replace(second=50))
    assert sig["bar_t"] != "09:44"


def test_stale_last_candle_is_not_scored(ready):
    """If the bar feed stops returning a symbol's newer candles, the last candle it does have is old.
    Scoring that old candle as if it were the latest is how a stale signal turns into an entry."""
    eng, cfg, rows, s = ready
    sig = score(eng, cfg, rows, s, now=at("11:30"))
    assert not sig["ready"]
    assert "data_stale" in sig["fail"]


def test_no_bars(eng, cfg):
    sig = eng.compute_signal("TEST", snap(100), [], at("10:00"), 0.0, cfg)
    assert sig["ready"] is False and sig["detail"] == "no completed bars yet"


# ---------------------------------------------------------------- helpers
@pytest.mark.parametrize("raw,expect", [
    ("2026-12-11T14:44:05.08694894Z", "09:44:05"),
    ("2026-12-11T14:44:05Z", "09:44:05"),
    ("2026-12-11T14:44:05.1+00:00", "09:44:05"),
    ("2026-12-11T09:44:05-05:00", "09:44:05"),
])
def test_parse_iso_handles_nanoseconds(eng, raw, expect):
    assert eng.parse_iso(raw).astimezone(eng.ET).strftime("%H:%M:%S") == expect


def test_iso_t_never_labels_utc_as_new_york(eng):
    assert "09:44:05" in eng.iso_t("2026-12-11T14:44:05.08694894Z")


def test_ema_matches_hand_calculation(eng):
    vals = [10, 11, 12, 13]
    k = 2 / 10
    e = 10
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    assert eng.ema(vals, 9) == pytest.approx(e)
    assert eng.ema([], 9) is None


def test_quote_prices_fallbacks(eng):
    assert eng.quote_prices({}) == {"ask": 0, "bid": 0, "last": 0, "quote_ts": ""}
    q = eng.quote_prices({"latestTrade": {"p": 50.0}})
    assert q["ask"] == 50.0 and q["bid"] == 50.0
    q = eng.quote_prices({"dailyBar": {"c": 42.0}})
    assert q["last"] == 42.0


def test_mins_since(eng):
    assert eng.mins_since("11:30", at("12:00")) == 30
    assert eng.mins_since("bad", at("12:00")) == 9999


def test_session_open_is_dst_aware(eng):
    """The bars request started at a hard-coded -05:00. From March to November New York is -04:00,
    so the request would start an hour late and the opening range would be missing."""
    assert eng.session_open_iso("2026-12-11").endswith("-05:00")
    assert eng.session_open_iso("2026-07-15").endswith("-04:00")
    assert eng.session_open_iso("2026-07-15").startswith("2026-07-15T09:30:00")


# ---------------------------------------------------------------- quote validity (second review, T28-T30)
def test_halted_name_with_no_quote_is_not_ready(ready):
    eng, cfg, rows, s = ready
    s = dict(s, latestQuote={"bp": 0, "ap": 0, "t": s["latestQuote"]["t"]})
    sig = score(eng, cfg, rows, s)
    assert not sig["ready"] and "no_quote" in sig["fail"] and not sig["cond"]["c7"]


def test_crossed_quote_is_not_ready(ready):
    eng, cfg, rows, s = ready
    last = s["latestTrade"]["p"]
    s = dict(s, latestQuote={"bp": last + 0.05, "ap": last - 0.05, "t": s["latestQuote"]["t"]})
    sig = score(eng, cfg, rows, s)
    assert not sig["ready"] and "crossed_quote" in sig["fail"]


def test_stale_quote_is_not_ready(ready):
    eng, cfg, rows, s = ready
    old = dict(s["latestQuote"], t="2026-12-11T14:40:00Z")     # 09:40:00, scored at 09:45:30
    sig = score(eng, cfg, rows, dict(s, latestQuote=old))
    assert not sig["ready"] and "quote_stale" in sig["fail"]


def test_fresh_quote_inside_the_age_limit_passes(ready):
    eng, cfg, rows, s = ready
    q = dict(s["latestQuote"], t="2026-12-11T14:44:40Z")       # 50 s old
    assert score(eng, cfg, rows, dict(s, latestQuote=q))["ready"]


@pytest.mark.parametrize("bp,ap,why", [(0, 100.0, "no_quote"), (100.0, 0, "no_quote"), (100.1, 100.0, "crossed_quote"),
                                       (100.0, 100.5, "spread_wide"), (100.0, 100.02, "ok")])
def test_quote_check(eng, cfg, bp, ap, why):
    ok, spread, reason = eng.quote_check({"latestQuote": {"bp": bp, "ap": ap}}, cfg)
    assert reason == why and ok == (why == "ok")


def test_day_open_is_the_first_traded_minutes_open_and_late_open_says_which():
    """Reviewer docs-v39 section 2: a name whose first bar is 09:31 has day_open = that bar's open
    and late_open = 1, and condition 6 is evaluated rather than refused."""
    from monday import signals as live
    bars = [{"i": 1, "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.1, "v": 100,
             "t": "2024-12-09T14:31:00Z"},
            {"i": 2, "o": 10.1, "h": 10.3, "l": 10.0, "c": 10.2, "v": 120,
             "t": "2024-12-09T14:32:00Z"}]
    assert live.session_open(bars) == (10.0, 1)
    detail = live.session_open_detail(bars)
    assert detail["open"] == 10.0 and detail["late_open"] == 1 and detail["exact"] is False
    assert live.session_open([None, bars[0], bars[1]]) == (10.0, 1)
