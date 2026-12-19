"""A2B-01: the live stream carries the benchmark, so condition 6 can be satisfied.

`run_session` built the live market from the tradable pool alone, and `_signals` reads the
benchmark's bars from that same market. QQQ is not tradable, so it was never in the pool: the SIP
stream never subscribed it, `bars_for("QQQ")` was [] all session, `qqq_gain_from([])` returned None,
and condition 6 was False for every name. A live session could not enter anything, and the day looked
quiet rather than broken.

This test drives the engine's own construction (`engine.live_market()`, the call `run_session` makes)
on a pool that does NOT contain QQQ - which is the real pool, and the thing every other day test
misses: tests/test_monday_scripted_day.py puts "QQQ" in NAMES, so its stream carries the benchmark and
its condition 6 works for a reason the live path does not have.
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

POOL = 190
NAMES = ["S%03d" % i for i in range(1, POOL + 1)]           # the pool, with no QQQ in it
PRINTING = ("S001", "QQQ")       # the tape prints what the stream carries: the name, and the benchmark


@pytest.fixture(autouse=True)
def _pool_without_qqq():
    """The scripted day's helpers read module globals; set them here and put them back."""
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, PRINTING
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _session(tmp_path, minutes=15):
    home = str(tmp_path)
    cfg = sd.home_config(tmp_path)
    clients = sd.brokers()
    now = [sd.at("09:29", 1)]
    clock = lambda: now[0]                                          # noqa: E731
    fakes.clear_day(home, sd.DAY)
    engine = MondayEngine(home, cfg=cfg, clients=clients, clock=clock)
    engine.attach_accounts()
    engine.watcher = sd.Watcher(engine._flat_cfg(), engine.chain.append)
    engine.preopen(now[0])
    # exactly what run_session does once the pre-open has produced the pool
    engine.market = engine.live_market()
    engine.market.on_bar = engine.record_bar
    for acc in engine.accounts.values():
        acc.market = engine.market
    tape = sd.Tape(engine.market)
    first = sd.session_minutes()[0]
    tape.open_minute(first)
    tape.late(first)
    for m in sd.session_minutes()[1:minutes]:
        tape.late(m)
        tape.open_minute(m + timedelta(minutes=1))
        now[0] = m + timedelta(minutes=1, seconds=1)
        engine.on_minute(now[0])
        engine.watcher.join(5)
    return engine, clients


def test_the_live_market_carries_the_benchmark_beside_the_pool(tmp_path):
    engine, _clients = _session(tmp_path, minutes=2)
    symbols = engine.market.symbols
    assert "QQQ" in symbols, "the live market does not carry the benchmark: %d symbols" % len(symbols)
    assert set(NAMES) <= set(symbols), "the pool lost a name"
    # the stream subscribes what the market holds, so this is what SIP is asked for
    assert symbols.count("QQQ") == 1, symbols[-3:]


def test_a_qualifying_name_enters_on_the_live_path(tmp_path):
    """The number that decides it: zero entries before the fix, at least one after."""
    engine, clients = _session(tmp_path, minutes=15)
    buys = [o for o in clients["A"].posted + clients["B"].posted
            if o.get("side") == "buy" and o.get("symbol") == "S001"]
    assert engine.market.bars_for("QQQ"), "the benchmark has no bars, so condition 6 cannot pass"
    assert buys, "no entry for a name that qualifies: condition 6 is unreachable on the live path"
    sig = engine._signals(engine.clock(), ["S001"])["S001"]
    assert sig["cond"]["c6"] is True, sig["cond"]


def test_run_session_builds_the_market_through_the_engine(tmp_path):
    """The wiring, read from the source of the call site that runs a live session.

    Without this, `live_market()` could exist and be tested while `run_session` went on building a
    pool-only market - the shape of the defect: a function that works, called by nothing.
    """
    src = inspect.getsource(engine_module.run_session)
    assert "engine.live_market()" in src, src[:400]
    assert "marketdata.LiveMarket(engine.tradeable" not in src
