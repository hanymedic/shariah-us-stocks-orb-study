"""A2B-39: a one-share B position is a whole position, not a runner.

§7 gives a one-share B position A's whole-position rule. `register` split every position in half, so one
share produced a zero-share "first half" and a runner holding the only share: the target was booked against
zero shares and the share itself ran on to breakeven and to the candle exits. The auditor's reproduction: a
target print followed by breakeven gave A +1.30 and B 0, with B's exit quantities zero at target and one at
breakeven.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_monday_ledger import make                                # noqa: E402


def test_a_one_share_b_takes_its_target_whole(tmp_path):
    ch, led = make(tmp_path)
    rec = led.register("AAA", 100.0, 1, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    assert rec["b"]["qty_first"] == 0 and rec["b"]["qty_second"] == 1
    done = led.observe("AAA", "10:01", 101.4, 101.5, 101.0, 100.9)
    assert done, "a one-share B never closed at its target: the target was booked against zero shares"
    out = done[0]["b"]
    assert [x["rule"] for x in out["exits"]] == ["target"], out["exits"]
    assert out["exits"][0]["qty"] == 1, out["exits"][0]
    assert out["pnl"] == 1.30, out["pnl"]
    assert done[0]["a"]["pnl"] == 1.30, "A and B must agree on a one-share position"


def test_a_one_share_b_stops_at_the_original_stop(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 1, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 99.30, 99.30, 100.5, 100.4)
    assert done, "the only share was left open through its stop"
    assert [x["rule"] for x in done[0]["b"]["exits"]] == ["stop"], done[0]["b"]["exits"]
    assert done[0]["b"]["exits"][0]["qty"] == 1


def test_a_one_share_b_on_a_half_day_is_carried_to_the_session_end(tmp_path):
    """A half day ends at 13:00 with ten fewer exit minutes, so a one-share B is carried further, not less.

    Measured on both trees rather than assumed: the money is the same either way on this scenario. The
    candle exits are behind `at_target`, so before the target neither tree takes the share out at 12:00,
    and both flatten at the session end at the same price: A 0.10, B 0.10, difference 0.00.

    What differs is the record. Under the old split the zero-share "first half" was still open, so the
    flatten wrote TWO exits for one share - (0, time, 100.10) beside (1, time, 100.10) - and any reader
    counting exits or shares exited from that day's record gets a position of two shares that never
    existed. Under A's whole-position rule there is one exit for one share.
    """
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 1, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    # 12:00, half day: the candle closes below EMA9 and the print is between stop and target
    mid = led.observe("AAA", "12:00", 100.60, 100.60, 100.70, 100.65, close=100.50)
    assert mid == [], (
        "the one share was closed at 12:00 on a candle rule: %r" % ([r["b"]["exits"] for r in mid],))
    rec = led.open["AAA-2026-12-14-100000-ET"]
    assert rec["b"]["qty_second"] == 1 and rec["b"]["open"] is True, rec["b"]
    # the session end, and the price has moved down since 12:00
    done = led.observe("AAA", "12:59", 100.10, 100.10, 100.20, 100.15, close=100.05, force_flat=True)
    assert done, "the one share was not carried to the session end and flattened"
    out = done[0]
    assert [x["rule"] for x in out["b"]["exits"]] == ["time"], out["b"]["exits"]
    assert out["b"]["exits"][0]["qty"] == 1 and out["b"]["exits"][0]["px"] == 100.10
    assert out["b"]["pnl"] == pytest.approx(0.10), out["b"]["pnl"]
    assert out["a"]["pnl"] == pytest.approx(0.10), out["a"]["pnl"]
    assert out["difference_b_minus_a"] == pytest.approx(0.0), out["difference_b_minus_a"]
