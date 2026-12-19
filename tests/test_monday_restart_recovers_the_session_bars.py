"""A restart after the open must recover the session's bars, 2026-12-14.

The engine's 12:44 restart came back with no bars from before 12:44. `run_session` guarded the
recovery with `not state["bars_backfilled"].at`, and the morning's 09:52:46 backfill had written that
record, so the guard was false and `on_process_start` never ran. The new process then held only the
bars that arrived after it started: `opening_range`, which reads the 09:30-09:34 candles, returned
None for every name, condition 1 could not hold for any of them, and no entry could fire for the rest
of the session. The page showed it as "no_opening_range" 190 times, and as condition 1 failing for
all 120 scored names.

The state's `bars_backfilled` record is a log of the last backfill, not evidence that the current
process holds those bars. The question is asked of the market's own bar list now.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)
from monday import engine as engine_module                         # noqa: E402
from monday import signals                                         # noqa: E402


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _morning_bars(symbol="S001"):
    return [{"t": "2026-12-14T14:3%d:00.000Z" % m, "o": 100.0, "h": 100.5 + m * 0.01,
             "l": 99.5, "c": 100.2, "v": 1000} for m in range(5)]


def test_the_mornings_backfill_record_does_not_suppress_a_restart(tmp_path):
    """The red case: the state says a backfill ran at 09:52, and this process holds nothing."""
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.state["bars_backfilled"] = {"at": "2026-12-14 09:52:46 ET", "bars": 4002}
    now[0] = sd.at("12:44", 1)
    assert engine.state.get("preopen_done") is True
    assert engine.state.get("session_date") == sd.DAY
    assert not engine.market.bars_for("QQQ"), "the restarted market must start with no bars"
    assert engine.needs_session_backfill() is True, (
        "a process that started at 12:44 and holds no bars was told it needs no backfill: opening_range "
        "is None from then on and condition 1 cannot hold for any name")


def test_the_recovery_leaves_an_opening_range_for_a_name_that_traded_at_the_open(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.state["bars_backfilled"] = {"at": "2026-12-14 09:52:46 ET"}
    now[0] = sd.at("12:44", 1)
    calls = []

    def fake_backfill(when=None, **kw):
        calls.append(when)
        engine.market.load({"S001": _morning_bars()}, {})
        return {"ok": True}

    engine.backfill_session_bars = fake_backfill
    engine.load_prior_session_bars = lambda *a, **k: None
    engine.apply_atr_calibration = lambda *a, **k: None
    # what the session's guard asked before this change, evaluated on the same state
    old_guard = bool(engine.state.get("preopen_done")
                     and engine.state.get("session_date") == now[0].strftime("%Y-%m-%d")
                     and now[0].strftime("%H:%M") > engine_module.session_start(engine)
                     and not (engine.state.get("bars_backfilled") or {}).get("at"))
    assert old_guard is False, "the fixture no longer reproduces the 12:44 restart"
    assert engine.recover_session(now[0]) is True, "the restart recovery never ran"
    assert calls, "the recovery was reported as run but no backfill happened"
    got = engine.market.bars_for("S001")
    assert got, "the recovery ran but no bars landed in the market"
    orh, _orl = signals.opening_range(got)
    assert orh is not None, (
        "the market holds no 09:30-09:34 candle after the recovery, so condition 1 cannot hold: "
        "bars %r" % [b.get("t") for b in got][:6])


def test_a_market_that_already_holds_the_session_is_not_backfilled_again(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    now[0] = sd.at("12:44", 1)
    engine.market.load({"QQQ": _morning_bars("QQQ")}, {})
    assert engine.needs_session_backfill() is False, (
        "a process that already holds the session's bars asked for them again")
    assert engine.recover_session(now[0]) is False, "the recovery ran over a market that already had bars"


def test_before_the_open_nothing_is_asked_for(tmp_path):
    engine, _now, _home = _engine_ready_to_trade(tmp_path)          # the fixture's clock is 09:25
    assert engine.needs_session_backfill() is False, (
        "the 07:00 pre-market process asked for the session's bars before the session opened")
