"""Step 0: the trade-stream fixture, and the live bar builder driven the way the stream drives it.

A ReplayMarket loaded with ready-made bars never exercises the bar builder: `on_trade`, `on_quote`,
the first second of a minute, a pre-market print, a print that arrives after its minute was sealed.
The fixture here calls those directly with real timestamps, so the tests for GR-4 and GR-12 to GR-14
run on bars that were built, not on bars that were handed over.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402


def live(symbols=("AAA",)):
    return marketdata.LiveMarket(list(symbols))


def test_a_trade_in_the_first_second_of_a_minute_opens_that_minute_and_is_not_sealed():
    m = live()
    s = fakes.TradeStream(m)
    s.trade("AAA", 100.0, 100, "09:40", 30.0)
    s.trade("AAA", 101.0, 5, "09:41", 0.5)          # half a second into the new minute
    # 09:40 is complete and sealed on arrival; 09:41 is still forming and is not a bar
    assert [b["t"] for b in m.bars_for("AAA")] == ["2026-12-14T14:40:00.000Z"]
    assert m.bucket["AAA"]["t"] == s.at("09:41").replace(second=0)
    assert m.bucket["AAA"]["v"] == 5


def test_a_pre_market_print_is_counted_apart_from_the_session_bars():
    """GR-12: the pre-market print is a pre-market measure and never a session candle.

    This test used to pin the opposite: that the 08:05 print built a bar of its own. That bar was in
    `session_vwap` and in EMA9, which is what pulled the session VWAP from 100.68 to 99.12 on one
    print and made conditions 2 and 3 disagree with the replay until about 10:10.
    """
    m = live()
    s = fakes.TradeStream(m)
    s.trade("AAA", 98.0, 400, "08:05", 10.0)
    assert m.premarket["AAA"] == 400
    m.seal_all(s.at("08:06"))
    assert m.bars_for("AAA") == [], "a pre-market print became a session candle"
    assert not m.bucket.get("AAA"), "a pre-market print opened a bucket"
    # and the session's own first print still opens the 09:30 candle
    s.trade("AAA", 100.0, 100, "09:30", 1.0)
    m.seal_all(s.at("09:31"))
    assert [b["t"] for b in m.bars_for("AAA")] == ["2026-12-14T14:30:00.000Z"]


def test_a_quote_reaches_the_market_with_its_exchange_timestamp():
    m = live()
    s = fakes.TradeStream(m)
    s.quote("AAA", 99.99, 100.01, "09:40", 12.0)
    assert m.quote["AAA"]["bid"] == 99.99 and m.quote["AAA"]["ask"] == 100.01
    assert m.snapshot("AAA")["ask"] == 100.01


def test_a_print_for_a_minute_already_sealed_cannot_change_it():
    m = live()
    s = fakes.TradeStream(m)
    s.trade("AAA", 100.0, 100, "09:40", 5.0)
    s.trade("AAA", 101.0, 100, "09:41", 5.0)        # seals 09:40 on arrival
    before = [dict(b) for b in m.bars_for("AAA")]
    s.trade("AAA", 50.0, 9999, "09:40", 50.0)       # out of order, for the sealed minute
    assert [dict(b) for b in m.bars_for("AAA")] == before
