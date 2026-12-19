"""A2B-25: the prior session's bars are loaded on a normal day, not only on a restart.

EA-29 gave the live ATR the calibration's series: `load_prior_session_bars` reads the last sixteen
five-minute bars before today's open and `_signals` hands them to `compute_signal`. The only caller was
`on_process_start`, and `run_session` calls that only when the process started AFTER the open
(`state.preopen_done and session_date == today and clock > session_start and not bars_backfilled`). On
a normal day the engine starts at 07:00 and pre-opens at 09:25, so the loader never ran: `prior_bars`
stayed empty and the opening ATR measured today's bars alone - the mismatch EA-29 exists to remove,
removed only for a restart.

The EA-29 test drove `load_prior_session_bars` directly, which is why it passed while the live path
never called it. This one drives the preparation `run_session` performs, and fails if that preparation
does not exist.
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

from monday import engine as engine_module                         # noqa: E402
from monday.engine import MondayEngine                             # noqa: E402

POOL = 12
NAMES = ["S%03d" % i for i in range(1, POOL + 1)]
PRIOR_DAY = "2026-12-11"                     # the Friday before the scripted Monday


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


class FiveMinuteData(sd.DataClient):
    """The data client the prior-session read needs: five-minute bars, the previous session's tail."""

    def five_minute_bars(self, sym):
        rows = []
        # B4: 14:20-15:55, inside the session. This ran to 16:35, and a print after the close is not
        # a session minute (§2.7), so the window it asserted held eight post-close bars
        for i in range(20):
            minute = 14 * 60 + 20 + i * 5
            rows.append({"t": "%sT%02d:%02d:00-05:00" % (PRIOR_DAY, minute // 60, minute % 60),
                         "o": 100.0, "h": 100.2, "l": 99.8, "c": 100.1, "v": 5000.0})
        return rows

    def get(self, path, params=None, data=False):
        if data and path == "/v2/stocks/bars":
            params = params or {}
            if str(params.get("timeframe")) == "5Min":
                syms = [s for s in str(params.get("symbols", "")).split(",") if s]
                return 200, {"bars": {s: self.five_minute_bars(s) for s in syms},
                             "next_page_token": None}
        return super().get(path, params, data=data)


def _engine_ready_to_trade(tmp_path):
    home = str(tmp_path)
    cfg = sd.home_config(tmp_path)
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(NAMES)}
    data = FiveMinuteData("data", daily_bars=daily)
    clients = {"data": data,
               "A": fakes.FakeAccountClient("A", prices={"S001": (100.0, 100.01)}),
               "B": fakes.FakeAccountClient("B", prices={"S001": (100.0, 100.01)})}
    now = [sd.at("09:25", 1)]
    clock = lambda: now[0]                                          # noqa: E731
    fakes.clear_day(home, sd.DAY)
    engine = MondayEngine(home, cfg=cfg, clients=clients, clock=clock)
    engine.attach_accounts()
    engine.watcher = sd.Watcher(engine._flat_cfg(), engine.chain.append)
    engine.preopen(now[0])
    # the market run_session builds, so the tape can print into it
    engine.market = engine.live_market()
    engine.market.on_bar = engine.record_bar
    for acc in engine.accounts.values():
        acc.market = engine.market
    return engine, now, home


def _drive(engine, now, minutes=6):
    """Feed the tape and run the cycles, the way a session does, from 09:30."""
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


def test_the_live_path_loads_the_prior_session_before_the_first_cycle(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    prep = getattr(engine, "begin_live_session", None)
    assert prep is not None, (
        "run_session has no session preparation to drive: the prior session is loaded only through "
        "on_process_start, which a normal day never reaches (A2B-25)")
    prep()
    prior = engine.prior_bars or {}
    assert prior, "no prior-session bars after the live path prepared the session"
    assert set(NAMES) <= set(prior), sorted(set(NAMES) - set(prior))
    rows = prior["S001"]
    assert len(rows) == 16, "the window is the last sixteen five-minute bars, got %d" % len(rows)
    assert all(str(r["t"]).startswith(PRIOR_DAY) for r in rows), rows[-1]


def test_the_opening_signal_is_judged_on_that_window(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.begin_live_session()
    _drive(engine, now)
    sig = engine._signals(now[0], ["S001"])["S001"]
    assert engine.prior_bars.get("S001"), "the prior window is gone by the time the signal runs"
    assert sig.get("atr14") is not None, (
        "the opening ATR is None with the prior window loaded: %r" % (sig.get("atr14"),))


def test_run_session_prepares_the_session_through_the_engine(tmp_path):
    """The wiring, read from the source of the call site that runs a live session."""
    src = inspect.getsource(engine_module.run_session)
    assert "engine.begin_live_session()" in src, src[:400]
