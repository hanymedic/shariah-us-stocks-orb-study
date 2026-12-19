"""A2B-32: the shadow book opens entries only inside the entry window.

`on_minute` runs the shadow cycle before `_entries` builds its restricted candidate list, and the shadow's
own list was built from readiness and rank alone. So the shadow accepted a ready name at 15:31 - an entry
after the last permitted minute - in the book that exists to be the counterfactual of the accounts, which
were correctly refusing. The auditor's reproduction: a passing 15:31 signal from the stock and benchmark
bars, and the shadow's opening timestamp was 15:31 ET.

Its open trades still mark and exit outside the window; only the opening is restricted.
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
            "orh": 99.0, "ask": 100.01,
            "cond": {k: True for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
            "bar_ts": "2026-12-14T10:03:00-05:00"}


def _offered(engine, now, hhmm):
    seen = {}

    def capture(now_, st, signals, snaps, real_candidates, taken, slots_free_before, force_flat,
                halted=False, offered=None):
        seen["real"] = list(real_candidates)
        return []

    engine.shadow.cycle = capture
    at = datetime.fromisoformat("%sT%s:02" % (engine.state["session_date"], hhmm)).replace(
        tzinfo=now[0].tzinfo)
    now[0] = at
    engine._shadow_cycle(at, {"S001": _ready()}, False)
    return [s for s, _rel in seen.get("real") or []]


def test_the_shadow_is_not_offered_an_entry_after_the_window(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    assert _offered(engine, now, "15:31") == [], (
        "the shadow book was offered an entry at 15:31, after the last permitted minute")


def test_the_shadow_is_still_offered_one_inside_the_window(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    assert _offered(engine, now, "10:05") == ["S001"], (
        "the window check closed the shadow book for the whole day")
