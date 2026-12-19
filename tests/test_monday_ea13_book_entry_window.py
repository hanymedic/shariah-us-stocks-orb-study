"""EA-13: the books take entries only inside the R7 window, the same window the real accounts use.

The window lived only in `_entries`. The candidate list handed to `books.on_minute` and to the shadow
carried every ready name at every minute, so V0 - the book account A is judged against - took entries the
rule forbids, and the A-versus-V0 comparison counted them.

The number this test reads: book entries outside the window. It must be zero after the change and
non-zero before it.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
from monday import signals                 # noqa: E402


def _ready(sym):
    return {"symbol": sym, "ready": True, "rank": 1, "rel_strength": 1.0,
            "cond": {"c%d" % i: True for i in range(1, 8)},
            "bar_c": 100.0, "bar_age_sec": 1.0, "vwap": 100.0, "ema9": 100.0,
            "stock_gain": 1.0, "qqq_gain": 0.0}


def _book_entries(eng, hhmm=None):
    path = os.path.join(eng.log_dir, "books.jsonl")
    if not os.path.exists(path):
        return []
    rows = [json.loads(x) for x in open(path)]
    return [r for r in rows if r.get("kind") == "book_entry"
            and (hhmm is None or str(r.get("at") or "").find(hhmm) >= 0)]


def _cycle(eng, hhmm, sym):
    """One cycle, with the candidate list the engine actually hands the books captured."""
    sig = _ready(sym)
    eng._signals = lambda now, symbols=None: {sym: dict(sig)}
    eng._ensure_quotes = lambda now, sigs: sigs
    seen = []
    real = eng.books.on_minute

    def spy(now, candidates, market, force_flat=False, inplay=None):
        seen.append(list(candidates))
        return real(now, candidates, market, force_flat=force_flat, inplay=inplay)

    eng.books.on_minute = spy
    eng.on_minute(base.at(hhmm))
    eng.books.on_minute = real
    return _book_entries(eng), seen[0] if seen else None


def test_the_books_take_no_entry_after_the_sessions_entry_deadline(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    assert eng.state["flat_by"] == "15:50"
    assert signals.entry_end_hhmm("15:50") == "15:30", "the window is twenty minutes before the sale"
    sym = eng.tradeable[0]
    outside_entries, outside_candidates = _cycle(eng, "15:35", sym)
    assert outside_entries == [], "the books entered after the window: %r" % (outside_entries,)
    assert outside_candidates == [], "the engine handed the books a candidate after the window"
    # and the same cycle inside the window does hand the name over, so the assertion above is not vacuous
    inside_dir = tmp_path / "inside"
    inside_dir.mkdir()
    eng2, cfg2, symbols2 = base.build(inside_dir)
    _entries, inside_candidates = _cycle(eng2, "10:00", eng2.tradeable[0])
    assert [c["symbol"] for c in (inside_candidates or [])] == [eng2.tradeable[0]], \
        "no candidate inside the window, so the gate proves nothing"
