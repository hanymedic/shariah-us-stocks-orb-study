"""Shared fixtures for the test suite.

The engine keeps its paths and clock in module globals (BASE, LOG, HEAD_PATH, now_et, Api ...).
Every fixture here loads a fresh copy of engine.py and points those globals at a temporary
directory, so no test can touch the recorded Friday session or another test's files.
"""
import importlib.util
import json
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# the earlier engine now lives under legacy/ (GR-24): its tests follow it there
ENGINE_DIR = os.path.join(ROOT, "legacy", "engine")
HARNESS_DIR = os.path.join(ENGINE_DIR, "harness")
SESSION_FRI = os.path.join(ROOT, "sessions", "2026-12-11")

# ef415cf0 removed sessions/2026-12-11 from main; the recorded session now lives on the
# recorded-session-2026-12-11 branch. The evidence tests below skip when the directory is
# absent and run unchanged when it is present - the skip condition is the missing record,
# never an exception.
FRIDAY_RECORD_ABSENT = (
    "sessions/2026-12-11 is not in this tree: ef415cf0 removed it from main and the recorded "
    "session now lives on the recorded-session-2026-12-11 branch, so this evidence test skips "
    "here and passes wherever the record is present"
)
needs_friday = pytest.mark.skipif(not os.path.isdir(SESSION_FRI), reason=FRIDAY_RECORD_ABSENT)
UNIVERSE_DIR = os.path.join(ROOT, "universe")

for p in (ENGINE_DIR, HARNESS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

EST = timezone(timedelta(hours=-5))

# ---------------------------------------------------------------- NET: no network from any test
# The suite is run on the box before a deploy, beside the real paper keys. A test that builds the
# engine without a fake client gets a real broker client, which could read or send orders on the
# real paper accounts. The guard below makes any connection or name lookup to a non-loopback address
# fail the test that made it, in this process and in every subprocess a test starts.
import subprocess  # noqa: E402
import tempfile  # noqa: E402

NETGUARD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "netguard")
_ng_spec = importlib.util.spec_from_file_location("pt_netguard", os.path.join(NETGUARD_DIR, "sitecustomize.py"))
netguard = importlib.util.module_from_spec(_ng_spec)
_ng_spec.loader.exec_module(netguard)
NET_LOG = os.path.join(tempfile.mkdtemp(prefix="pt-netguard-"), "attempts.log")
open(NET_LOG, "w").close()


def _remove_net_log_dir():
    # N4: the folder lives for the whole run, so every subprocess a test starts can append to the
    # log; it goes when the session ends (and, should the session never finish, when Python exits)
    shutil.rmtree(os.path.dirname(NET_LOG), ignore_errors=True)


import atexit  # noqa: E402

atexit.register(_remove_net_log_dir)
# a proxy on loopback would carry a remote request past a loopback allowance: no proxy in tests
_PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def _guard_env(env):
    for k in _PROXY_VARS:
        env.pop(k, None)
    env[netguard.ENV] = "1"
    env[netguard.LOG_ENV] = NET_LOG
    parts = [p for p in (env.get("PYTHONPATH") or "").split(os.pathsep) if p]
    if NETGUARD_DIR not in parts:
        env["PYTHONPATH"] = os.pathsep.join([NETGUARD_DIR] + parts)
    return env


_guard_env(os.environ)
netguard.install()

_real_popen_init = subprocess.Popen.__init__


def _guarded_popen_init(self, *args, **kwargs):
    # a test that hands a subprocess its own clean env still hands it the guard
    if kwargs.get("env") is not None:
        kwargs["env"] = _guard_env(dict(kwargs["env"]))
    return _real_popen_init(self, *args, **kwargs)


subprocess.Popen.__init__ = _guarded_popen_init


def net_attempts():
    with open(NET_LOG) as f:
        return [ln for ln in f.read().splitlines() if ln.strip()]


@pytest.fixture(autouse=True)
def _no_network(request):
    before = len(net_attempts())
    yield
    if request.node.get_closest_marker("netguard_selftest"):
        return
    new = net_attempts()[before:]
    if new:
        pytest.fail("NET: this test (or a process it started) reached for the network %d time(s); "
                    "give it a fake client:\n  %s" % (len(new), "\n  ".join(new[:10])), pytrace=False)



def load_engine():
    spec = importlib.util.spec_from_file_location("engine_under_test", os.path.join(ENGINE_DIR, "engine.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def eng(tmp_path):
    """A fresh engine module whose log, state and head live in tmp_path."""
    mod = load_engine()
    log = tmp_path / "log"
    log.mkdir()
    mod.BASE = str(tmp_path)
    mod.LOG = str(log)
    mod.HEAD_PATH = str(log / "head.json")
    mod.STATE_PATH = str(tmp_path / "state.json")
    mod.CONFIG_PATH = str(tmp_path / "config.json")
    mod.LOCK_PATH = str(tmp_path / "engine.lock")
    return mod


@pytest.fixture
def friday_log(tmp_path):
    """A private copy of the recorded Friday log, safe to tamper with."""
    if not os.path.isdir(SESSION_FRI):
        pytest.skip(FRIDAY_RECORD_ABSENT)
    dst = tmp_path / "friday" / "log"
    shutil.copytree(os.path.join(SESSION_FRI, "log"), dst)
    return str(dst)


@pytest.fixture
def cfg():
    with open(os.path.join(ENGINE_DIR, "config.json")) as f:
        return json.load(f)


def at(hhmm, day="2026-12-11"):
    """An ET-aware datetime for a session minute, the way the engine sees its clock."""
    return datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=EST)


def bar(hhmm, o, h, l, c, v, day="2026-12-11"):
    """One Alpaca-style 1-minute bar; t is UTC like the API returns it."""
    t = datetime.fromisoformat(f"{day}T{hhmm}:00").replace(tzinfo=EST).astimezone(timezone.utc)
    return {"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": o, "h": h, "l": l, "c": c, "v": v}


def pytest_sessionfinish(session, exitstatus):
    _remove_net_log_dir()


def pytest_configure(config):
    config.addinivalue_line("markers", "netguard_selftest: a test that makes a network attempt on purpose "
                                       "to prove the NET guard refuses it")


@pytest.fixture(autouse=True)
def _sessions_root_in_tmp(tmp_path):
    """PS1: the confirmation files each day under $PT_SESSIONS (default /var/lib/paper-trading/sessions).
    No test may write the box's path, so every test gets its own root unless it sets another. Set
    directly, not through `monkeypatch`, so a test's own `monkeypatch.undo()` cannot drop it."""
    old = os.environ.get("PT_SESSIONS")
    os.environ["PT_SESSIONS"] = str(tmp_path / "_pt_sessions")
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PT_SESSIONS", None)
        else:
            os.environ["PT_SESSIONS"] = old
