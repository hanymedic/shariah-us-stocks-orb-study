"""A2B-06 (the half in pt-outer-watchdog): a refusal turns the session off only when it is today's.

The engine half is fixed: `_mark_refused` writes `session_refused_day` beside `session_refused`, in one
place, and a retry clears both. This is the reader. The watchdog used to go OFF on the bare presence of
the key - `[ -n "$(read_state_k session_refused)" ] && window_off "no session today"` - and `state.json`
outlives the process that wrote it. A Friday refusal was still sitting there on Monday, where the
watchdog read it and reported the session OFF for a day nobody had judged yet: a wrong OFF hides a dead
engine all session, and it did so without one line saying why.

The reader now goes OFF only when the reason is present AND its day is today in ET, and alerts instead
when the day is old or missing - the direction A2B-06b asks for, because a wrong alert costs one line
in a log and a wrong OFF costs the session.
"""
import json

import deploy_watchdog_harness as h


def _state(home, **fields):
    base = {"session_date": fields.pop("session_date", "2026-12-14"), "confirm_by": "15:55"}
    base.update(fields)
    (home / "state.json").write_text(json.dumps(base))


def test_a_refusal_from_another_day_does_not_turn_the_session_off(tmp_path):
    """Friday's refusal, Monday's session, and an engine that is not running."""
    home, state, log, env = h.box(tmp_path, FAKE_DOW="1", FAKE_TODAY="2026-12-14", STUB_STATE="inactive")
    _state(home, session_date="2026-12-11",
           session_refused="FeedRefused: feed=sip was requested and the stream refused",
           session_refused_day="2026-12-11")
    h.fresh_heartbeat(home)
    r = h.run(env, tmp_path)
    assert r.returncode == 1, "the watchdog reported the session OFF on a day nobody had judged"
    assert not h.watchdog_state(state).startswith("OFF"), h.watchdog_state(state)
    alert = h.alert_text(state)
    assert "2026-12-11" in alert, alert
    assert "engine unit is inactive" in alert, (
        "the dead engine was not reported; the alert only named the refusal: %s" % alert)


def test_a_refusal_for_today_still_turns_the_session_off(tmp_path):
    """The control: today's refusal is the one case where OFF is right."""
    home, state, log, env = h.box(tmp_path, FAKE_DOW="1", FAKE_TODAY="2026-12-14", STUB_STATE="inactive")
    _state(home, session_refused="FeedRefused: the calendar refused the session",
           session_refused_day="2026-12-14")
    h.fresh_heartbeat(home)
    r = h.run(env, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert h.watchdog_state(state).startswith("OFF"), h.watchdog_state(state)
    assert h.alert_text(state) == "", h.alert_text(state)


def test_a_refusal_with_no_day_alerts_instead_of_turning_the_session_off(tmp_path):
    """A state file from before the engine wrote the day: it cannot say it is today's."""
    home, state, log, env = h.box(tmp_path, FAKE_DOW="1", FAKE_TODAY="2026-12-14", STUB_STATE="active")
    _state(home, session_refused="FeedRefused: the calendar refused the session")
    h.fresh_heartbeat(home)
    r = h.run(env, tmp_path)
    assert r.returncode == 1, "a refusal with no day was taken as today's"
    assert not h.watchdog_state(state).startswith("OFF"), h.watchdog_state(state)
    assert "no day" in h.alert_text(state), h.alert_text(state)
