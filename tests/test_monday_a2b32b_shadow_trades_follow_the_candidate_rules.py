"""A2B-28 and A2B-32, measured on the shadow book's own trades.

SPEC v09 §8.5: a book is offered names that are ready, in the locked set, not halted and inside the entry
window, and the virtual books' and the shadow book's candidates are built by the same rules from the same
sources. §3.6: all three paths ask the stream's `statuses` channel.

The earlier tests read only the `real_candidates` argument - the list of the ACCOUNTS' names the shadow is
compared against. The shadow's own names were never restricted: `_shadow_cycle` applied the window and the
halt to `real` alone and handed the unfiltered signals to `ShadowBook.cycle`, which opened from `ready` and
its lock list. A ready shadow name at 15:31 opened a trade, and so did a halted one. These tests read the
trades the book actually holds.

Its open trades are still marked and exited outside the window (A2B-34): only the opening is restricted.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)

SHADOW = "S150"


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _ready(sym=SHADOW):
    return {"symbol": sym, "ready": True, "rel_strength": 1.0, "stock_gain": 1.5, "qqq_gain": 0.2,
            "atr14": 0.5, "orh": 99.0, "ask": 100.01, "bid": 100.0, "vwap": 99.5, "ema9": 99.6,
            "cond": {k: True for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
            "bar_ts": "2026-12-14T10:03:00-05:00"}


def _at(engine, now, hhmm):
    at = datetime.fromisoformat("%sT%s:02" % (engine.state["session_date"], hhmm)).replace(
        tzinfo=now[0].tzinfo)
    now[0] = at
    return at


def _quote(engine, at, sym=SHADOW, bid=100.0, ask=100.01, last=100.0):
    q = at - timedelta(seconds=1)
    engine.market.on_trade(sym, last, 500, q)
    engine.market.on_quote(sym, bid, ask, q)


def _shadow_minute(engine, now, hhmm, sigs, **quote):
    at = _at(engine, now, hhmm)
    _quote(engine, at, **quote)
    # the candle this cycle decides on opened a minute before it: its §4.4 decision moment (close + 2 s)
    # is this cycle's instant, one second after the quote above
    candle = (at.replace(second=0) - timedelta(minutes=1)).isoformat()
    sigs = {s: dict(v, bar_ts=candle) for s, v in sigs.items()}
    engine._shadow_cycle(at, sigs, False)
    return at


def _open_shadow(engine):
    # SH3: an entry is a resting limit first, so a working order counts as the entry it sent
    return ([t["symbol"] for t in engine.state.get("shadow_book") or []]
            + [o["symbol"] for o in engine.state.get("shadow_pending") or []])


def _settle(engine, now, hhmm):
    """SH3: a later cycle reads the working order's resting window and books the fill."""
    engine._shadow_cycle(_at(engine, now, hhmm), {}, False)


def _preconditions(engine):
    assert SHADOW in set(engine.shadow_names), "the fixture needs %s in the lock's shadow list" % SHADOW
    assert engine.shadow is not None


def test_a_ready_shadow_name_after_the_last_entry_minute_opens_nothing(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _preconditions(engine)
    _shadow_minute(engine, now, "15:31", {SHADOW: _ready()})
    assert _open_shadow(engine) == [], (
        "the shadow book opened %r at 15:31, after the last permitted entry minute (A2B-32, §8.5)"
        % (_open_shadow(engine),))


def test_a_halted_shadow_name_opens_nothing(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _preconditions(engine)
    engine.market.on_status(SHADOW, "H", "trading halt", now[0])
    assert engine._halted(SHADOW) is True
    _shadow_minute(engine, now, "10:05", {SHADOW: _ready()})
    assert _open_shadow(engine) == [], (
        "the shadow book opened a name the statuses channel says is halted: %r (A2B-28, §3.6)"
        % (_open_shadow(engine),))


def test_a_ready_unhalted_shadow_name_inside_the_window_still_opens(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _preconditions(engine)
    _shadow_minute(engine, now, "10:05", {SHADOW: _ready()})
    assert _open_shadow(engine) == [SHADOW], (
        "a ready, unhalted shadow name inside the window opened nothing: the restriction is too "
        "strict (%r)" % (_open_shadow(engine),))


def test_a_name_that_resumed_opens_again(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _preconditions(engine)
    engine.market.on_status(SHADOW, "H", "trading halt", now[0])
    engine.market.on_status(SHADOW, "T", "resumed", now[0])
    assert engine._halted(SHADOW) is False
    _shadow_minute(engine, now, "10:05", {SHADOW: _ready()})
    assert _open_shadow(engine) == [SHADOW], _open_shadow(engine)


def test_an_open_shadow_trade_is_still_marked_and_exited_outside_the_window(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _preconditions(engine)
    _shadow_minute(engine, now, "10:05", {SHADOW: _ready()})
    _settle(engine, now, "10:06")
    assert _open_shadow(engine) == [SHADOW]
    trade = engine.state["shadow_book"][0]
    stop = float(trade["stop"])
    # 15:31, outside the window, and the name is halted as well: a print through the stop still closes
    # the trade, because neither restriction applies to what is already open
    engine.market.on_status(SHADOW, "H", "trading halt", now[0])
    at = _at(engine, now, "15:31")
    through = round(stop - 0.05, 2)
    # the last trade the snapshot reads is the close of the last completed minute: a print through the
    # stop in 15:30, sealed by the next print in 15:31
    engine.market.on_trade(SHADOW, through, 100, at - timedelta(seconds=40))
    engine.market.on_trade(SHADOW, through, 100, at - timedelta(seconds=1))
    engine.market.on_quote(SHADOW, through, round(through + 0.01, 2), at - timedelta(seconds=1))
    engine._shadow_cycle(at, {SHADOW: dict(_ready(), ready=False)}, False)
    closed = engine.state.get("shadow_book_closed") or []
    assert [c["symbol"] for c in closed] == [SHADOW], (
        "an open shadow trade was not exited outside the window: %r" % (closed,))
    assert closed[0]["a"]["rules"] == ["stop"], closed[0]["a"]
    assert closed[0]["t_out"].endswith("15:31:02 ET"), closed[0]["t_out"]
