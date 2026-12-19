"""The replay gate inside pytest, the lock, and repository hygiene."""
import fcntl
import json
import os
import re
import subprocess
import sys

import pytest

import replay
import scenarios
from conftest import ENGINE_DIR, HARNESS_DIR, ROOT


# ---------------------------------------------------------------- every replay scenario
@pytest.mark.parametrize("name", sorted(scenarios.SCENARIOS))
def test_replay_scenario(name):
    scen, checks = scenarios.SCENARIOS[name]
    art = replay.run_case(name, scen)
    try:
        res = replay.run_checks(art, checks)
        bad = [r for r in res if not r["ok"]]
        assert art.error is None, art.error
        assert not bad, "\n".join("%s: %s" % (r["check"], r["detail"]) for r in bad)
        assert art.chain["ok"], art.chain["error"]
    finally:
        import shutil
        shutil.rmtree(art.root, ignore_errors=True)


def test_run_all_exit_code_is_zero():
    r = subprocess.run([sys.executable, os.path.join(HARNESS_DIR, "run_all.py"), "-q"],
                       capture_output=True, text=True, cwd=ENGINE_DIR)
    assert r.returncode == 0, r.stdout + r.stderr


# ---------------------------------------------------------------- the single-instance lock
def test_locked_out_instance_does_not_touch_the_chain(eng):
    """A second engine instance used to append 'cycle_skipped_locked' to system.jsonl while the
    holder was mid-cycle. Two writers on one chain can read the same head and fork it."""
    holder = open(eng.LOCK_PATH, "a+")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)

    class NoApi:
        def __init__(self):
            raise AssertionError("a locked-out instance must not call the broker")
    eng.Api = NoApi
    try:
        eng.main()
    finally:
        holder.close()
    assert not os.path.exists(os.path.join(eng.LOG, "system.jsonl"))
    assert not os.path.exists(eng.HEAD_PATH)
    skips = os.path.join(eng.BASE, "lock_skips.log")
    assert os.path.exists(skips) and "another engine instance holds the lock" in open(skips).read()


def test_pt_home_env_var_moves_the_data_directory(tmp_path):
    code = ("import engine, json; print(json.dumps([engine.BASE, engine.LOG, engine.STATE_PATH]))")
    env = dict(os.environ, PT_HOME=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ENGINE_DIR, env=env)
    base, log, state = json.loads(out.stdout)
    assert base == str(tmp_path) and log == str(tmp_path / "log") and state == str(tmp_path / "state.json")


def test_verify_cli_on_friday_session():
    """The Friday session's chain, recomputed by the CLI that wrote it.

    The record moved to its own branch on 13 December 2026 (recorded-session-2026-12-11), so on main
    the directory is not there and there is nothing here to verify. The branch runs this test for
    real, on the session it was written for.
    """
    log = os.path.join(ROOT, "sessions", "2026-12-11", "log")
    if not os.path.isdir(log):
        pytest.skip("the session record is on the branch recorded-session-2026-12-11, not in this tree")
    r = subprocess.run([sys.executable, os.path.join(ENGINE_DIR, "engine.py"), "verify", "--log", log],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "chain VERIFIED" in r.stdout and "4130e7c91465397c" in r.stdout


# ---------------------------------------------------------------- hygiene
SECRET_PATTERNS = [
    re.compile(r"\bPK[A-Z0-9]{16,}\b"),                 # Alpaca key ids
    re.compile(r"\b[A-Za-z0-9/+]{38,42}\b(?=.*secret)", re.I),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
]


def _tracked_text_files():
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=ROOT).stdout.split()
    for rel in out:
        if rel.endswith((".py", ".json", ".jsonl", ".md", ".txt", ".csv", ".yml", ".yaml", ".toml", ".ini", ".cfg")):
            yield rel


def test_no_secrets_in_tracked_files():
    hits = []
    for rel in _tracked_text_files():
        text = open(os.path.join(ROOT, rel), errors="ignore").read()
        for pat in SECRET_PATTERNS:
            m = pat.search(text)
            if m:
                hits.append((rel, m.group(0)[:12]))
    assert not hits, hits


def test_creds_file_is_ignored():
    r = subprocess.run(["git", "check-ignore", "engine/creds.json"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0


@pytest.mark.parametrize("rel", ["legacy/engine/config.json", "portal/fixtures/state.json",
                                 "portal/fixtures/portal_live.json", "universe/manifest_v02.json"])
def test_json_files_parse(rel):
    json.load(open(os.path.join(ROOT, rel)))


def test_python_files_compile():
    r = subprocess.run([sys.executable, "-m", "compileall", "-q", "legacy/engine", "universe", "tests"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
