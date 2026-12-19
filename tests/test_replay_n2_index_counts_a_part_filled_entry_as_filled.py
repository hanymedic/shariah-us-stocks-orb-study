"""N2: out/index.json counts an entry that filled in any part as filled.

B sends its halves as two orders (M2, SPEC v10 §9.1, §9.2). An entry whose first half missed and whose
second half filled is a position, not a miss; the missed book already reads it through
`missed.filled_any`. The index counted `entry["filled"]` alone, so the same entry read as unfilled there.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import engine as R, index as IDX   # noqa: E402


def _entry(filled, second_filled=None):
    e = {"book": "B", "symbol": "AAA", "i": 10, "ask": 100.0, "limit": 100.02, "offset": 0.02,
         "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False, "filled": filled,
         "returned_within_60s": None}
    if second_filled is not None:
        e["second_half"] = {"filled": second_filled}
    return e


def test_a_b_entry_whose_second_half_alone_filled_counts_as_filled():
    r = R.DayResult("2025-01-02")
    r.trades, r.entries, r.ambiguous, r.decisions = [], [_entry(False, True), _entry(False, False),
                                                         _entry(True)], 0, []
    doc = IDX.build([r], meta={"data_source": "sip"})
    row = doc["days"][0]["books"]["B"]
    assert row["entries"] == 3
    assert row["filled"] == 2, row
