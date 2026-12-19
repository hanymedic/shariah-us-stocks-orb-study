"""MR1: the report's book summary counts an entry that filled in any part as filled (SPEC v10 §7.2, §9.1).

B sends its two halves as two orders (B5). When the first half's order was cancelled and the second
half's filled, the account holds a position and the slot is taken: M2 and N2 already read such an
entry as filled through `missed.filled_any`. The report read `entry["filled"]` alone, so the same
entry was "unfilled" in the fill count and the fill rate, and "cancelled" in the arrival table, while
a trade from it sat in the trade list.

Hand check, one B attempt whose first half was cancelled and whose second half filled after waiting
at 100.05 against a decision ask of 100.00:
    attempts 1, filled 1, fill rate 100%, cancelled 0, filled after waiting 1, filled on arrival 0,
    fill minus decision ask = (100.05 - 100.00) x 100 = 5.0 cents.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import report as RPT  # noqa: E402


def _b_entry():
    return {"book": "B", "symbol": "AAA", "i": 10, "ask": 100.00, "limit": 100.02,
            "offset": 0.02, "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False,
            "filled": False, "fill_price": None, "fill_how": "cancelled",
            "second_half": {"filled": True, "fill_price": 100.05, "fill_how": "waited"}}


def test_a_b_entry_whose_second_half_alone_filled_is_filled():
    s = RPT.book_summary([], [_b_entry()], "B")
    assert s["attempts"] == 1
    assert s["filled"] == 1
    assert s["fill_rate_pct"] == pytest.approx(100.0)
    assert s["cancelled"] == 0
    assert s["fills_waited"] == 1
    assert s["fills_on_arrival"] == 0
    assert s["fill_over_decision_cents_mean"] == pytest.approx(5.0)
    assert s["offset_bps_mean"] == pytest.approx(2.0)


def test_an_entry_with_no_part_filled_is_still_cancelled():
    e = _b_entry()
    e["second_half"] = {"filled": False, "fill_price": None, "fill_how": "cancelled"}
    s = RPT.book_summary([], [e], "B")
    assert (s["attempts"], s["filled"], s["cancelled"]) == (1, 0, 1)
    assert s["fill_rate_pct"] == pytest.approx(0.0)
