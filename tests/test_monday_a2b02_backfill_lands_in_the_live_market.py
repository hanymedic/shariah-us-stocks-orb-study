"""A2B-02: a restart's bar backfill lands in the live market, or the backfill says it did not.

`backfill_session_bars` fetched today's bars from the REST source and then:

    if loaded and self.market is not None and hasattr(self.market, "load"):
        self.market.load(loaded, {}, minute=now)

`load` existed only on `ReplayMarket`. On the live class the guard was False, so the call was skipped,
and the state and the log recorded `{"names": 2, "bars": 7620}` for a market that held none. A record
saying 7,620 bars landed when the market has none is worse than a refusal: VWAP and EMA9 start at the
restart and nothing says so.

`LiveMarket.load` now installs the bars the tape has not already produced, in time order, and the
backfill refuses - by name, in the state and the log - when the market it is given cannot take them.
"""
import inspect
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
import test_monday_scripted_day as sd                              # noqa: E402

from monday import engine as engine_module, marketdata             # noqa: E402
from monday.engine import MondayEngine                             # noqa: E402

POOL = 12
NAMES = ["S%03d" % i for i in range(1, POOL + 1)]


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _engine(tmp_path, market=None):
    home = str(tmp_path)
    cfg = sd.home_config(tmp_path)
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(NAMES)}
    clients = {"data": sd.DataClient("data", daily_bars=daily),
               "A": fakes.FakeAccountClient("A", prices={"S001": (100.0, 100.01)}),
               "B": fakes.FakeAccountClient("B", prices={"S001": (100.0, 100.01)})}
    now = [sd.at("09:29", 1)]
    clock = lambda: now[0]                                          # noqa: E731
    fakes.clear_day(home, sd.DAY)
    engine = MondayEngine(home, cfg=cfg, clients=clients, clock=clock)
    engine.attach_accounts()
    engine.watcher = sd.Watcher(engine._flat_cfg(), engine.chain.append)
    engine.preopen(now[0])
    engine.market = market if market is not None else engine.live_market()
    engine.market.on_bar = engine.record_bar
    for acc in engine.accounts.values():
        acc.market = engine.market
    return engine, now, home


def test_the_backfill_lands_in_the_live_market(tmp_path):
    engine, now, _home = _engine(tmp_path)
    assert isinstance(engine.market, marketdata.LiveMarket)
    assert engine.market.bars_for("S001") == [], "the market already has bars: not a restart"
    now[0] = sd.at("09:45", 1)
    res = engine.backfill_session_bars(now[0], names=["S001"])
    assert res.get("ok") is True, res
    landed = engine.market.bars_for("S001")
    assert landed, "the backfill reported success and the live market holds nothing"
    state = engine.state.get("bars_backfilled") or {}
    assert state.get("bars") == len(landed), (state, len(landed))
    assert state.get("names") == 1, state
    stamps = [str(b["t"]) for b in landed]
    assert stamps == sorted(stamps), "the backfilled bars are not in time order"


def test_the_backfill_refuses_when_the_market_cannot_take_bars(tmp_path):
    """No `hasattr` that turns a missing capability into a success."""
    class NoLoadMarket(marketdata.LiveMarket):
        load = None                      # the capability is gone, as it was on the old live class

    market = NoLoadMarket(["S001"])
    market.on_bar = None
    engine, now, _home = _engine(tmp_path, market=market)
    now[0] = sd.at("09:45", 1)
    res = engine.backfill_session_bars(now[0], names=["S001"])
    assert res.get("ok") is False, res
    assert "market" in str(res.get("reason") or ""), res
    state = engine.state.get("bars_backfilled") or {}
    assert state.get("bars") == 0 and state.get("names") == 0, state
    assert engine.market.bars_for("S001") == []
