"""A2B-38: the paired ledger can erase open exposure at zero P&L.

Two holes, one cause - a record could reach completion with nothing in its exit lists. `observe` skipped
the whole minute when the bid was missing, so a bar whose low went through the stop tested nothing and
the trade stayed open; and `force_close_all` called `_finish` on every open record without closing
anything, and `_finish` sums only the exits already recorded - so at 15:50 an open trade published two
empty exit lists and a 0.00 difference for both paths and was popped from `open`. The exposure was not
merely mispriced, it was gone: not in the result log, not in the open count.
"""
import json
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
    return ch, PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)


def test_a_missing_bid_does_not_skip_the_minute_the_bar_proved(tmp_path):
    """The auditor's first case: low 98.00 through a 99.35 stop with no bid produced no result."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", None, 98.0, 99.2, 99.1,
                       bar_open=99.90, bar_low=98.00, bar_high=100.00, close=98.00)
    assert done, "the bar traded through the stop; a missing quote is a price problem, not a trigger one"
    rec = done[0]
    assert rec["a"]["exits"][0]["rule"] == "stop"
    assert rec["a"]["exits"][0]["px"] == 99.35, "CL-15: no usable quote fills at the level"
    assert rec["a"]["exits"][0]["fill_source"] == "the level (no quote)"
    assert rec["a"]["pnl"] == pytest.approx(-6.5)
    assert led.open == {}


def test_the_forced_close_prices_the_legs_instead_of_publishing_zeros(tmp_path):
    """The auditor's second case: a last observed bid of 100.50, then force_close_all, then two zeros."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "15:49", 100.50, 100.50, 100.2, 100.1)
    done = led.force_close_all("15:50")
    assert len(done) == 1, "the forced close must write the record it closes"
    rec = done[0]
    assert [x["px"] for x in rec["a"]["exits"]] == [100.50], rec["a"]["exits"]
    assert rec["a"]["exits"][0]["fill_source"] == "the bid"
    assert rec["a"]["pnl"] == pytest.approx(5.0), "10 shares, 0.50 up - not zero"
    assert rec["b"]["pnl"] == pytest.approx(5.0)
    assert rec["difference_b_minus_a"] == pytest.approx(0.0)
    assert {x["half"] for x in rec["b"]["exits"]} == {"first", "second"}
    assert led.open == {}, "the record is closed, not still open"


def test_a_forced_close_with_no_quote_at_all_uses_the_last_bid_the_trade_saw(tmp_path):
    """The ladder under the close: bid, then the last bid in the path, then the entry - never zero."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 100.20, 100.20, 100.2, 100.1)
    led.observe("AAA", "10:02", None, 100.30, 100.2, 100.1)      # the quote drops out
    done = led.force_close_all("15:50")
    assert done and done[0]["a"]["exits"][0]["px"] == 100.20
    assert done[0]["a"]["exits"][0]["fill_source"] == "the last observed bid"


def test_a_result_is_never_published_with_an_empty_exit_set(tmp_path):
    """The guard behind both: a record that cannot say what it closed is refused, not published at 0."""
    ch, led = make(tmp_path)
    rec = led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    assert led._finish(rec, "15:50") is None
    rows = [json.loads(x) for x in open(os.path.join(str(tmp_path), "paired.jsonl"))]
    assert rows[-1]["kind"] == "paired_result_refused"
    assert rows[-1]["rule"] == "an empty exit set cannot establish a flat result"
    assert rec["trade_id"] in led.open, "refused, so it stays visible as open rather than vanishing"
