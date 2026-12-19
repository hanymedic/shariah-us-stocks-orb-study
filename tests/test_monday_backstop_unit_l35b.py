"""L35b: the backstop has a unit and an entry point, or it is a paragraph and not a net.

`monday/deploy` held engine, preopen, close, confirm, watchdog and backup. There was no
`paper-backstop` service or timer and no `python -m monday.backstop`, so five passing tests described a
safety net that nothing on Monday would ever run.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import backstop   # noqa: E402

DEPLOY = os.path.join(ROOT, "monday", "deploy")


def test_the_installed_unit_and_timer_schedule_the_backstop():
    """The unit that runs on the box, asserted against the file rather than a remembered value."""
    svc = os.path.join(DEPLOY, "paper-trading-backstop.service")
    tmr = os.path.join(DEPLOY, "paper-trading-backstop.timer")
    assert os.path.exists(svc) and os.path.exists(tmr)
    unit = open(svc).read()
    # GR-3: the unit runs the deadline runner, which waits for the session's own flatten and then
    # calls monday.backstop; a fixed 15:51 in the timer was three hours late on a 13:00 session
    assert "-m monday.deadline" in unit and "--kind backstop" in unit, unit
    assert "--home /var/lib/paper-trading/current" in unit, unit
    assert "Restart=on-failure" in unit, unit
    timer = open(tmr).read()
    assert "OnCalendar=Mon..Fri *-*-* 12:40:00 America/New_York" in timer, timer
    assert "Persistent=true" in timer, timer
    assert "Unit=paper-trading-backstop.service" in timer, timer


def test_the_module_entry_point_runs_and_writes_nothing_when_nothing_is_due(tmp_path):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    with open(os.path.join(home, "log", "decisions.jsonl"), "w") as f:
        f.write(json.dumps({"kind": "close_1550", "ts_et": "2026-12-14 15:50:00 ET"}) + "\n")
        f.write(json.dumps({"kind": "close_confirmed", "ts_et": "2026-12-14 15:52:00 ET"}) + "\n")
    # NET: the day's hours are in today's state, so the backstop process never reads the broker's
    # calendar (with no state it built a real client and asked the paper API)
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": "2026-12-14", "session_open": "09:30", "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)

    # the entry point runs from the moment it starts to the session's stop_after, so a test that
    # left the clock to the wall would sleep for hours whenever it ran before the flatten. It says
    # when it is instead, which is the same thing the timer does by starting at 12:40.
    r = subprocess.run([sys.executable, "-m", "monday.backstop", "--home", home,
                        "--now", "2026-12-14T16:30:00"],
                       cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    doc = json.loads(r.stdout)
    assert doc["home"] == os.path.abspath(home) and doc["alerts"] == []
    assert not os.path.exists(os.path.join(home, backstop.ALERT_FILE))


def test_the_deploy_readme_names_it_and_enables_it():
    text = open(os.path.join(DEPLOY, "README.md")).read()
    # The box installs the reconciled units under a `paper-trading-` prefix; the tree ships them as
    # `paper-`. Either name satisfies the rule, because the rule is that the net is enabled, not that
    # it is called one thing.
    names = ("paper-backstop", "paper-trading-backstop")
    assert any(n in text for n in names) and "alert_backstop.json" in text
    # naming it is not installing it: the enable line is what makes the timer fire, and the glob above
    # copies the unit in, so a README that mentions the backstop but does not enable it installs a net
    # that never runs - the same defect one level up.
    enable = [ln for ln in text.splitlines() if "systemctl enable" in ln and "paper-" in ln]
    assert enable, text
    assert any("backstop.timer" in ln for ln in enable), enable
    assert any("| `%s.timer`" % n in text for n in names), text


def test_a_missing_flatten_alerts_even_when_no_engine_process_is_running(tmp_path):
    """GR-7 ends the engine's process at the confirmation, so the lock is free every evening.

    A free lock used to mean "the close timer took it and did the work". After GR-7 it means only that
    no engine is running - which is also what a dead engine looks like at 15:51. The record is the
    evidence, and the lock is context.
    """
    from datetime import datetime as _dt
    from monday import backstop
    import json as _json
    log = tmp_path / "log"
    log.mkdir()
    home = str(tmp_path)
    (tmp_path / "state.json").write_text(_json.dumps({"session_date": "2026-12-14",
                                                     "preopen_done": True,
                                                     "flat_by": "15:50", "confirm_by": "15:52"}))
    at_1551 = _dt(2026, 12, 14, 15, 51, tzinfo=backstop.ET)
    # `engine_holds_lock=True` means the engine really holds the lock and has gone quiet: the stuck
    # case, and the alert must say so. It said "free" before FIX 6.
    alerts = backstop.check(home, at_1551, engine_holds_lock=True, day="2026-12-14")
    assert alerts[0]["lock"] == "held", alerts[0]
    assert [a["kind"] for a in alerts] == ["flat_missing"], alerts
    # and the record is what silences it
    with open(log / "decisions.jsonl", "w") as f:
        f.write(_json.dumps({"kind": "close_1550", "at": "2026-12-14 15:50:01 ET",
                             "ts_et": "2026-12-14 15:50:01 ET",
                             "accounts": {"A": {"closed": 1, "positions_left": 0,
                                                "pending_left": 0}}}) + "\n")
        f.write(_json.dumps({"kind": "close_confirmed", "at": "2026-12-14 15:52:01 ET",
                             "ts_et": "2026-12-14 15:52:01 ET", "problems": []}) + "\n")
    at_1554 = _dt(2026, 12, 14, 15, 54, tzinfo=backstop.ET)
    assert backstop.check(home, at_1554, engine_holds_lock=True, day="2026-12-14") == []
