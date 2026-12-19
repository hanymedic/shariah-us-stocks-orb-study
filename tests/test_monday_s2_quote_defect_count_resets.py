"""S2 (SPEC v10 §7.12): the candles a runner's exit has waited on a defective quote are counted per wait.

`quote_defect_candles` counts the completed candles a candle exit has waited for a valid quote, and the
third sells at market as `quote_defect`. It was never reset: two candles of a wide quote, then a good
quote, then a later defect on the same runner started at two, so the runner sold on the first candle of
the new defect instead of waiting. It is reset when the quote is good again and when the half closes.
"""
import os
import sys
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_monday_engine as base                                # noqa: E402


def runner(tmp_path):
    eng, b, now = base.runner_engine(tmp_path, bid=100.05, last=100.05)
    snap = {"bid": 100.05, "ask": 100.50, "last": 100.05}
    eng.market = type("M", (), {"snapshot": staticmethod(lambda sym: dict(snap))})()
    b.market = eng.market
    return eng, b, now, snap


def quote(snap, t, ask):
    snap["ask"] = ask
    snap["quote_ts"] = (t - timedelta(seconds=1)).isoformat()
    return t


BELOW = base.sig_for(100.05, ema9=100.20, vwap=99.90)          # closed below EMA9: the exit fires
ABOVE = base.sig_for(100.30, ema9=100.20, vwap=99.90)          # closed back above: no exit


def test_a_good_quote_resets_the_count_and_a_later_defect_waits_again(tmp_path):
    eng, b, now, snap = runner(tmp_path)
    h2 = b.entries["S001"]["halves"][2]
    assert eng._b_runner_exits(quote(snap, now, 100.50), BELOW) == []                       # wide: wait 1
    assert eng._b_runner_exits(quote(snap, now + timedelta(minutes=1), 100.50), BELOW) == []  # wait 2
    assert h2.get("quote_defect_candles") == 2
    # the quote is good again and the candle closed back above EMA9: nothing to exit, and the wait is over
    assert eng._b_runner_exits(quote(snap, now + timedelta(minutes=2), 100.07), ABOVE) == []
    assert not h2.get("quote_defect_candles"), "a good quote left the old wait counted"
    # a new defect on the same runner starts its own count: it waits, it does not sell at once
    out = eng._b_runner_exits(quote(snap, now + timedelta(minutes=3), 100.50), BELOW)
    assert out == [], "the new defect was counted from the old one and sold on its first candle"
    assert h2.get("quote_defect_candles") == 1
    assert h2["open"] is True


def test_the_count_is_cleared_when_the_half_closes(tmp_path):
    eng, b, now, snap = runner(tmp_path)
    h2 = b.entries["S001"]["halves"][2]
    for i in range(3):
        eng._b_runner_exits(quote(snap, now + timedelta(minutes=i), 100.50), BELOW)
    assert h2["open"] is False, "the third candle sells as quote_defect"
    assert not h2.get("quote_defect_candles"), "a closed half still carries its wait count"
