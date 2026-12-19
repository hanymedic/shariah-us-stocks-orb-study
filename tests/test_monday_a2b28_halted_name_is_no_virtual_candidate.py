"""A2B-28: a halted stock is not a candidate for the books or the shadow book.

`_assets_ok` refuses a halted name for the paper accounts - /v2/assets does not carry halt state, so the
stream's statuses channel does, and the entry path asks. Nothing else asked. The books' candidate list and
the shadow book's "real" list were built from readiness and rank alone, so a stock the exchange had halted
was scored and bought in V0 - the reference portfolio every other book is compared against. §5 excludes a
halted stock from scoring.

The auditor's reproduction: status H delivered to LiveMarket, the signal recomputed, and halted, ready and
present in V0 all true.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _ready(sym="S001"):
    return {"symbol": sym, "ready": True, "rank": 1, "rel_strength": 1.0, "atr14": 0.5,
            "orh": 99.0, "ask": 100.01, "vwap": 99.5, "ema9": 99.6,
            "cond": {k: True for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
            # the candle the 10:05 cycle decides on: it opened at 10:04 and closed at 10:05, so the
            # §4.4 decision moment is 10:05:02, a second after the fixture's fresh quote
            "bar_ts": "2026-12-14T10:04:00-05:00"}


def _drive_one_minute(engine, now, sigs):
    engine._signals = lambda n: {s: dict(v) for s, v in sigs.items()}
    engine._ensure_quotes = lambda n, s: s
    at = datetime.fromisoformat("%sT10:05:02" % engine.state["session_date"]).replace(
        tzinfo=now[0].tzinfo)
    # a fresh quote and a print for the name, so the books' quote gate is satisfied and the only thing
    # that can refuse the entry is the halt this test is about
    q = at - timedelta(seconds=1)
    engine.market.on_trade("S001", 100.0, 500, q)
    engine.market.on_quote("S001", 99.99, 100.01, q)
    now[0] = at
    engine.on_minute()


def _books_hold(engine, sym):
    # SPEC v09 §8.2: a book that takes a name sends a limit that rests until the next cycle reads its
    # path, so a name the book took is in its positions or in its working orders
    return {name: sym in (b.positions or {}) or sym in (getattr(b, "pending", None) or {})
            for name, b in engine.books.books.items()}


def test_a_halted_name_is_not_scored_by_the_books(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.market.on_status("S001", "H", "trading halt", now[0])
    _drive_one_minute(engine, now, {"S001": _ready()})
    held = _books_hold(engine, "S001")
    assert not any(held.values()), (
        "a halted name was bought by the books: %r" % ({k: v for k, v in held.items() if v},))


def test_the_same_name_enters_when_it_is_not_halted(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    assert engine.market.is_halted("S001") is False
    _drive_one_minute(engine, now, {"S001": _ready()})
    held = _books_hold(engine, "S001")
    assert any(held.values()), (
        "no book took a qualifying, unhalted name: the new check is too strict (%r)" % (held,))


def test_the_shadow_book_is_not_offered_a_halted_name(tmp_path):
    """The shadow's candidate list is the argument it opens from, so that is what is measured."""
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.market.on_status("S001", "H", "trading halt", now[0])
    seen = {}

    def capture(now_, st, signals, snaps, real_candidates, taken, slots_free_before, force_flat,
                halted=False, offered=None):
        seen["real"] = list(real_candidates)
        return []

    engine.shadow.cycle = capture
    # inside the entry window, so the only thing that can keep the name off the list is the halt this
    # test is about (A2B-32 made the window a second reason for the list to be empty)
    now[0] = datetime.fromisoformat("%sT10:05:02" % engine.state["session_date"]).replace(
        tzinfo=now[0].tzinfo)
    engine._shadow_cycle(now[0], {"S001": _ready()}, False)
    assert "S001" not in [s for s, _rel in seen["real"]], (
        "the shadow book was offered a halted name: %r" % (seen.get("real"),))
    # and the same call without the halt does offer it, so the list is not empty for another reason
    engine.market.status.pop("S001", None)
    engine._shadow_cycle(now[0], {"S001": _ready()}, False)
    assert "S001" in [s for s, _rel in seen["real"]], seen.get("real")


def test_the_paper_gate_answers_the_same_question(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.market.on_status("S001", "H", "trading halt", now[0])
    assert engine._halted("S001") is True
    assert engine._assets_ok("S001") == (False, "halted")
