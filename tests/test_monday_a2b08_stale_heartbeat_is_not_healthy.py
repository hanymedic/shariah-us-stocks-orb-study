"""The status verdict read the heartbeat's age and did not judge it.

`monday.watchdog state` prints `heartbeat.age_sec`, and its verdict was computed from the unit state,
`chain_ok` and the alert logs only. A box whose engine stopped writing at 09:40 but whose unit is still
`active`, whose last heartbeat verified the chain and which wrote no alert answered `verdict: "ok"` with
`age_sec: 600` in the same document - the staleness the command displays never reached the one word an
outside watcher acts on. The `check()` loop already refuses that heartbeat as `engine_stale` at
`heartbeat_stale_sec`; the status command, which is what an operator runs, did not.

The same line counted every line in the alert logs, including the informational record the watchdog
writes about itself when no alert address is configured, so a healthy box with a fresh heartbeat could
answer `attention` because the log said it could not send mail. An informational row is a statement of
what the watchdog cannot do, not a fault in the engine.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import watchdog                                        # noqa: E402

NOW = 1765728000.0          # a fixed instant; both cases are stated in seconds from it


def _home(tmp_path, hb_age, alert_lines=(), cfg=None):
    home = str(tmp_path)
    hb = {"at": "2026-12-14 10:00:00 ET", "at_epoch": NOW - hb_age, "minute": "10:00", "pid": 4242,
          "feed": "sip", "market": "OPEN", "chain_ok": True, "chain_head": "abc123",
          "records": 900, "chain_verified": "full"}
    with open(os.path.join(home, "heartbeat.json"), "w") as f:
        json.dump(hb, f)
    if alert_lines:
        with open(os.path.join(home, "watchdog_alerts.jsonl"), "w") as f:
            for line in alert_lines:
                f.write(json.dumps(line) + "\n")
    if cfg is not None:
        with open(os.path.join(home, "config.json"), "w") as f:
            json.dump({"watchdog": cfg}, f)
    return home


def _active(monkeypatch):
    class R:
        stdout = "active"
        stderr = ""
        returncode = 0

    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: R())


def test_a_stale_heartbeat_is_not_a_healthy_verdict(tmp_path, monkeypatch):
    _active(monkeypatch)
    home = _home(tmp_path, hb_age=600)
    doc = watchdog.state(home, now=NOW)
    assert doc["heartbeat"]["age_sec"] == 600.0
    assert doc["verdict"] != "ok", doc["verdict_reasons"]
    assert any(r.startswith("heartbeat_stale") for r in doc["verdict_reasons"]), doc["verdict_reasons"]


def test_a_fresh_heartbeat_with_only_the_no_alert_address_note_is_ok(tmp_path, monkeypatch):
    _active(monkeypatch)
    home = _home(tmp_path, hb_age=8, alert_lines=[
        {"kind": "no_alert_address", "severity": "informational", "alert": False,
         "detail": "no alert address configured; alerts go to the log only",
         "ts_et": "2026-12-14 10:00:00 ET"}])
    doc = watchdog.state(home, now=NOW)
    assert doc["alert_count"] == 1
    assert doc["verdict"] == "ok", doc["verdict_reasons"]


def test_a_real_alert_in_the_log_is_still_attention(tmp_path, monkeypatch):
    _active(monkeypatch)
    home = _home(tmp_path, hb_age=8, alert_lines=[
        {"kind": "feed_drop", "feed_age_sec": 400, "limit_sec": 120,
         "detail": "no market-data message for more than two minutes"}])
    doc = watchdog.state(home, now=NOW)
    assert doc["verdict"] == "attention", doc["verdict_reasons"]
