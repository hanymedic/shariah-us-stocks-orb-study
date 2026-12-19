"""P2: the box's portal unit passes the paths the performance view needs, and refuses to guess them.

`paper-trading-portal.service` started `serve.py --home /var/lib/paper-trading/current` with no
`--sessions`, no `--replay-dir` and no `--strict-paths`. `current` is not a dated directory, so
`performance.sessions_root` fell back to `current` itself and the performance view read one session -
the case portal/README.md warns about ("a page that looks fine and shows one session") - and looked
for the replay index and the holdout seal in `/var/lib/paper-trading/replay` only by accident of the
fallback. The unit now names both directories and runs with `--strict-paths`, as serve.py documents
for a service.

The test reads the unit file, takes its ExecStart apart, and hands the arguments to serve.py's own
argument parser, so it checks what the program will be told, not a remembered string.
"""
import json
import os
import shlex
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT = os.path.join(ROOT, "monday", "deploy", "paper-trading-portal.service")
PT_HOME = "/var/lib/paper-trading/current"
SESSIONS = "/var/lib/paper-trading/sessions"
REPLAY = "/var/lib/paper-trading/replay"


def _unit():
    env, execs = {}, []
    for line in open(UNIT):
        line = line.strip()
        if line.startswith("Environment="):
            k, v = line[len("Environment="):].split("=", 1)
            env[k] = v
        elif line.startswith("ExecStart="):
            execs.append(line[len("ExecStart="):])
    assert len(execs) == 1, execs
    argv = shlex.split(execs[0])
    # systemd expands ${VAR} from the unit's Environment= lines; do the same, from the file only
    out = []
    for a in argv:
        for k, v in env.items():
            a = a.replace("${%s}" % k, v)
        out.append(a)
    return env, out


def _parsed(argv):
    """serve.py's own parser over the unit's arguments (everything after the script path)."""
    script = [i for i, a in enumerate(argv) if a.endswith("serve.py")]
    assert script, argv
    args = argv[script[0] + 1:]
    code = ("import json, sys; sys.path.insert(0, %r); import serve; "
            "a = serve.parser().parse_args(%r); print(json.dumps(vars(a)))"
            % (os.path.join(ROOT, "portal"), args))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"]}, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_the_unit_names_the_sessions_and_the_replay_and_refuses_to_guess():
    env, argv = _unit()
    a = _parsed(argv)
    assert a["home"] == PT_HOME, a
    assert a["strict_paths"] is True, "the unit starts without --strict-paths: %r" % argv
    assert a["sessions"] == SESSIONS, a
    assert a["replay_dir"] == REPLAY, a
    # the performance view must not be pointed at the one live session as if it were the root
    assert os.path.normpath(a["sessions"]) != os.path.normpath(a["home"]), a
    # and the environment the unit sets agrees with its own command line
    assert env.get("PORTAL_SESSIONS") == SESSIONS and env.get("PORTAL_REPLAY_DIR") == REPLAY, env


def test_serve_accepts_the_unit_under_strict_paths(tmp_path):
    """With the unit's paths --strict-paths does not refuse: run main far enough to see it pass."""
    env, argv = _unit()
    script = [i for i, x in enumerate(argv) if x.endswith("serve.py")][0]
    args = argv[script + 1:]
    # --check builds one snapshot and exits; point --home at an empty directory so nothing on this
    # machine is read, and keep the unit's --sessions/--replay-dir/--strict-paths as they are
    args = [str(tmp_path) if prev == "--home" else x
            for prev, x in zip([""] + args[:-1], args)] + ["--check"]
    code = ("import sys; sys.path.insert(0, %r); import serve; raise SystemExit(serve.main(%r))"
            % (os.path.join(ROOT, "portal"), args))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"]}, timeout=120)
    assert "refusing to start" not in r.stderr, r.stderr[-2000:]
    assert r.returncode == 0, r.stderr[-2000:]
