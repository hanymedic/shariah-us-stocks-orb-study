"""N3: the missed position's first minute is its fill minute, read as the main replay reads one.

SPEC v10 §7.8 and §11.4: an exit inside the fill minute is allowed on prices after the fill only. With
only a candle it cannot be told whether the high printed before the fill, so the target is not
available on that bar, and an exit there counts as a stop among the ambiguous minutes. The main replay
does this (engine.simulate_day); the missed book took a target on its opening bar and never flagged a
stop there as ambiguous. It now asks the replay's own function, not a copy of it.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B, missed as M   # noqa: E402


def _flat(n=30, px=100.0):
    return [{"i": i, "o": px, "h": px, "l": px, "c": px, "v": 1000} for i in range(n)]


def test_a_missed_b_position_takes_no_target_on_its_fill_minute():
    bars = _flat()
    bars[1] = {"i": 1, "o": 100.0, "h": 101.5, "l": 100.0, "c": 100.0, "v": 1000}  # target+1c printed
    _ret, kind, _amb = M.track_b(100.0, bars, 1, flat_i=29)
    assert not kind.startswith("target"), kind


def test_a_missed_b_stop_on_its_fill_minute_is_ambiguous():
    bars = _flat()
    bars[1] = {"i": 1, "o": 100.0, "h": 100.0, "l": 99.0, "c": 99.0, "v": 1000}
    _ret, kind, amb = M.track_b(100.0, bars, 1, flat_i=29)
    assert kind == "stop/stop" and amb is True, (kind, amb)


def test_a_missed_a_position_takes_no_target_on_its_fill_minute_and_flags_a_stop_there():
    bars = _flat()
    bars[1] = {"i": 1, "o": 100.0, "h": 101.5, "l": 100.0, "c": 100.0, "v": 1000}
    _pct, kind = M.track_a(100.0, bars, 1, flat_i=29)
    assert kind == "time", kind
    bars[1] = {"i": 1, "o": 100.0, "h": 100.0, "l": 99.0, "c": 99.0, "v": 1000}
    rows = M.build([{"book": "V0", "symbol": "AAA", "i": 0, "limit": 100.02, "filled": False,
                     "first_ask_after_cancel": 100.0, "returned_within_60s": False}],
                   {"AAA": bars}, flat_i=29)
    assert rows[0]["exit"] == "stop" and rows[0]["ambiguous"] is True, rows[0]
    assert rows[0]["b_ambiguous"] is True, rows[0]


def test_the_missed_book_reuses_the_replays_fill_minute_rule(monkeypatch):
    seen = []
    real = B.fill_minute_view

    def spy(pos, i, policy="stop_first"):
        seen.append(i)
        return real(pos, i, policy)

    monkeypatch.setattr(B, "fill_minute_view", spy)
    M.track_a(100.0, _flat(), 1, flat_i=29)
    M.track_b(100.0, _flat(), 1, flat_i=29)
    assert seen and set(seen) >= {1}
