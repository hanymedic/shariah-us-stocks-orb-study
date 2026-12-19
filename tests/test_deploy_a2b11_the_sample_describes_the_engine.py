"""A2B-11: the sample describes the process that is doing the work, not the lock wrapper.

`pt-engine-run` took the single-instance lock with `flock file command`, and flock forks and execs the
command, so the pid systemd reports as the unit's MainPID is flock's and the engine is its child. Every
per-PID number in `pt-env-sample` - affinity, rss, cpu ticks, threads - was read off the wrapper: a
process that holds a file and waits. The engine's own memory and cpu were never recorded, so a latency
number could not be read against the engine's own workload, which is what the sampler exists for.

Two halves, one finding. `pt-engine-run` now opens the lock on a file descriptor and execs the engine,
so the process systemd supervises IS the engine; and `pt-env-sample` follows the unit's MainPID to the
process whose command line is monday.engine, so it describes the engine even when the wrapper is still
there (the installed copy, or a restart mid-deploy). The sample keeps the unit's own pid beside it as
engine_unit_pid.

Both tests use real processes and the real /proc: the wrapper in the first one is a real parent with a
real python child holding 300 MB, and the second one compares the recorded pid with the pid the kernel
gave the script, which is what "the unit's MainPID is the engine" means.
"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "monday", "deploy", "bin")
SAMPLE = os.path.join(BIN, "pt-env-sample")
ENGINE_RUN = os.path.join(BIN, "pt-engine-run")


def _systemctl(tmp_path, main_pid):
    d = tmp_path / "stub"
    d.mkdir()
    p = d / "systemctl"
    p.write_text("#!/usr/bin/env bash\ncase \"$1\" in\n  show) echo %s ;;\n  *) echo inactive ;;\nesac\n"
                 % main_pid)
    p.chmod(0o755)
    return str(d)


def _samples(tmp_path):
    lines = []
    for path in (tmp_path / "log" / "env").glob("host-*.jsonl"):
        lines.extend(ln for ln in path.read_text().splitlines() if ln.strip())
    return lines


# ---------------------------------------------------------------- the sampler half
@pytest.fixture
def wrapper_tree(tmp_path):
    """A parent process whose child is a python holding 300 MB, with monday.engine in its argv.

    That is the shape flock leaves on the box: MainPID is the parent, the work is the child.
    """
    pidfile = tmp_path / "engine.pid"
    child = ("import os,time\n"
             "b=bytearray(300*1024*1024)\n"
             "open(%r,'w').write(str(os.getpid()))\n"
             "time.sleep(120)\n" % str(pidfile))
    wrapper = ("import subprocess,sys,time\n"
               "args=['mon'+'day.engine','run','--home','x']\n"
               "subprocess.Popen([sys.executable,'-c',%r]+args)\n"
               "time.sleep(120)\n" % child)
    parent = subprocess.Popen([sys.executable, "-c", wrapper])
    deadline = time.time() + 20
    while time.time() < deadline and not pidfile.exists():
        time.sleep(0.05)
    if not pidfile.exists():
        parent.kill()
        pytest.fail("the child process never started")
    engine_pid = int(pidfile.read_text())
    try:
        yield parent.pid, engine_pid
    finally:
        for pid in (engine_pid, parent.pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        parent.wait(timeout=10)


def test_the_sample_reads_the_engine_not_the_process_holding_the_lock(tmp_path, wrapper_tree):
    main_pid, engine_pid = wrapper_tree
    stub = _systemctl(tmp_path, main_pid)
    env = {"PATH": stub + os.pathsep + os.environ["PATH"], "STATE_DIR": str(tmp_path / "state"),
           "LOG_DIR": str(tmp_path / "log"), "HOME": str(tmp_path), "LLAMA_PROC": "no-such-process-xyz"}
    r = subprocess.run([SAMPLE], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    rows = [json.loads(ln) for ln in _samples(tmp_path)]
    assert len(rows) == 1, r.stderr
    row = rows[0]
    assert row["engine_pid"] == engine_pid, (
        "the sample describes pid %s (the unit's main process), not %s (the process running the engine)"
        % (row["engine_pid"], engine_pid))
    assert row["engine_unit_pid"] == main_pid, row
    assert row["engine_rss_kb"] > 200 * 1024, (
        "engine_rss_kb %s is the wrapper's, not the 300 MB child's" % row["engine_rss_kb"])
    assert row["engine_threads"] >= 1, row


# ---------------------------------------------------------------- the engine-run half
def _fake_app(tmp_path):
    app = tmp_path / "app"
    (app / ".venv" / "bin").mkdir(parents=True)
    py = app / ".venv" / "bin" / "python"
    py.write_text("#!/usr/bin/env bash\n"
                  'if [[ "${1:-}" == "-V" ]]; then echo "Python 3.10.12"; exit 0; fi\n'
                  'printf \'pid=%s|ppid=%s|cwd=%s|args=%s\\n\' "$$" "$PPID" "$(pwd)" "$*" '
                  '> "$FAKE_PY_RECORD"\n'
                  "exit 0\n")
    py.chmod(0o755)
    (app / "m.py").write_text("# stands in for the tree the startup record hashes\n")
    return app


def _engine_env(tmp_path, app, main_pid=0):
    stub = _systemctl(tmp_path, main_pid)
    return {"PATH": stub + os.pathsep + os.environ["PATH"], "APP_DIR": str(app),
            "STATE_DIR": str(tmp_path / "state"), "LOG_DIR": str(tmp_path / "log"),
            "PT_HOME": str(tmp_path / "home"), "HOME": str(tmp_path),
            "FAKE_PY_RECORD": str(tmp_path / "record.txt")}


def test_engine_run_hands_the_lock_to_the_engine_so_the_unit_pid_is_the_engine(tmp_path):
    app = _fake_app(tmp_path)
    (tmp_path / "state").mkdir()
    env = _engine_env(tmp_path, app)
    p = subprocess.Popen([ENGINE_RUN], env=env, cwd=str(tmp_path))
    assert p.wait(timeout=60) == 0
    pid, ppid, cwd, args = (tmp_path / "record.txt").read_text().strip().split("|")
    record = {"pid": pid.split("=", 1)[1], "ppid": ppid.split("=", 1)[1],
              "cwd": cwd.split("=", 1)[1], "args": args.split("=", 1)[1]}
    assert int(record["pid"]) == p.pid, (
        "the engine ran as pid %s while the unit's main process was %s: systemd's per-unit numbers, and "
        "every per-PID sample, describe the wrapper" % (record["pid"], p.pid))
    assert record["cwd"] == str(app), record
    assert "monday.engine run" in record["args"], record
    startup = (tmp_path / "log" / "engine" / "startup.log").read_text()
    assert "Python 3.10.12" in startup, startup


def test_engine_run_still_refuses_a_second_instance_with_75(tmp_path):
    app = _fake_app(tmp_path)
    (tmp_path / "state").mkdir()
    env = _engine_env(tmp_path, app)
    holder = open(tmp_path / "state" / "engine.lock", "a+")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        p = subprocess.Popen([ENGINE_RUN], env=env, cwd=str(tmp_path))
        assert p.wait(timeout=60) == 75, "a second instance must exit 75, not start"
    finally:
        holder.close()
    assert not (tmp_path / "record.txt").exists(), "the engine ran while another instance held the lock"
