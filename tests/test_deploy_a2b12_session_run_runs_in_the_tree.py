"""A2B-12 (the half in pt-session-run): the close and confirm steps run in the tree, not in whatever
directory the caller happened to be in.

The other half of the finding was the two units: `paper-trading-close.service` and
`paper-trading-confirm.service` now carry `WorkingDirectory=/opt/paper-trading`. That covers systemd
starting them. It does not cover the script being run by an operator, from a checkout, or by a unit
that has lost the line - and `python -m monday.engine` needs the package importable from the working
directory. Without the directory, the step that flattens the book at 15:50 and the step that confirms
the close run in the wrong tree or not at all, and the failure looks like a Python import error at the
one moment of the day nothing can be retried.

The tests run the real script with a stand-in interpreter that records the directory it was started in,
so the assertion is about where the engine step ran, not about the script's text.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SESSION_RUN = os.path.join(ROOT, "monday", "deploy", "bin", "pt-session-run")


def _due_now():
    """An ET wall-clock time a few minutes ago: always due, never at the midnight edge."""
    return subprocess.run(["date", "-d", "-5 minutes", "+%H:%M"],
                          capture_output=True, text=True,
                          env=dict(os.environ, TZ="America/New_York")).stdout.strip()


def _today_et():
    """Today's session date in New York: pt-session-run refuses a state for any other day (F10)."""
    return subprocess.run(["date", "+%F"], capture_output=True, text=True,
                          env=dict(os.environ, TZ="America/New_York")).stdout.strip()


def _setup(tmp_path, key="flat_by"):
    home = tmp_path / "home"
    home.mkdir()
    (home / "state.json").write_text(json.dumps({"session_date": _today_et(), key: _due_now()}))
    stub = tmp_path / "python-stub"
    stub.write_text("#!/usr/bin/env bash\n"
                    'printf \'cwd=%s|args=%s\\n\' "$(pwd)" "$*" > "$FAKE_ENGINE_RECORD"\n'
                    "exit 0\n")
    stub.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "PT_HOME": str(home), "PT_STATE": str(home / "state.json"),
           "PT_SESSION_LOG": str(tmp_path / "session-run.log"), "ENGINE_PYTHON": str(stub),
           "FAKE_ENGINE_RECORD": str(tmp_path / "record.txt")}
    return env


def _record(tmp_path):
    line = (tmp_path / "record.txt").read_text().strip()
    cwd, args = line.split("|", 1)
    return cwd.split("=", 1)[1], args.split("=", 1)[1]


def test_the_step_runs_in_the_tree_not_the_callers_directory(tmp_path):
    tree = tmp_path / "paper-trading"
    tree.mkdir()
    env = _setup(tmp_path)
    env["APP_DIR"] = str(tree)
    r = subprocess.run([SESSION_RUN, "close"], capture_output=True, text=True, env=env,
                       cwd=str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    cwd, args = _record(tmp_path)
    assert cwd == str(tree), (
        "the close step ran in %s, so `python -m monday.engine` had to find the package there" % cwd)
    assert "monday.engine close" in args and "--home" in args, args


def test_confirm_also_runs_in_the_tree(tmp_path):
    tree = tmp_path / "paper-trading"
    tree.mkdir()
    env = _setup(tmp_path, key="confirm_by")
    env["APP_DIR"] = str(tree)
    r = subprocess.run([SESSION_RUN, "confirm"], capture_output=True, text=True, env=env,
                       cwd=str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    cwd, args = _record(tmp_path)
    assert cwd == str(tree), cwd
    assert "monday.engine confirm" in args, args


def test_a_missing_tree_is_a_failure_and_not_a_step_run_somewhere_else(tmp_path):
    env = _setup(tmp_path)
    env["APP_DIR"] = str(tmp_path / "no-such-tree")
    r = subprocess.run([SESSION_RUN, "close"], capture_output=True, text=True, env=env,
                       cwd=str(tmp_path))
    assert r.returncode != 0, "a missing tree was stepped over and the engine ran anyway"
    assert not (tmp_path / "record.txt").exists(), "the engine step ran without its tree"
    assert "no-such-tree" in r.stderr, r.stderr
