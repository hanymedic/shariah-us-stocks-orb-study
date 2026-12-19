"""F6 (SPEC v10 §7.13): the confirmation books what is there and sends nothing to the broker.

`781a560` put the confirmation's guard (`confirming`) on `_settle_partial` and `_reprotect`: a run whose
job is to establish that the day is over cancels nothing and posts nothing. Three other paths the
confirmation's reconcile reaches still wrote to the broker:
  - `_replace_leg`, through `_record_fill` -> `_relevel_from_fill`, PATCHed a leg when a pending buy was
    found filled;
  - `move_stop`, through `_leg_filled` when B's first half was found out at its target, PATCHed the
    runner's stop;
  - `_unprotected`, through a refused stop move, POSTed a market sell.
Each now refuses while confirming, logs the refusal with an alert, and what it could not do is left
as exposure for the confirmation to fail on and a trading process to settle.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_monday_engine as base          # noqa: E402


def kinds(eng, name="decisions.jsonl"):
    path = os.path.join(eng.log_dir, name)
    if not os.path.exists(path):
        return []
    return [json.loads(x).get("kind") for x in open(path) if x.strip()]


def test_a_fill_found_by_the_confirmation_does_not_replace_its_legs(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.client.fill_mode = "accepted"
    a.enter("S001", 100.0, {}, qty=10)
    buy = [p for p in a.pending if p.get("side") == "buy"][0]
    # the buy filled away from the decision ask, so the fill's levels differ from the legs'
    a.client._fill_buy(a.client.orders[buy["order_id"]], 100.50, 10.0)
    a.refresh()
    patched = list(a.client.patched)

    eng.confirm(base.at("15:52"))
    assert a.client.patched == patched, "the confirmation replaced a leg at the broker"
    assert "replace_suppressed_confirmation" in kinds(eng)


def test_move_stop_sends_nothing_while_confirming(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    b = eng.accounts["B"]
    b.enter("S001", 100.0, {}, qty=10)
    h2 = b.entries["S001"]["halves"][2]
    before = list(b.client.patched)
    b.confirming = True
    try:
        ok = b.move_stop(h2, 100.0)
    finally:
        b.confirming = False
    assert ok is False
    assert b.client.patched == before, "the confirmation moved a stop at the broker"
    assert "move_stop_suppressed_confirmation" in kinds(eng)


def test_unprotected_does_not_sell_while_confirming_and_is_exposure(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    a = eng.accounts["A"]
    a.enter("S001", 100.0, {}, qty=10)
    a.refresh()
    posted = len(a.client.posted)
    a.confirming = True
    a.suppressed_protection = []
    try:
        ok = a._unprotected("S001", 10, 99.35, "stop_patch_422")
    finally:
        a.confirming = False
    assert ok is False
    assert len(a.client.posted) == posted, "the confirmation posted a market sell"
    assert [x.get("symbol") for x in a.suppressed_protection] == ["S001"], \
        "the position left unsold is not recorded as exposure"
    assert "unprotected_sell_suppressed_confirmation" in kinds(eng)
