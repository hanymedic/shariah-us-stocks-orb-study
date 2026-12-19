"""A closed shadow trade leaves the engine's open list, and is closed once.

`ShadowBook._finish` removed the trade by rebinding `st["shadow_book"]` to a new list. In the engine `st`
is the view `_shadow_state` builds each cycle - a fresh dict over `self.state`'s lists - so the rebinding
never reached `self.state["shadow_book"]`. The closed trade stayed in the engine's open list: every later
minute `track` found both legs closed and called `_finish` again, appending one more `shadow_trade_closed`
row each minute, and `_blocked` refused the stock for the rest of the day as "one open shadow position".
The unit tests drive `cycle` with their own `st` dict and never saw it.
"""
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)
from test_monday_a2b32b_shadow_trades_follow_the_candidate_rules import (   # noqa: E402
    SHADOW, _at, _ready, _settle, _shadow_minute)


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def test_a_closed_shadow_trade_leaves_the_open_list_and_is_closed_once(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    _shadow_minute(engine, now, "10:05", {SHADOW: _ready()})
    _settle(engine, now, "10:06")           # SH3: the resting entry fills when its window is read
    assert [t["symbol"] for t in engine.state["shadow_book"]] == [SHADOW]
    through = round(float(engine.state["shadow_book"][0]["stop"]) - 0.05, 2)
    at = _at(engine, now, "11:31")
    engine.market.on_trade(SHADOW, through, 100, at - timedelta(seconds=40))
    engine.market.on_trade(SHADOW, through, 100, at - timedelta(seconds=1))
    for hhmm in ("11:31", "11:32", "11:33"):
        at = _at(engine, now, hhmm)
        engine.market.on_quote(SHADOW, through, round(through + 0.01, 2), at - timedelta(seconds=1))
        engine._shadow_cycle(at, {}, False)
    assert engine.state["shadow_book"] == [], (
        "a closed shadow trade stayed in the engine's open list: %r" % (engine.state["shadow_book"],))
    closed = engine.state["shadow_book_closed"]
    assert len(closed) == 1, "the same shadow trade was closed %d times" % len(closed)
