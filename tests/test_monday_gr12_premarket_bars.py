"""GR-12: pre-market prints are a pre-market measure, never session candles.

The engine starts at 07:00 and the stream delivers prints from then on. Every print built a bar, so
`session_vwap(bars)` and `closes[-40:]` counted the pre-market: one 08:00 print pulled the session
VWAP from 100.68 to 99.12, and conditions 2 and 3 disagreed with the replay - which reads Alpaca's
regular-session bars and has none - until about 10:10.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import marketdata, signals                             # noqa: E402

EST = fakes.EST
DAY = "2026-12-14"


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("%sT%s:%02d" % (DAY, hhmm, int(sec))).replace(tzinfo=EST)


def market(now=None):
    return marketdata.LiveMarket(["AAA"], now_fn=lambda: now[0] if now else at("09:00"))


def session(market_obj, minutes=("09:30", "09:31", "09:32"), px=100.0):
    """Three whole minutes of regular-session prints, sealed the way a cycle seals them."""
    for i, hhmm in enumerate(minutes):
        for sec in (0.5, 30.0):
            market_obj.on_trade("AAA", px + i * 0.05, 100, at(hhmm, sec))
    market_obj.seal_all(at(minutes[-1]) + timedelta(minutes=1, seconds=1))
    return market_obj.bars_for("AAA")


def test_a_pre_market_print_builds_no_bar():
    m = market()
    m.on_trade("AAA", 90.0, 500, at("08:00", 1.0))
    assert m.bars_for("AAA") == [], "a pre-market print became a session candle"
    assert m.premarket.get("AAA") == 500.0, m.premarket
    assert not m.bucket.get("AAA"), "a pre-market print opened a bucket"


def test_a_pre_market_print_changes_neither_the_session_vwap_nor_ema9():
    clean_bars = session(market())
    dirty = market()
    dirty.on_trade("AAA", 90.0, 5000, at("08:00", 1.0))       # one big cheap pre-market print
    dirty.on_trade("AAA", 88.0, 5000, at("09:15", 1.0))
    dirty_bars = session(dirty)
    clean = clean_bars
    assert [b["c"] for b in clean] == [b["c"] for b in dirty_bars]
    assert signals.session_vwap(dirty_bars) == signals.session_vwap(clean_bars), "the pre-market moved the VWAP"
    assert signals.ema([b["c"] for b in dirty_bars], 3) == signals.ema([b["c"] for b in clean_bars], 3)
    # and the pre-market measure itself is still recorded, which is what the 09:25 record reads
    assert dirty.premarket.get("AAA") == 10000.0, dirty.premarket


def test_the_first_regular_print_still_opens_the_0930_candle():
    """The fix must not throw away the opening candle: it is condition 6's own open."""
    m = market()
    m.on_trade("AAA", 90.0, 500, at("08:00", 1.0))
    bars = session(m)
    assert bars[0]["t"].startswith(DAY) and marketdata.parse_iso(bars[0]["t"]).astimezone(EST).strftime("%H:%M") == "09:30"
    assert bars[0]["o"] == 100.0 and bars[0]["v"] == 200.0
