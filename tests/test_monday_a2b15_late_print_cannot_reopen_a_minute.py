"""A2B-15: a print for a sealed minute cannot reopen it.

`on_trade` returns early for a print older than the forming bucket ("a late trade for a sealed minute: it
cannot change a decision"), but that guard only works while a bucket exists. Once the minute is sealed
and the bucket popped, the same late print takes the `b is None` branch and STARTS A NEW BUCKET at the
minute it belongs to. The next seal appends a second candle with the same timestamp, so the live series
holds the minute twice and its VWAP counts both prints, while `_emit` keeps only the first bar for the
recording callback. Recomputing the VWAP from the recorded bars then disagrees with the live one.

Section 2 requires one series indexed by minute.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import marketdata                                        # noqa: E402

EST = timezone(timedelta(hours=-5))


def ts(hhmm, sec=0):
    h, m = [int(x) for x in hhmm.split(":")]
    return datetime(2026, 12, 14, h, m, sec, tzinfo=EST)


def _market(recorded):
    m = marketdata.LiveMarket(["AAA"], now_fn=lambda: ts("09:42", 1))
    m.on_bar = lambda sym, bar: recorded.append((sym, bar))
    return m


def test_a_late_print_cannot_reopen_a_sealed_minute():
    recorded = []
    m = _market(recorded)
    m.on_trade("AAA", 100.0, 100, ts("09:41", 10))
    m.seal_all(ts("09:42", 1))                       # the 09:41 minute is over and sealed
    assert [b["t"] for b in m.bars_for("AAA")] == ["2026-12-14T14:41:00.000Z"]
    m.on_trade("AAA", 120.0, 100, ts("09:41", 59))   # a late print for the sealed minute
    m.seal_all(ts("09:43", 1))
    bars = m.bars_for("AAA")
    assert len(bars) == 1, (
        "the sealed minute appears %d times in the series: %r" % (len(bars), [b["t"] for b in bars]))
    assert bars[0]["c"] == 100.0 and bars[0]["v"] == 100, bars[0]
    assert len(recorded) == 1, [b["t"] for _s, b in recorded]
    # the series the engine decides on and the bars the run recorded must agree
    live = m.snapshot("AAA")["vwap"]
    rec = sum(b["vw"] * b["v"] for _s, b in recorded) / sum(b["v"] for _s, b in recorded)
    assert abs(live - rec) < 1e-9, (
        "the live VWAP %r disagrees with the bars the run recorded (%r): the late print changed one "
        "and not the other" % (live, rec))


def test_a_print_in_the_forming_minute_still_counts():
    recorded = []
    m = _market(recorded)
    m.on_trade("AAA", 100.0, 100, ts("09:41", 10))
    m.on_trade("AAA", 102.0, 50, ts("09:41", 40))
    m.seal_all(ts("09:42", 1))
    bars = m.bars_for("AAA")
    assert len(bars) == 1 and bars[0]["v"] == 150 and bars[0]["c"] == 102.0, bars
