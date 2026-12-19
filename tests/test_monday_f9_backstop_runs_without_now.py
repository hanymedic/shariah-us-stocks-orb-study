"""F9: the backstop's own entry point runs with its normal default, the wall clock.

`main` parsed `--now` as optional ("default is the wall clock") and then called
`now.strftime(...)` on the None it left behind, so `python -m monday.backstop --home DIR`, the form
the module documents for the timer, raised AttributeError before it read a file. The wall clock is
taken in America/New_York when `--now` is not given.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import backstop   # noqa: E402
from monday import engine as engine_mod   # noqa: E402

DAY = "2026-12-14"


def _clock(hhmm):
    """A datetime whose now() is a fixed ET instant on DAY; everything else is the real class."""
    real = backstop.datetime

    class Clock(real):
        calls = []

        @classmethod
        def now(cls, tz=None):
            cls.calls.append(tz)
            return real.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=backstop.ET)
    return Clock


def _home(tmp_path):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    # today's state carries the session's instants, so the deadlines need no calendar read
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": DAY, "flat_by": "15:50", "confirm_by": "15:52",
                   "session_open": "09:30", "preopen_done": True}, f)
    return home


def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the backstop must not reach the broker in this test")
    monkeypatch.setattr(engine_mod, "AlpacaClient", refuse)


def test_main_without_now_runs_on_the_wall_clock_before_the_open(tmp_path, monkeypatch, capsys):
    home = _home(tmp_path)
    _no_network(monkeypatch)
    clock = _clock("03:00")
    monkeypatch.setattr(backstop, "datetime", clock)
    rc = backstop.main(["--home", home])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["alerts"] == [] and "refused" in doc, doc
    assert "03:00" in doc["refused"], doc
    assert clock.calls and clock.calls[0] is backstop.ET, clock.calls
    recs = [json.loads(x) for x in open(os.path.join(home, "log", "decisions.jsonl"))]
    assert [r["kind"] for r in recs] == ["backstop_refused"] and recs[0]["day"] == DAY


def test_main_without_now_after_the_stop_checks_once_and_exits(tmp_path, monkeypatch, capsys):
    home = _home(tmp_path)
    _no_network(monkeypatch)
    with open(os.path.join(home, "log", "decisions.jsonl"), "w") as f:
        f.write(json.dumps({"kind": "close_1550", "ts_et": DAY + " 15:50:00 ET"}) + "\n")
        f.write(json.dumps({"kind": "close_confirmed", "ts_et": DAY + " 15:52:00 ET"}) + "\n")
    monkeypatch.setattr(backstop, "datetime", _clock("16:30"))
    rc = backstop.main(["--home", home])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["alerts"] == [] and "refused" not in doc, doc
    assert not os.path.exists(os.path.join(home, backstop.ALERT_FILE))
