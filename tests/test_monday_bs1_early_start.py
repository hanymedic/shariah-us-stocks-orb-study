"""BS-1: a backstop started before the session opens refuses by name, it does not sleep to the flatten.

`main` was `run(home)`, print, return 0, and `run` is a loop from the moment it is started to the
session's stop_after with a 60 second sleep. Started by a reboot at 03:00 it sits for twelve hours, and
a process sitting in a sleep loop is indistinguishable from a backstop that has run and found nothing
to do. The 12:40 timer start is inside the window and must keep running.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import backstop   # noqa: E402

DAY = "2026-12-14"


def _home(tmp_path):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    # NET: the day's hours are in today's state, so the backstop process never reads the broker's
    # calendar (with no state it built a real client and asked the paper API)
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": DAY, "session_open": "09:30", "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)
    return home


def _run(home, iso):
    return subprocess.run([sys.executable, "-m", "monday.backstop", "--home", home, "--now", iso],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_a_start_before_the_session_opens_refuses_by_name_and_records_it(tmp_path):
    home = _home(tmp_path)
    r = _run(home, "%sT03:00:00" % DAY)
    assert r.returncode == 0, r.stderr[-2000:]
    doc = json.loads(r.stdout)
    assert doc["alerts"] == []
    assert "refused" in doc, doc
    assert "03:00" in doc["refused"] and "09:30" in doc["refused"], doc["refused"]
    # the refusal is on record: silence would be the same symptom the guard exists to remove
    recs = [json.loads(x) for x in open(os.path.join(home, "log", "decisions.jsonl"))]
    assert [x["kind"] for x in recs] == ["backstop_refused"], recs
    assert recs[0]["reason"] == doc["refused"]
    assert not os.path.exists(os.path.join(home, backstop.ALERT_FILE))


def test_the_timers_own_start_is_inside_the_window_and_past_the_stop_is_not_a_refusal(tmp_path):
    """The guard is a window, not a wall: 12:40 runs, and a start after the stop exits quietly."""
    limits = {"open": "09:30", "flat_at": "15:51", "confirm_at": "15:53", "stop_after": "15:56"}
    at = lambda hhmm: backstop.datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=backstop.ET)
    assert backstop.refused_reason(limits, at("12:40")) is None
    assert backstop.refused_reason(limits, at("09:29")) is not None

    home = _home(tmp_path / "late")
    r = _run(home, "%sT16:30:00" % DAY)
    doc = json.loads(r.stdout)
    assert r.returncode == 0 and doc["alerts"] == [] and "refused" not in doc, doc
