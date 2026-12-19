"""16 December 2026: the compound pass spent most of its time parsing the same minute stamps.

`bar_dt` now keeps each distinct stamp's parsed value, `atr_window` keeps the day and clock strings
beside it, and `session_open_detail` skips bars with no stamp before asking for one. The live engine
calls these too, so the answers must be the ones the old code gave, value for value. The reference
functions below are the code as it stood at 3e409de.
"""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import signals as S                                  # noqa: E402


def _old_bar_dt(b):
    try:
        return S.parse_iso(b["t"]).astimezone(S.ET)
    except Exception:
        return None


def _old_session_open_detail(bars):
    if not bars:
        return {"open": None, "ts": None, "late_open": None, "exact": False}
    for b in bars:
        t = _old_bar_dt(b)
        if t is not None and t.strftime("%H:%M") == "09:30":
            return {"open": float(b["o"]), "ts": b.get("t"), "late_open": None, "exact": True}
    first = next((b for b in bars if b is not None), None)
    if first is None:
        return {"open": None, "ts": None, "late_open": None, "exact": False}
    t = _old_bar_dt(first)
    late = None if t is None else max(0, (t.hour * 60 + t.minute) - (9 * 60 + 30))
    return {"open": float(first["o"]), "ts": first.get("t"), "late_open": late, "exact": False}


ODD = [None, {}, {"o": 1.0}, {"t": None}, {"t": ""}, {"t": "not a time"}, {"t": 1734100000},
       {"t": "2024-03-08T14:30:00Z"}, {"t": "2024-03-08T09:30:00-05:00"},
       {"t": "2024-03-11T13:30:00+00:00"}, {"t": "2024-11-04T14:31:00.000Z"}, 7, "2024-03-08", []]


def _bars(day, start_min, n, seed, with_t=True, holes=False):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        if holes and rng.random() < 0.1:
            out.append(None)
            continue
        m = start_min + i
        b = {"o": 100 + rng.random(), "h": 101 + rng.random(), "l": 99 + rng.random(),
             "c": 100 + rng.random(), "v": rng.randint(1, 1000)}
        if with_t:
            b["t"] = "%sT%02d:%02d:00Z" % (day, 14 + m // 60, m % 60)
        out.append(b)
    return out


def test_bar_dt_gives_a_fresh_parse_for_every_kind_of_bar_cached_or_not():
    S._BAR_DT.clear()
    for _ in range(2):                      # once cold, once from the cache
        for b in ODD:
            assert S.bar_dt(b) == _old_bar_dt(b), b
    S._BAR_DT.clear()


def test_the_cache_clears_when_full_and_still_answers_right(monkeypatch):
    monkeypatch.setattr(S, "_BAR_DT_MAX", 5)
    S._BAR_DT.clear()
    stamps = [{"t": "2024-03-08T%02d:%02d:00Z" % (14 + m // 60, m % 60)} for m in range(30)]
    for b in stamps + stamps:
        assert S.bar_dt(b) == _old_bar_dt(b)
        assert len(S._BAR_DT) <= 5
    S._BAR_DT.clear()


def test_session_open_detail_is_unchanged():
    cases = [[], [None, None], _bars("2024-03-08", 0, 30, 1), _bars("2024-03-08", 7, 30, 2),
             _bars("2024-03-08", 0, 30, 3, with_t=False), _bars("2024-03-08", 0, 60, 4, holes=True),
             [None] + _bars("2024-03-08", 3, 10, 5), [{"o": 5.0}, {"o": 6.0, "t": "2024-03-08T14:30:00Z"}]]
    for bars in cases:
        assert S.session_open_detail(bars) == _old_session_open_detail(bars)


def test_atr_window_is_unchanged(monkeypatch):
    bars = []
    for k, day in enumerate(["2024-03-0%d" % d for d in range(4, 9)]):
        bars += _bars(day, -30, 480, 10 + k, holes=True)       # pre-open and post-close rows too
    bars += [None, {"o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0}]
    want = [S.atr_window(bars, 14, s, ex) for s in (1, 3, 14) for ex in (None, "2024-03-08")]

    monkeypatch.setattr(S, "_bar_day_and_clock", lambda b: (
        (lambda t: (t, t.strftime("%Y-%m-%d"), t.strftime("%H:%M")) if t else (None, None, None))
        (_old_bar_dt(b))))
    assert want == [S.atr_window(bars, 14, s, ex) for s in (1, 3, 14) for ex in (None, "2024-03-08")]
    assert any(want)
