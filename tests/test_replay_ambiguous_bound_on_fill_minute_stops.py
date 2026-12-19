"""Why the smoke report's target-first bound equalled the official figure in every book (16 Dec 2026).

Every book had 0 to 7 trades "with an ambiguous minute", and the target-first bound equalled the
stop-first figure to the cent. Expected, not a defect: a trade is marked ambiguous for two reasons.

1. Its exit fell in the fill minute (§7.8, §11.4): a bar cannot say whether its low printed before
   or after the fill, so the stop there is counted as ambiguous. The target-first reading keeps the
   target on that bar (EA-28), but when the bar never reached the target the exit is the same stop
   either way. V3, V6a and V6b have no target at all, so every ambiguous mark they carry is this kind
   and their bound equals the official figure by construction.
2. A later bar spanned both the stop and the target and its open did not settle the order. Only
   these move the bound.

19 sessions had no minute of the second kind (or the open settled each one). Over five years the
bound should move in the books with a target; if it is still equal to the cent everywhere, that is
worth a look.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402

POS = {"entry": 100.0, "stop": 99.0, "target": 102.0, "floor": None, "trail": None, "hwm": 100.0,
       "entry_minute": 5}


def _exit(bar, policy):
    probe, on_fill = B.fill_minute_view(POS, bar["i"], policy)
    out = B.exit_for_bar(bar, probe, policy, bid=None, path=[])
    B.mark_fill_minute([out], on_fill)
    return out


def test_a_fill_minute_stop_that_never_reached_the_target_is_the_same_exit_either_way():
    bar = {"i": 5, "o": 100.0, "h": 100.5, "l": 98.9, "c": 99.2}
    a, b = _exit(bar, "stop_first"), _exit(bar, "target_first")
    assert a["ambiguous"] and b["ambiguous"]
    assert (a["kind"], a["price"]) == (b["kind"], b["price"]) == ("stop", 99.0)


def test_a_later_minute_through_both_levels_moves_the_bound():
    bar = {"i": 9, "o": 100.0, "h": 102.5, "l": 98.9, "c": 99.2}
    a, b = _exit(bar, "stop_first"), _exit(bar, "target_first")
    assert a["ambiguous"] and b["ambiguous"]
    assert a["kind"] == "stop" and b["kind"] == "target" and b["price"] == 102.0


def test_a_book_with_no_target_has_no_bound_to_move():
    pos = dict(POS, target=None)
    bar = {"i": 9, "o": 100.0, "h": 102.5, "l": 98.9, "c": 99.2}
    outs = [B.exit_for_bar(bar, dict(pos), p, bid=None, path=[]) for p in ("stop_first", "target_first")]
    assert outs[0]["price"] == outs[1]["price"] == 99.0
