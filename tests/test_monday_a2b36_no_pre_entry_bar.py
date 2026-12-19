"""A2B-36: a paired exit can use a low from before entry.

`_ledger_observe` registered the pair and then, in the same call, tested it against the last completed
candle - the decision candle, whose low was printed before the order existed. §7's ambiguous minute is a
bar the order was IN, where the event order genuinely cannot be known; this is a bar that closed before
the trade was sent. The auditor's case: only the completed 09:59 candle had a low of 90, the entry was at
10:00, and the log immediately held a paired result with both times at 10:00 while A still held the entry.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday.chain import Chain                                   # noqa: E402
from monday.ledger import PairedLedger                           # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import _engine_ready_to_trade   # noqa: E402

DECISION_BAR = "2026-12-14T09:59:00-05:00"
ENTRY_BAR = "2026-12-14T10:00:00-05:00"


def make(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    return PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)


def test_the_decision_candle_cannot_stop_out_the_trade_it_decided(tmp_path):
    led = make(tmp_path)
    rec = led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3,
                       entry_bar_ts=DECISION_BAR)
    done = led.observe("AAA", "10:00", 100.0, 100.0, 100.2, 100.1,
                       bar_open=100.40, bar_low=90.0, bar_high=100.60, close=100.0, bar_ts=DECISION_BAR)
    assert done == [], "a low printed before the order is not this trade's stop"
    assert rec["path"] == [], "and the pre-entry minute is not part of its series either"
    assert rec["a"]["exits"] == [] and rec["b"]["exits"] == []


def test_the_trades_own_minute_still_stops_it_out(tmp_path):
    """The control: the guard must skip the decision candle, not the stop."""
    led = make(tmp_path)
    led.register("AAA", 100.0, 10, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3, entry_bar_ts=DECISION_BAR)
    done = led.observe("AAA", "10:01", 99.20, 99.20, 99.4, 99.3,
                       bar_open=100.00, bar_low=99.10, bar_high=100.20, close=99.20, bar_ts=ENTRY_BAR)
    assert done and done[0]["a"]["exits"][0]["rule"] == "stop"
    assert done[0]["t_out"] == "10:01"


def test_the_engine_registers_the_bar_the_entry_was_decided_on(tmp_path):
    """The wiring: without the bar's timestamp the ledger has nothing to refuse."""
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    # the decision candle: its low is far through the stop, and it closed before the order was sent
    engine.market.load({"S001": [{"t": DECISION_BAR, "o": 100.40, "h": 100.60, "l": 90.00, "c": 100.00,
                                  "v": 1000, "vw": 100.0, "n": 10}]}, {}, now[0])
    acc = engine.accounts["A"]
    acc.entries["S001"] = {"decision_ask": 100.0, "qty": 10, "stop": 99.35, "target": 101.3,
                           "rank": 1, "entry": 100.0}
    engine._ledger_observe(now[0], {}, False)
    rec = list(engine.ledger.open.values())[0]
    assert rec["entry_bar_ts"], "the registration must name the bar that had already closed"
    assert rec["path"] == [], "and that bar is not evaluated against the new pair"
