"""A2B-33: before the target, the original stop covers the whole B position.

Shadow B is two halves. §7 moves the runner to breakeven only after the first half reaches its target;
before that, the original stop covers the whole position. `track` closed only the first half when the
stop was hit, so the second half stayed open with `qty_second` shares against a stop the market had
already traded through - shares the rule says were stopped out, held for the rest of the session and
booked at whatever the close gave them. The auditor's reproduction: S150 opened, the market moved through
the original stop, and B reported open=True with zero first-half shares, 99 second-half shares and a
single stop.

The first half of this file reuses the GR-23 fixture: one open shadow trade on BBB, opened the way the
engine opens it.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from monday import shadow as shadowbook                            # noqa: E402
from test_monday_gr23_shadow_protection import (                   # noqa: E402
    at, exits, shadow_entered)


@pytest.fixture(autouse=True)
def _the_quotes_carry_a_timestamp(monkeypatch):
    """As in the GR-23 fixture: a hand-built quote is stamped the way `snapshot()` stamps one."""
    real = shadowbook._valid_mark

    def stamped(px, cfg, now=None):
        px = dict(px or {})
        if now is not None and not px.get("quote_ts"):
            px["quote_ts"] = now.isoformat()
        return real(px, cfg, now)

    monkeypatch.setattr(shadowbook, "_valid_mark", stamped)


def test_a_stop_before_the_target_closes_both_halves():
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    lb = trade["leg_b"]
    assert lb["qty_second"] > 0, "the fixture did not open a second half"
    assert not lb.get("at_target"), "the fixture is already past the target, which is the other case"
    stop = lb["stop"]
    # the market trades through the original stop, on a usable quote
    q["BBB"] = {"bid": stop - 0.02, "ask": stop - 0.01, "last": stop - 0.02}
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, False)
    rows = [x for x in exits(log) if x["rule"] == "stop" and str(x["leg"]).startswith("b")]
    legs = sorted(x["leg"] for x in rows)
    assert legs == ["b1", "b2"], (
        "the stop closed %r; before the target it covers the whole position, so both halves exit"
        % (legs,))
    assert lb["qty_second"] == 0 and lb["open"] is False, (
        "the second half is still open with %r shares after the stop that covers it" % (lb["qty_second"],))
    assert rows[0]["exit"] == pytest.approx(rows[1]["exit"]), (
        "the two halves were priced differently at the same stop: %r" % ([r["exit"] for r in rows],))
    assert rows[0]["t"] == rows[1]["t"], "the halves did not exit in the same minute"


def test_the_second_half_survives_a_print_above_breakeven_after_the_target():
    """The control: once the first half reached its target the runner's stop is BREAKEVEN, so a print
    above entry keeps it open - the new second-half exit must not fire outside the stop that covers it."""
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    lb = trade["leg_b"]
    target = round(float(lb["target"]) + 0.01, 2)
    q["BBB"] = {"bid": target, "ask": target + 0.02, "last": target}
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, False)
    assert lb["qty_first"] == 0 and lb["at_target"] is True, lb
    # a print above breakeven: the runner is not stopped out
    above = float(trade["entry"]) + 0.10
    q["BBB"] = {"bid": above, "ask": above + 0.02, "last": above}
    b.track(at("10:02"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, False)
    assert lb["qty_second"] > 0 and lb["open"] is True, (
        "the runner was stopped out on a print above its breakeven stop")
