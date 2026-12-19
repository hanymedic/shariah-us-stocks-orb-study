"""A2B-35: a canceled zero-fill order can remain a paired trade.

`_ledger_observe` registered a pair from `accounts["A"].entries[sym]`, which exists from the decision:
the order is accepted and nothing has filled. An order that then cancels unfilled leaves `entries` as
it was, so the pair stayed open and a missed order contributed a modelled result to a comparison that is
supposed to hold one real entry per record. The auditor's case: 197 shares registered with fill_a None,
zero pending orders after the cancel, one open pair.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_monday_a2b25_prior_session_on_a_normal_day import _engine_ready_to_trade   # noqa: E402


def test_an_order_with_no_fill_is_not_a_paired_trade(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    acc = engine.accounts["A"]
    # the decision record: the order is accepted and working, and no fill exists yet
    acc.entries["S001"] = {"decision_ask": 100.0, "qty": 197, "stop": 99.35, "target": 101.3, "rank": 1}
    engine._ledger_observe(now[0], {}, False)
    assert engine.ledger.open == {}, "an accepted order with no fill is not a paired trade"
    # it cancels unfilled: nothing filled, nothing is pending, and still no pair
    acc.pending = []
    engine._ledger_observe(now[0], {}, False)
    assert engine.ledger.open == {}, "a missed order must not contribute a modelled pair"


def test_the_pair_is_registered_once_the_fill_is_recorded(tmp_path):
    """The control: the fix must not stop registering pairs, only wait for the fill."""
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    acc = engine.accounts["A"]
    acc.entries["S001"] = {"decision_ask": 100.0, "qty": 197, "stop": 99.35, "target": 101.3,
                           "rank": 1, "entry": 100.02}
    engine._ledger_observe(now[0], {}, False)
    assert len(engine.ledger.open) == 1, engine.ledger.open
    rec = list(engine.ledger.open.values())[0]
    assert rec["entry"] == 100.0, "the pair starts from the decision ask, as it always did"
    assert rec["fill_a"] == 100.02, "the fill is the evidence beside the evaluation"
