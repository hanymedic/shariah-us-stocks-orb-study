"""R4: one VWAP, computed one way, in both trees.

The replay built `typical()` as (h+l+c)/3 and used it for the session VWAP, while the live
`signals.session_vwap` reads the bar's own `vw` and falls back to the typical price only when the bar
carries none. On any store that has VWAPs, the replay judged condition 2 on a different number from the
one the live engine uses. Where the store has no `vw` at all, the report has to say so.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import signals as live            # noqa: E402
from monday.replay import report as RPT       # noqa: E402
from monday.replay import signals as rsig     # noqa: E402


def _bars(with_vw=True):
    rows = []
    for i in range(6):
        c = 100.0 + i
        b = {"i": i, "t": "2025-02-02T%02d:%02d:00-05:00" % (9 + (30 + i) // 60, (30 + i) % 60),
             "o": c - 0.1, "h": c + 0.5, "l": c - 0.5, "c": c, "v": 1000 + i}
        if with_vw:
            b["vw"] = c + 0.25          # deliberately not the typical price
        rows.append(b)
    return rows


def test_the_same_bars_give_the_same_vwap_in_both_trees():
    bars = _bars()
    live_vwap = live.session_vwap(bars)
    series = rsig.Series(bars)
    replay_vwap = series.vwap[-1]
    assert replay_vwap is not None
    assert abs(replay_vwap - live_vwap) < 1e-9, (replay_vwap, live_vwap)


def test_a_bar_without_vw_falls_back_to_the_typical_price_in_both_trees():
    """Passes on both heads by design: it is the guard that the fallback did not move, not evidence of
    the defect. The defect is the bar that HAS a vw and was ignored, which the first test pins."""
    bars = _bars(with_vw=False)
    live_vwap = live.session_vwap(bars)
    series = rsig.Series(bars)
    assert abs(series.vwap[-1] - live_vwap) < 1e-9


def test_a_store_with_no_vw_at_all_says_so_in_the_header():
    class _Res:
        vwap_source = "typical"
        day = "2025-02-02"
        trades = []
        entries = []
        decisions = []
        ambiguous = 0
        synthetic_path = False

    doc = RPT.build([_Res()], meta={})
    text = RPT.render(doc)
    assert "carries no VWAP field" in text, text[:800]
