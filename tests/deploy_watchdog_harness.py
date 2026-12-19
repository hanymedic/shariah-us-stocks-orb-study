"""A stand-in box for the outer watchdog: a clock it can be told, a systemd that answers, a PATH that
can be missing jq.

The watchdog asks three programs about the world - `date`, `systemctl`, `jq` - and reads its own files.
Nothing else is faked: /proc, `stat`, the log and state directories are the real ones, so a test here
fails for a reason that would happen on the box.
"""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHDOG = os.path.join(ROOT, "monday", "deploy", "bin", "pt-outer-watchdog")

_DATE = """#!/usr/bin/env python3
import os, subprocess, sys
args = sys.argv[1:]
hhmm = os.environ.get("FAKE_HHMM", "10:00")
dow = os.environ.get("FAKE_DOW", "2")
today = os.environ.get("FAKE_TODAY", "2026-12-14")
fmt = args[-1] if args else ""
if fmt == "+%u":
    print(dow); sys.exit(0)
if fmt == "+%F":
    print(today); sys.exit(0)
if fmt == "+%H:%M":
    if "-d" in args:
        expr = args[args.index("-d") + 1].replace("today", today)
        sys.exit(subprocess.call(["/usr/bin/date", "-d", expr, "+%H:%M"]))
    print(hhmm); sys.exit(0)
sys.exit(subprocess.call(["/usr/bin/date"] + args))
"""

_SYSTEMCTL = """#!/usr/bin/env bash
case "$1" in
  is-active)  echo "${STUB_STATE:-inactive}" ;;
  is-enabled) echo "${STUB_ENABLED:-enabled}" ;;
  show)       echo "${STUB_MAINPID:-0}" ;;
  *)          echo "" ;;
esac
"""

# everything the watchdog runs, so a PATH can be built with or without jq in it
_NEEDED = ("bash", "env", "stat", "hostname", "python3", "mkdir", "rm", "grep", "sed", "sort", "tr",
           "cat", "awk", "ls")


def stub_bin(tmp_path, with_jq=True):
    """A directory of the programs the watchdog runs, plus stubs for date and systemctl."""
    d = tmp_path / ("bin-with-jq" if with_jq else "bin-no-jq")
    d.mkdir()
    for name in _NEEDED:
        target = subprocess.run(["bash", "-lc", "command -v %s" % name],
                                capture_output=True, text=True).stdout.strip()
        if target:
            (d / name).symlink_to(target)
    if with_jq:
        jq = subprocess.run(["bash", "-lc", "command -v jq"], capture_output=True, text=True).stdout.strip()
        assert jq, "this test needs jq on the machine running it"
        (d / "jq").symlink_to(jq)
    for name, body in (("date", _DATE), ("systemctl", _SYSTEMCTL)):
        p = d / name
        p.write_text(body)
        p.chmod(0o755)
    return str(d)


def box(tmp_path, with_jq=True, **env_extra):
    """A PT_HOME/STATE_DIR/LOG_DIR triple and the environment to run the watchdog in."""
    home = tmp_path / "home"
    state = tmp_path / "state"
    log = tmp_path / "log"
    home.mkdir(exist_ok=True)
    env = {"PATH": stub_bin(tmp_path, with_jq=with_jq), "HOME": str(tmp_path),
           "PT_HOME": str(home), "STATE_DIR": str(state), "LOG_DIR": str(log),
           "FAKE_HHMM": "10:00", "FAKE_DOW": "2", "FAKE_TODAY": "2026-12-14",
           "STUB_STATE": "active", "STUB_ENABLED": "enabled"}
    env.update({k: str(v) for k, v in env_extra.items()})
    return home, state, log, env


def run(env, cwd):
    return subprocess.run([WATCHDOG], capture_output=True, text=True, env=env, cwd=str(cwd))


def fresh_heartbeat(home, quote_age=0, bar_age=0):
    """A heartbeat.json whose mtime is now and whose timestamps are `quote_age` seconds old."""
    import json
    import time
    now = time.time()
    def stamp(age):
        return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now - age))
    (home / "heartbeat.json").write_text(json.dumps(
        {"pid": 1, "last_quote_ts": stamp(quote_age), "last_bar_ts": stamp(bar_age)}))
    return home / "heartbeat.json"


def log_text(log):
    p = log / "watchdog" / "outer-watchdog.log"
    return p.read_text() if p.exists() else ""


def alert_text(state):
    p = state / "watchdog" / "ALERT_ACTIVE"
    return p.read_text().strip() if p.exists() else ""


def watchdog_state(state):
    p = state / "watchdog" / "state"
    return p.read_text().strip() if p.exists() else ""
