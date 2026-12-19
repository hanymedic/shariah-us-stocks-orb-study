"""A2B-05: the engine publishes a heartbeat when it starts, not only when its first cycle ends.

The outer watchdog is `OnBootSec=120s`, `OnUnitActiveSec=60s`, and its own Description says "alerts
after two minutes of silence" (monday/deploy/paper-trading-outer-watchdog.timer). The engine's only
heartbeat writer was `_mark_and_publish`, which runs inside a decision cycle, and the engine's timer
starts the process at 07:00 while the first cycle is after the 09:30 open. So from 07:00 until the
first cycle there was no fresh heartbeat for over two hours, and the watchdog's two-minute rule had
nothing true to read.

This asks the watchdog's own `check` - the function that decides whether a page goes out - about the
heartbeat the engine writes when it prepares the session, before any cycle.
"""
import json
import os
import sys
from datetime import timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)

from monday import watchdog                                        # noqa: E402


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _alerts(home, now):
    return [a["kind"] for a in watchdog.check(home, now=now.astimezone(timezone.utc),
                                              pid_alive=lambda pid: True)]


def test_the_session_publishes_a_heartbeat_before_its_first_cycle(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    path = os.path.join(home, "heartbeat.json")
    assert not os.path.exists(path), "a heartbeat already exists: this test is not looking at a start"
    assert "no_heartbeat" in _alerts(home, now[0]), (
        "the fixture is wrong: the watchdog sees a heartbeat before the session starts")

    engine.begin_live_session()

    assert os.path.exists(path), (
        "the engine started and wrote no heartbeat: the outer watchdog's two-minute rule reads "
        "nothing true from 07:00 until the first cycle")
    hb = json.load(open(path))
    assert hb.get("pid") == os.getpid(), hb.get("pid")
    assert hb.get("minute") == "09:25", hb.get("minute")
    kinds = _alerts(home, now[0])
    assert "no_heartbeat" not in kinds and "engine_stale" not in kinds, kinds
