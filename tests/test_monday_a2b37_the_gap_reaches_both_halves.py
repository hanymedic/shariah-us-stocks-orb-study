"""A2B-37: B's second half misses the gap price in the paired ledger.

§7 CL-15 prices a stop at the bar's open when the bar gapped through the level. The ledger passed that
open to A's exit and to B's first half, and the runner's stop was called without it, so on a gap the
same exposure was priced two ways: all of A's shares and half of B's at the open, the other half at the
bid. The auditor's case - 10 shares at 100, stop 99.35, gap open 95, bid 99 - lost A 50 and B 30, a
20.00 difference between two paths that held identical shares through the same gap.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.chain import Chain                                   # noqa: E402
from monday.ledger import PairedLedger                           # noqa: E402


def make(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    return PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)


def test_the_gap_open_reaches_both_halves(tmp_path):
    led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 99.0, 99.0, 99.2, 99.1,
                       bar_open=95.0, bar_low=94.9, bar_high=99.5, close=99.0)
    assert done, "a gap through the stop closes both paths"
    rec = done[0]
    assert rec["a"]["pnl"] == pytest.approx(-50.0), rec["a"]
    assert rec["b"]["pnl"] == pytest.approx(-50.0), "the same shares through the same gap"
    assert rec["difference_b_minus_a"] == pytest.approx(0.0), rec["difference_b_minus_a"]
    b_px = [(x["half"], x["px"], x["fill_source"]) for x in rec["b"]["exits"]]
    assert b_px == [("first", 95.0, "the bar's open (a gap through the level)"),
                    ("second", 95.0, "the bar's open (a gap through the level)")], b_px


def test_a_one_share_b_is_exposed_to_the_same_gap(tmp_path):
    """A2B-39 put a one-share B on A's whole-position rule; it is the same gap and the same fill."""
    led = make(tmp_path)
    led.register("AAA", 100.0, 1, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 99.0, 99.0, 99.2, 99.1,
                       bar_open=95.0, bar_low=94.9, bar_high=99.5, close=99.0)
    assert done and done[0]["b"]["exits"][0]["px"] == 95.0, done[0]["b"]["exits"]


def test_an_intrabar_stop_still_fills_at_the_bid(tmp_path):
    """The control: the gap rule must not move a stop that did not gap."""
    led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 99.20, 99.20, 99.4, 99.3,
                       bar_open=99.90, bar_low=99.10, bar_high=100.00, close=99.20)
    assert done
    assert {x["px"] for x in done[0]["b"]["exits"]} == {99.20}, done[0]["b"]["exits"]
