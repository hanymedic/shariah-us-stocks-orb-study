"""F10: pt-session-run acts only on today's session.

`close` and `confirm` read `flat_by` / `confirm_by` from state.json and ran the engine step once the
time had come, without asking whose day the state described. A state.json left by an earlier session
(the pre-open did not run today, or wrote elsewhere) carries that day's times, so the 15:50 close
would flatten and the 15:52 confirm would "verify" on a session that is over. The script now compares
`session_date` with today's date in America/New_York and refuses with exit 65 when they differ.

The tests run the real script with a stand-in interpreter that records whether the engine step ran.
"""
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SESSION_RUN = os.path.join(ROOT, "monday", "deploy", "bin", "pt-session-run")
STALE_EXIT = 65


def _et(fmt, delta=None):
    args = ["date"] + (["-d", delta] if delta else []) + [fmt]
    return subprocess.run(args, capture_output=True, text=True,
                          env=dict(os.environ, TZ="America/New_York")).stdout.strip()


def _setup(tmp_path, state):
    home = tmp_path / "home"
    home.mkdir()
    tree = tmp_path / "tree"
    tree.mkdir()
    (home / "state.json").write_text(json.dumps(state))
    stub = tmp_path / "python-stub"
    stub.write_text("#!/usr/bin/env bash\n"
                    'printf \'args=%s\\n\' "$*" > "$FAKE_ENGINE_RECORD"\n'
                    "exit 0\n")
    stub.chmod(0o755)
    return {"PATH": os.environ["PATH"], "PT_HOME": str(home), "PT_STATE": str(home / "state.json"),
            "PT_SESSION_LOG": str(tmp_path / "session-run.log"), "ENGINE_PYTHON": str(stub),
            "APP_DIR": str(tree), "FAKE_ENGINE_RECORD": str(tmp_path / "record.txt")}


def _run(tmp_path, step, state):
    env = _setup(tmp_path, state)
    return subprocess.run([SESSION_RUN, step], capture_output=True, text=True, env=env,
                          cwd=str(tmp_path))


def test_a_close_on_yesterdays_state_is_refused_and_runs_nothing(tmp_path):
    yesterday = _et("+%F", "-1 day")
    r = _run(tmp_path, "close", {"session_date": yesterday, "flat_by": _et("+%H:%M", "-5 minutes")})
    assert r.returncode == STALE_EXIT, (r.returncode, r.stderr)
    assert not (tmp_path / "record.txt").exists(), "the close ran on yesterday's state"
    assert "ALERT" in r.stderr and yesterday in r.stderr and _et("+%F") in r.stderr, r.stderr


def test_a_confirm_on_an_old_state_is_refused_and_runs_nothing(tmp_path):
    r = _run(tmp_path, "confirm", {"session_date": "2026-12-11",
                                   "confirm_by": _et("+%H:%M", "-5 minutes")})
    assert r.returncode == STALE_EXIT, (r.returncode, r.stderr)
    assert not (tmp_path / "record.txt").exists(), "the confirm ran on an old state"
    assert "2026-12-11" in r.stderr, r.stderr


def test_an_old_refusal_is_not_todays_quiet_no_session(tmp_path):
    """A refusal written for another day does not make today's step exit 0 quietly."""
    r = _run(tmp_path, "close", {"session_date": "2026-12-11", "flat_by": None,
                                 "session_refused": "holiday"})
    assert r.returncode == STALE_EXIT, (r.returncode, r.stderr)
    assert not (tmp_path / "record.txt").exists()


def test_a_state_with_no_session_date_is_refused(tmp_path):
    r = _run(tmp_path, "close", {"flat_by": _et("+%H:%M", "-5 minutes")})
    assert r.returncode == STALE_EXIT, (r.returncode, r.stderr)
    assert not (tmp_path / "record.txt").exists()


def test_todays_state_still_runs_the_step(tmp_path):
    r = _run(tmp_path, "close", {"session_date": _et("+%F"), "flat_by": _et("+%H:%M", "-5 minutes")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "monday.engine close" in (tmp_path / "record.txt").read_text()
