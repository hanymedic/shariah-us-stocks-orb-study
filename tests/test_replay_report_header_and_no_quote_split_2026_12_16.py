"""Two lines of the smoke report of 16 December 2026 that said less than they should.

1. The checklist line named SPEC v06 §11.5 as if it were current. SPEC v11 is, and it carries the
   reporting requirements in §11.9. The line now says both, so a reader with SPEC v11 open finds them.

2. "Stops and targets priced without a usable quote: 66" stood beside a fill table whose "level" rows
   summed to 46. Both were right: the 66 also holds targets (and gap-open stops) in a minute whose
   quote was defective, which the table files under "target" and "open". Hand check below: a stop at
   the level (-65.00), a target in a defective-quote minute (+250.00) and a stop filled at the bid
   (not counted): the line reads 2, +185.00, "1 stops and floors filled at the level ... -65.00;
   1 targets filled at their own level ... 250.00". No figure's computation changes.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import report as RPT  # noqa: E402

TRADES = [
    {"book": "V0", "kind": "stop", "pnl": -65.0, "risk": 130.0, "r": -0.5, "offset_over_r": 0.0,
     "priced_without_quote": True, "fill_source": "level"},
    {"book": "V0", "kind": "target", "pnl": 250.0, "risk": 130.0, "r": 1.92, "offset_over_r": 0.0,
     "priced_without_quote": True, "fill_source": "target"},
    {"book": "V0", "kind": "stop", "pnl": -140.0, "risk": 130.0, "r": -1.08, "offset_over_r": 0.0,
     "priced_without_quote": False, "fill_source": "bid"},
    {"book": "V0", "kind": "quote-defect", "defect_of": "time", "pnl": -200.0, "risk": 130.0,
     "r": -1.5, "offset_over_r": 0.0, "priced_without_quote": True, "quote_defect": True},
]


def test_the_count_and_its_result_are_unchanged():
    s = RPT.book_summary(TRADES, [], "V0")
    assert s["no_quote_priced"] == 2
    assert s["no_quote_priced_pnl"] == pytest.approx(185.0)


def test_the_split_names_where_each_part_sits_in_the_fill_table():
    s = RPT.book_summary(TRADES, [], "V0")
    assert s["no_quote_priced_by"] == {"stop/level": {"n": 1, "pnl": -65.0},
                                       "target/target": {"n": 1, "pnl": 250.0}}
    assert sum(r["n"] for r in s["no_quote_priced_by"].values()) == s["no_quote_priced"]
    # the "level" rows of the fill table hold exactly the stop/level part
    level = [r for r in s["fill_sources"] if r["fill_source"] == "level"]
    assert sum(r["n"] for r in level) == s["no_quote_priced_by"]["stop/level"]["n"]


def test_the_sentence_says_what_it_counts():
    doc = {"books_summary": {"V0": RPT.book_summary(TRADES, [], "V0")}}
    text = RPT._no_quote_sentence(doc, ["V0"])
    assert "2, their result 185.00" in text
    assert "1 stops and floors filled at the level" in text and "-65.00" in text
    assert "1 targets filled at their own level in a minute whose quote was defective" in text
    assert "quote-defect class" in text


def test_the_header_names_the_current_spec_and_where_its_section_is():
    text = RPT._trees_and_seal({})
    assert "SPEC v06 §11.5" in text and "SPEC v15" in text and "§11.9" in text
