"""A2B-10: one malformed field must not take out the whole sample.

`llama_procs=$(pgrep -c llama-server 2>/dev/null || echo 0)` - and `pgrep -c` prints `0` and exits 1
when nothing matches, so the `||` appended a second zero. The value handed to `jq --argjson` was
"0\\n0", jq rejected the line, and the sampler exited 1 without appending anything: no llama-server
running is the normal state, and it cost every sample on a quiet box.

The tests run the real script against the real `pgrep`, with the process name pointed at something
that cannot be running, so the zero comes from `pgrep` itself and not from a stub that agrees with the
fix. The control runs a stub `pgrep` that answers 2, so an implementation that simply writes 0 passes
nothing.
"""
import glob
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "monday", "deploy", "bin", "pt-env-sample")


def _systemctl(tmp_path):
    """is-active says inactive, show says 0: nothing about the engine is what these tests are for."""
    d = tmp_path / "stub"
    d.mkdir()
    p = d / "systemctl"
    p.write_text("#!/usr/bin/env bash\ncase \"$1\" in\n  show) echo 0 ;;\n  *) echo inactive ;;\nesac\n")
    p.chmod(0o755)
    return str(d)


def _run(tmp_path, extra_path="", **env_extra):
    stub = _systemctl(tmp_path)
    env = {"PATH": (stub + os.pathsep if not extra_path else extra_path + os.pathsep) + os.environ["PATH"],
           "STATE_DIR": str(tmp_path / "state"), "LOG_DIR": str(tmp_path / "log"),
           "HOME": str(tmp_path)}
    env.update(env_extra)
    return subprocess.run([SAMPLE], capture_output=True, text=True, env=env, cwd=str(tmp_path))


def _samples(tmp_path):
    lines = []
    for path in glob.glob(str(tmp_path / "log" / "env" / "host-*.jsonl")):
        with open(path) as fh:
            lines.extend(ln for ln in fh.read().splitlines() if ln.strip())
    return lines


def test_a_zero_process_count_still_writes_a_valid_sample(tmp_path):
    r = _run(tmp_path, LLAMA_PROC="pt-env-sample-no-such-process")
    assert r.returncode == 0, r.stdout + r.stderr
    lines = _samples(tmp_path)
    assert len(lines) == 1, "the sampler wrote %d sample lines; stderr: %s" % (len(lines), r.stderr)
    row = json.loads(lines[0])                     # jq's own output has to be one JSON object
    assert row["llama_procs"] == 0, row
    assert row["engine_pid"] == 0, row
    assert "load1" in row and "cpu_busy_pct" in row and row["ts"].endswith("Z"), row


def test_a_nonzero_process_count_is_recorded_as_the_number(tmp_path):
    """The control: the count is read, not always written as 0."""
    d = tmp_path / "pgrep-stub"
    d.mkdir()
    p = d / "pgrep"
    p.write_text("#!/usr/bin/env bash\necho 2\nexit 0\n")
    p.chmod(0o755)
    r = _run(tmp_path, extra_path=str(d))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = _samples(tmp_path)
    assert len(lines) == 1, r.stderr
    assert json.loads(lines[0])["llama_procs"] == 2, lines[0]
