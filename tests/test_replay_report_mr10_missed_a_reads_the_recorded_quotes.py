"""MR10: a missed position under A's exits reads the recorded quotes, as B's side does (§8.2, §9.1).

M1 gave the missed B side the day's recorded quotes, so its stop sells at the bid at the moment the
market reached it, as the replayed books' stops do (§8.2, B1). The A side still had no quotes: every
missed stop filled at its level, a price the books' own A stop gets only when the tape holds no
quote at or under the level. Wherever the bid fell through the stop, the missed A row lost less
than the book would have, which is the direction that fires §9.3's levers.

Hand check, a missed position opened at 100.00 (stop 99.35). Minute 12 trades down to 99.20; the
first recorded quote in that minute whose bid is at or below the stop is bid 99.30 / ask 99.32
(spread 0.02%, usable). The stop sells there: (99.30 / 100.00 - 1) x 100 = -0.70%. Without the quote
it fills at the level, -0.65%.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import missed as M  # noqa: E402

BARS = [None] * 11 + [
    {"i": 11, "o": 100.10, "h": 100.20, "l": 100.00, "c": 100.10, "v": 1000},
    {"i": 12, "o": 100.00, "h": 100.05, "l": 99.20, "c": 99.40, "v": 1000},
]


def _quotes(i):
    path = [(12 * 60 + 5.0, 99.60, 99.62, 99.60), (12 * 60 + 20.0, 99.30, 99.32, 99.30)] if i == 12 else []
    return {"bid": None, "quote_defect": None, "candle_bid": None, "candle_defect": None,
            "stop_path": path, "halted": False}


def test_the_missed_a_stop_sells_at_the_recorded_bid():
    pct, kind, _amb = M.track_a_ambiguous(100.00, BARS, 11, quotes=_quotes)
    assert kind == "stop"
    assert pct == pytest.approx(-0.70)


def test_without_quotes_it_fills_at_the_level():
    pct, kind, _amb = M.track_a_ambiguous(100.00, BARS, 11)
    assert kind == "stop" and pct == pytest.approx(-0.65)


def test_the_engine_prices_the_missed_a_side_with_the_day_s_quotes():
    from test_replay_m1_missed_b_uses_recorded_quotes import _missed_rows
    rows = _missed_rows()
    assert len(rows) == 1
    assert rows[0].get("a_priced_with") == "recorded quotes", rows[0]
