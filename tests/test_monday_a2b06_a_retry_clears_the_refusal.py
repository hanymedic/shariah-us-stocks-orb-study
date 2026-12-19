"""A2B-06: a refusal describes the attempt, not the day.

`_refusal` writes `state["session_refused"]` and nothing clears it. A same-day retry that pre-opens
successfully therefore leaves the old reason in `state.json` beside `preopen_done: true`, and the outer
watchdog - which reads whether the value exists, not whether it is today's - reports the session OFF and
stops judging the service. A recovered session then looks like a refused one to the only thing watching
it from outside.

The pre-open now clears the previous refusal as it starts, records what it cleared, and writes a new one
only if this attempt fails. The watchdog half of the finding is in monday/deploy/bin/pt-outer-watchdog,
which is not in this tree; this is the half the engine owns.
"""
import os
import sys
from datetime import timedelta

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


def test_a_successful_retry_does_not_leave_the_old_refusal(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    assert engine.state.get("preopen_done") is True
    engine.state["session_refused"] = "FeedRefused: feed=sip was requested and the stream refused"
    engine.save_state(now[0])           # the refusal has to survive in state.json, as a real one does
    # the retry: the same pre-open, run again, succeeding - it loads the saved state first
    engine.preopen(now[0])
    assert not engine.state.get("session_refused"), (
        "a successful pre-open left the earlier refusal in state: the outer watchdog reads that key "
        "and reports the session OFF")
    cleared = engine.state.get("refusal_cleared") or {}
    assert "FeedRefused" in str(cleared.get("was") or ""), cleared
    import json as _json
    path = os.path.join(engine.log_dir, "system.jsonl")
    kinds = [_json.loads(ln).get("event") for ln in open(path) if ln.strip()]
    assert "session_refusal_cleared" in kinds, kinds[-8:]
