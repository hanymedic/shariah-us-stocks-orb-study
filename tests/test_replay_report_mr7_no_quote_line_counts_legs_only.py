"""MR7: the "stops and targets priced without a usable quote" line counts stops and targets only.

The report's line reads "Stops and targets priced without a usable quote: N, their result $X" and
explains them as broker legs that need no quote (§7.12). The count read the `priced_without_quote`
flag on every trade, and the engine sets that flag on a daily stop or a flatten that met a defective
quote - exits that are classed quote_defect and already sit on their own line (§7.12). They were
counted twice, once in their own class and once under a label that does not describe them.

Hand check, V0: a stop leg priced at its level with no quote (-65.00) and a flatten classed
quote-defect, priced at the bar close (-200.00). The line: 1 stop or target, result -65.00.
(It read 2 and -265.00.)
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
     "priced_without_quote": True},
    {"book": "V0", "kind": "quote-defect", "defect_of": "time", "pnl": -200.0, "risk": 130.0,
     "r": -200.0 / 130.0, "offset_over_r": 0.0, "priced_without_quote": True, "quote_defect": True},
]


def test_the_line_counts_the_legs_alone():
    s = RPT.book_summary(TRADES, [], "V0")
    assert s["no_quote_priced"] == 1
    assert s["no_quote_priced_pnl"] == pytest.approx(-65.0)
    assert s["exits"]["quote defect"]["n"] == 1
