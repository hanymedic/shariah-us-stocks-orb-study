"""GR-3: the safety nets fire at the session's own deadline, not at a fixed clock time.

`paper-close`, `paper-backstop` and `paper-confirm` were fixed at 15:50, 15:51 and 15:52, and backstop.py
hard-coded 15:51/15:53/15:56. On a 13:00 session that caught a crashed engine three hours after the close,
and a sell sent then does not execute until the next session - the one outcome these units exist to
prevent. The units now start early and wait for the day's own instants.
"""
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import backstop, deadline      # noqa: E402

ET = backstop.ET
DAY = "2026-12-24"


def _home(tmp_path, flat_by, confirm_by):
    home = str(tmp_path)
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": DAY, "flat_by": flat_by, "confirm_by": confirm_by}, f)
    return home


def test_the_backstop_deadlines_follow_the_session(tmp_path):
    short = backstop.deadlines(_home(tmp_path / "a", "12:50", "12:52"), day=DAY)
    assert (short["flat_at"], short["confirm_at"], short["stop_after"]) == ("12:51", "12:53", "12:56")
    assert short["source"] == "state"
    normal = backstop.deadlines(_home(tmp_path / "b", "15:50", "15:52"), day=DAY)
    assert (normal["flat_at"], normal["confirm_at"], normal["stop_after"]) == ("15:51", "15:53", "15:56")


def test_each_unit_waits_for_the_sessions_own_instant(tmp_path):
    home = _home(tmp_path, "12:50", "12:52")
    limits = backstop.deadlines(home, day=DAY)
    now = datetime.fromisoformat("%sT12:40:00" % DAY).replace(tzinfo=ET)
    assert deadline.seconds_until(deadline.target_instant("close", limits), now) == 600.0     # 12:50
    assert deadline.seconds_until(deadline.target_instant("backstop", limits), now) == 660.0   # 12:51
    assert deadline.seconds_until(deadline.target_instant("confirm", limits), now) == 720.0    # 12:52


def test_a_short_session_runs_close_then_backstop_then_confirmation(tmp_path):
    home = _home(tmp_path, "12:50", "12:52")
    limits = backstop.deadlines(home, day=DAY)
    now = datetime.fromisoformat("%sT12:40:00" % DAY).replace(tzinfo=ET)
    slept, ran = [], []
    for kind in ("close", "backstop", "confirm"):
        deadline.run(home, kind, now=now, sleep=slept.append, limits=limits,
                     run_command=lambda k: ran.append(k))
    assert ran == ["close", "backstop", "confirm"]
    assert slept == [600.0, 660.0, 720.0], slept


def test_the_installed_units_run_the_runner_and_do_not_lose_the_day_to_a_reboot():
    """The close and confirm units on the box: state-driven, and they run the session runner.

    These are the installed generation, dumped from /etc/systemd/system. Their timers are static
    with no [Install] block, which is recorded in the README as a real gap rather than asserted as
    correct here.
    """
    for name, kind, first in (("paper-trading-close", "close", "12:50:00"),
                              ("paper-trading-confirm", "confirm", "12:52:00")):
        svc = open(os.path.join(ROOT, "monday", "deploy", "%s.service" % name)).read()
        assert "pt-session-run %s" % kind in svc, svc
        assert "PT_HOME=/var/lib/paper-trading/current" in svc, svc
        tmr = open(os.path.join(ROOT, "monday", "deploy", "%s.timer" % name)).read()
        # the first of the day's six fires; the service acts only when the session's own instant came
        assert "America/New_York" in tmr and first in tmr, tmr


def test_the_engine_unit_restarts_on_failure_and_not_on_a_held_lock():
    svc = open(os.path.join(ROOT, "monday", "deploy", "paper-trading-engine.service")).read()
    assert "Restart=on-failure" in svc, svc
    assert "RestartPreventExitStatus=75 78" in svc, svc
    timer = open(os.path.join(ROOT, "monday", "deploy", "paper-trading-engine.timer")).read()
    assert "07:00:00 America/New_York" in timer and "Persistent=false" in timer, timer


def test_a_stale_state_file_is_not_trusted(tmp_path, monkeypatch):
    """A dead engine leaves yesterday's state, and that is exactly the case these nets exist for.

    Trusting state whenever the keys are present returned 15:50 for a 13:00 session the day after a normal
    one - the GR-3 defect inside the GR-3 fix - and 12:50 for a normal session the day after a half day.
    """
    home = _home(tmp_path, "15:50", "15:52")          # yesterday's, a normal session
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": "2026-12-23", "flat_by": "15:50", "confirm_by": "15:52"}, f)

    import monday.marketdata as md
    import monday.engine as eng

    class _Client:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setattr(md, "session_hours",
                        lambda client, day, log=None: {"day": day, "close": "13:00",
                                                       "flat_by": "12:50", "confirm_by": "12:52"})
    monkeypatch.setattr(eng, "AlpacaClient", _Client)
    limits = backstop.deadlines(home, day=DAY, now=datetime.fromisoformat("%sT12:40:00" % DAY).replace(tzinfo=ET))
    assert (limits["flat_by"], limits["confirm_by"]) == ("12:50", "12:52"), limits
    assert "stale" in limits["source"], limits["source"]


def test_the_backstop_hop_actually_reaches_backstop_run(tmp_path, monkeypatch):
    """The hop systemd depends on: deadline.run(kind="backstop") must call backstop.run, not the engine."""
    home = _home(tmp_path, "12:50", "12:52")
    called = []
    monkeypatch.setattr(backstop, "run", lambda h, **k: called.append(h) or ["alert"])
    now = datetime.fromisoformat("%sT12:51:00" % DAY).replace(tzinfo=ET)
    waited, out = deadline.run(home, "backstop", now=now, sleep=lambda s: None)
    assert called == [home] and out == ["alert"], (called, out)
