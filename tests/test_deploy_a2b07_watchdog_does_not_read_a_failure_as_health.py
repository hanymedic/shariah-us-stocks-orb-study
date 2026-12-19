"""A2B-07: the outer watchdog cannot read a failed read as health.

This is the thing that decides the engine is dead and acts, and three of its reads were written so
that not being able to look looked like nothing to report:

  - `state.json` present and unreadable came back from the reader as an empty `confirm_by`, so the
    after-confirmation gate never closed and the watchdog judged - and paged - all evening without ever
    naming the cause. With the engine healthy it wrote OK, which is the worse half: it reported a box
    it could not read.
  - `jq` missing skipped all three heartbeat timestamps silently and still wrote OK. A2B-08's verdict on
    the heartbeat's age reaches only the Python path, so on that box the age was checked by nothing.
  - a timestamp it cannot parse was `continue`d over, which is a stale quote read as a fresh one.

The fourth is the shape of the sampler's v154 defect on the other program: if the watchdog cannot write
its own log or state directory, `mkdir -p ... 2>/dev/null` failed, every `say` failed, and the run
still exited 0 having recorded nothing anywhere.

Each test drives the real script against real files. Only the clock, systemd and the presence of jq are
stubbed, and the healthy control is there so an implementation that always alerts passes nothing.
"""
import json
import os

import deploy_watchdog_harness as h


def test_an_unreadable_state_file_is_not_a_healthy_box(tmp_path):
    home, state, log, env = h.box(tmp_path)
    (home / "state.json").write_text('{"session_date": "2026-12-14", ')   # present, not JSON
    h.fresh_heartbeat(home)
    r = h.run(env, tmp_path)
    assert r.returncode == 1, "the watchdog exited %d with a state file it could not read" % r.returncode
    alert = h.alert_text(state)
    assert alert, "no ALERT_ACTIVE was written: an unreadable state file read as a healthy box"
    assert "state.json" in alert, alert
    assert "OK" not in h.watchdog_state(state), h.watchdog_state(state)


def test_a_missing_jq_does_not_hide_the_heartbeat_timestamps(tmp_path):
    """A fresh heartbeat file whose quotes are 15 minutes old, on a box without jq."""
    home, state, log, env = h.box(tmp_path, with_jq=False)
    (home / "state.json").write_text(json.dumps({"session_date": "2026-12-14", "confirm_by": "15:55"}))
    h.fresh_heartbeat(home, quote_age=900, bar_age=900)
    r = h.run(env, tmp_path)
    assert r.returncode == 1, (
        "the watchdog exited 0 with jq absent and 900s-old quotes: the three timestamps were skipped")
    alert = h.alert_text(state)
    assert "jq" in alert, alert


def test_a_timestamp_it_cannot_parse_is_not_a_fresh_one(tmp_path):
    home, state, log, env = h.box(tmp_path)
    (home / "state.json").write_text(json.dumps({"session_date": "2026-12-14", "confirm_by": "15:55"}))
    hb = h.fresh_heartbeat(home)
    hb.write_text(json.dumps({"pid": 1, "last_quote_ts": "half past nine", "last_bar_ts": ""}))
    r = h.run(env, tmp_path)
    assert r.returncode == 1, "an unparseable last_quote_ts was skipped and the box called healthy"
    assert "last_quote_ts" in h.alert_text(state), h.alert_text(state)


def test_a_watchdog_that_cannot_write_its_record_does_not_exit_zero(tmp_path):
    home, state, log, env = h.box(tmp_path)
    (home / "state.json").write_text(json.dumps({"session_date": "2026-12-14", "confirm_by": "15:55"}))
    h.fresh_heartbeat(home)
    log.write_text("this is a file, so $LOG_DIR/watchdog cannot be created\n")
    r = h.run(env, tmp_path)
    assert r.returncode != 0, "the watchdog could not record anything and exited 0"
    assert str(log) in r.stderr, r.stderr


def test_a_healthy_box_is_still_quiet(tmp_path):
    """The control: a readable state, an active engine and a fresh heartbeat alert on nothing."""
    home, state, log, env = h.box(tmp_path)
    (home / "state.json").write_text(json.dumps({"session_date": "2026-12-14", "confirm_by": "15:55"}))
    h.fresh_heartbeat(home)
    r = h.run(env, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert h.alert_text(state) == "", h.alert_text(state)
    assert h.watchdog_state(state).startswith("OK"), h.watchdog_state(state)
