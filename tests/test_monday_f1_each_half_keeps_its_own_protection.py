"""F1 (SPEC v09 §7.14): a re-protect keeps B's two halves apart, one order per half.

The defect: the guard and the re-protect asked which leg KINDS the symbol had. With the first half's
stop and target live and the runner's stop gone, the symbol still had a stop and a target, so the
runner was called protected (`reprotect_skipped_protected`) and nothing was posted. And once the first
half had closed at its target, the `closed` row for it made the guard skip the symbol, so a runner
whose leg was gone stayed naked to the close.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
import test_monday_adopt_legs as t                               # noqa: E402


def _runner_stops(posted):
    return [b for b in posted if b.get("side") == "sell" and b.get("type") == "stop"
            and not b.get("order_class")]


def test_a_runner_that_loses_its_stop_gets_its_own_stop_back():
    b, cb, log = t.account("B", client=fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.enter("AAA", 100.0, {}, qty=100)
    b.refresh()
    b.reconcile()
    assert sorted((r["kind"], r["half"]) for r in b.exit_legs) == [("stop", 1), ("stop", 2), ("target", 1)]
    first_half_legs = {r["leg_id"] for r in b.exit_legs if r["half"] == 1}
    runner = next(r["leg_id"] for r in b.exit_legs if r["half"] == 2)
    cb.orders[runner]["status"] = "canceled"          # taken by something other than the engine
    cb._release_group(cb.orders[runner])
    before = len(cb.posted)

    b.refresh()
    b.reconcile()

    new = cb.posted[before:]
    stops = _runner_stops(new)
    assert len(stops) == 1 and int(stops[0]["qty"]) == 50, new
    assert not [x for x in new if x.get("order_class") == "oco"], "the first half's OCO was live"
    assert not first_half_legs & set(cb.cancelled), "a protected half's legs were cancelled"
    assert sorted((r["kind"], r["half"]) for r in b.exit_legs) == [("stop", 1), ("stop", 2), ("target", 1)]


def test_the_guard_sees_a_naked_runner_beside_a_protected_first_half():
    b, cb, log = t.b_with_halves(fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.adopt_exit_legs = lambda only=None: 0
    b.exit_legs = [{"symbol": "AAA", "leg_id": "s1", "kind": "stop", "qty": 42, "half": 1},
                   {"symbol": "AAA", "leg_id": "t1", "kind": "target", "qty": 42, "half": 1}]
    before = len(cb.posted)
    b.ensure_protected()
    new = cb.posted[before:]
    stops = _runner_stops(new)
    assert len(stops) == 1 and int(stops[0]["qty"]) == 43, new
    assert not [x for x in new if x.get("order_class") == "oco"]
    assert "position_unprotected" in log.kinds()


def test_a_closed_first_half_does_not_hide_the_runners_naked_shares():
    b, cb, log = t.b_with_halves(fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.adopt_exit_legs = lambda only=None: 0
    b.entries["AAA"]["halves"][1].update(open=False, at_target=True)
    b.entries["AAA"]["halves"][2].update(at_target=True, stop=100.0)
    b.closed.append({"symbol": "AAA", "rule": "target", "half": 1})
    b.exit_legs = []
    before = len(cb.posted)
    b.ensure_protected()
    stops = _runner_stops(cb.posted[before:])
    assert len(stops) == 1 and int(stops[0]["qty"]) == 43, cb.posted[before:]
    assert stops[0]["stop_price"] == "100.00", "the runner's stop is its entry once past the target"


def test_a_position_that_closed_whole_is_still_not_re_protected():
    """GR-6's side is kept: with no open half, a closed row still stops the guard."""
    b, cb, log = t.b_with_halves(fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}))
    b.adopt_exit_legs = lambda only=None: 0
    for h in b.entries["AAA"]["halves"].values():
        h["open"] = False
    b.closed.append({"symbol": "AAA", "rule": "stop"})
    b.exit_legs = []
    before = len(cb.posted)
    b.ensure_protected()
    assert len(cb.posted) == before
