"""GR-4: the live engine decides on a whole minute, never on a fragment of the one it is inside.

The general reviewer's reproduction, kept as a test: a trade at 09:41:00.5 used to be sealed by the
09:41:01 cycle as a complete 09:41 candle, so conditions 1, 3 and 4 were judged on one second of
prints, condition 5 compared one second of volume with a whole minute's baseline, and the same
minute was sealed again when it really closed.

Every test here fails at the tree the reviewer read (`d1feaea`) and at the run tree before this
change: `seal` and `seal_all` sealed whatever bucket they found.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import marketdata                                        # noqa: E402

EST = timezone(timedelta(hours=-5))          # the session's clock: every minute below is ET


def ts(hhmm, sec=0, us=0):
    h, m = [int(x) for x in hhmm.split(":")]
    return datetime(2026, 12, 14, h, m, sec, us, tzinfo=EST)


def test_a_trade_in_the_first_second_of_the_decision_minute_is_in_no_bar_the_cycle_reads():
    now = [ts("09:41", 1)]
    m = marketdata.LiveMarket(["AAA"], now_fn=lambda: now[0])
    m.on_trade("AAA", 100.0, 100, ts("09:40", 30))            # a whole 09:40 minute
    m.on_trade("AAA", 101.0, 5, ts("09:41", 0, 500000))       # one second into 09:41
    m.seal_all(now[0])
    bars = m.bars_for("AAA")
    assert [b["t"] for b in bars] == ["2026-12-14T14:40:00.000Z"], "the 09:41 fragment was sealed"
    assert bars[-1]["v"] == 100 and bars[-1]["c"] == 100.0


def test_no_minute_appears_twice_in_bars_for():
    now = [ts("09:41", 1)]
    m = marketdata.LiveMarket(["AAA"], now_fn=lambda: now[0])
    m.on_trade("AAA", 100.0, 100, ts("09:40", 30))
    m.on_trade("AAA", 101.0, 5, ts("09:41", 0, 500000))
    m.seal_all(now[0])                                        # the 09:41:01 cycle
    m.on_trade("AAA", 102.0, 7, ts("09:41", 30))              # the rest of the minute
    now[0] = ts("09:42", 1)
    m.seal_all(now[0])                                        # the 09:42:01 cycle
    stamps = [b["t"] for b in m.bars_for("AAA")]
    assert stamps == ["2026-12-14T14:40:00.000Z", "2026-12-14T14:41:00.000Z"]
    assert len(stamps) == len(set(stamps)), "a minute was sealed twice"
    last = m.bars_for("AAA")[-1]
    assert last["v"] == 12 and last["n"] == 2, "the fragment and the rest of the minute are one bar"


def test_a_late_trade_for_a_sealed_minute_does_not_reopen_it():
    now = [ts("09:42", 1)]
    m = marketdata.LiveMarket(["AAA"], now_fn=lambda: now[0])
    m.on_trade("AAA", 100.0, 100, ts("09:40", 30))
    m.on_trade("AAA", 101.0, 5, ts("09:41", 30))
    m.seal_all(now[0])
    before = [dict(b) for b in m.bars_for("AAA")]
    m.on_trade("AAA", 99.0, 50, ts("09:40", 45))              # arrives after its minute closed
    assert [dict(b) for b in m.bars_for("AAA")] == before


def test_seal_refuses_a_bucket_whose_close_is_after_now():
    m = marketdata.LiveMarket(["AAA"], now_fn=lambda: ts("09:41", 1))
    m.on_trade("AAA", 100.0, 100, ts("09:41", 0, 500000))
    assert m.seal("AAA") is None, "a bar whose close is after now was sealed"
    assert m.bars_for("AAA") == []
    assert m.bucket.get("AAA"), "the forming minute is still forming, not lost"


def test_the_cycle_seals_up_to_the_decision_minute(tmp_path):
    """The engine's own call site: it hands the market the minute it is deciding at."""
    from test_monday_engine import build, at

    eng, cfg, symbols = build(tmp_path)
    calls = []

    def record(*a, **k):
        calls.append((a, k))
        return []

    eng.market.seal_all = record
    eng.on_minute(at("09:41"))
    assert calls, "the cycle never sealed anything"
    assert calls[0][0] == (at("09:41"),), "the cycle did not pass its decision minute"
