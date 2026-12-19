"""EA-22, EA-23, EA-28 (external auditor v01): gap bars, gap targets and the target-first bound.

EA-22: a bar that opens through one level traded it first; stop-first applies only "if it cannot be
told" (SPEC v07 §11.4). EA-23: a target "fills at the target price" (§7, §8), also on a gap.
EA-28: the target-first bound reads B's unsettled minutes as targets too (§11.4).
"""
from monday.replay import books as BK

POS = {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None}


def test_a_bar_that_opens_above_the_target_is_a_target_and_not_ambiguous():
    bar = {"i": 5, "o": 101.60, "h": 101.70, "l": 99.20, "c": 99.40}
    out = BK.exit_for_bar(bar, dict(POS), "stop_first", bid=99.30)
    assert out["kind"] == "target" and out["ambiguous"] is False
    assert out["price"] == 101.30                     # EA-23: at the target, not the 101.60 open


def test_a_bar_that_opens_below_the_stop_is_a_stop_and_not_ambiguous():
    bar = {"i": 5, "o": 99.20, "h": 101.50, "l": 99.10, "c": 101.40}
    out = BK.exit_for_bar(bar, dict(POS), "target_first", bid=99.20)
    assert out["kind"] == "stop" and out["ambiguous"] is False and out["price"] == 99.20


def test_an_open_between_the_levels_stays_ambiguous_and_stop_first():
    bar = {"i": 5, "o": 100.10, "h": 101.50, "l": 99.20, "c": 100.0}
    out = BK.exit_for_bar(bar, dict(POS), "stop_first", bid=99.30)
    assert out["kind"] == "stop" and out["ambiguous"] is True


def _b_pos():
    return dict(POS, shares=10, b={"h1": 5, "h2": 5, "h1_open": True, "h2_open": True})


def test_b_reads_the_open_too():
    bar = {"i": 5, "o": 101.60, "h": 101.70, "l": 101.40, "c": 101.50}
    gap_both = dict(bar, l=99.20)
    outs = BK.b_exits_for_bar(gap_both, _b_pos(), 5, {"bid": 99.3, "policy": "stop_first"})
    assert outs[0]["kind"] == "target" and outs[0]["price"] == 101.30 and outs[0]["shares"] == 5


def test_the_target_first_bound_reads_bs_unsettled_minute_as_the_target():
    bar = {"i": 5, "o": 100.10, "h": 101.50, "l": 99.20, "c": 100.0}
    official = BK.b_exits_for_bar(bar, _b_pos(), 5, {"bid": 99.3, "policy": "stop_first"})
    bound = BK.b_exits_for_bar(bar, _b_pos(), 5, {"bid": 99.3, "policy": "target_first"})
    assert official[0]["kind"] == "stop" and official[0]["shares"] == 10
    assert bound[0]["kind"] == "target" and bound[0]["shares"] == 5
