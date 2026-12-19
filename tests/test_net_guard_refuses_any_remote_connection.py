"""NET: no test, and no process a test starts, may open a connection to anything but loopback.

The suite runs on the box beside real paper keys; a test that built a real broker client could read
or send orders on the real paper accounts A and B. Each case below makes a real attempt and proves
the guard in tests/conftest.py refused it and recorded it (so the test that made it would fail).
"""
import os
import socket
import subprocess
import sys
import threading

import pytest

import conftest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_NET = ("192.0.2.1", 443)        # TEST-NET-1: never routable, never a real host


def _grew(before):
    return conftest.net_attempts()[before:]


@pytest.mark.netguard_selftest
def test_an_in_process_connection_is_refused_and_recorded():
    before = len(conftest.net_attempts())
    with pytest.raises(conftest.netguard.NetworkBlocked):
        socket.create_connection(TEST_NET, timeout=1)
    assert any("192.0.2.1" in ln for ln in _grew(before))


@pytest.mark.netguard_selftest
def test_a_name_lookup_of_the_broker_is_refused():
    before = len(conftest.net_attempts())
    with pytest.raises(conftest.netguard.NetworkBlocked):
        socket.getaddrinfo("paper-api.alpaca.markets", 443)
    assert any("paper-api.alpaca.markets" in ln for ln in _grew(before))


@pytest.mark.netguard_selftest
def test_the_broker_client_refuses_to_exist_under_the_guard():
    from monday.accounts import AlpacaClient
    before = len(conftest.net_attempts())
    with pytest.raises(RuntimeError):
        AlpacaClient("k", "s")
    assert _grew(before)


@pytest.mark.netguard_selftest
def test_a_subprocess_with_a_clean_env_is_still_guarded():
    before = len(conftest.net_attempts())
    code = "import socket; socket.create_connection(('192.0.2.1', 443), 1)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"PATH": os.environ.get("PATH", "")}, timeout=60)
    assert r.returncode != 0 and "NetworkBlocked" in r.stderr, r.stderr
    assert any("192.0.2.1" in ln for ln in _grew(before))


@pytest.mark.netguard_selftest
def test_an_isolated_subprocess_cannot_build_a_broker_client():
    """-I ignores PYTHONPATH (no sitecustomize); the client itself honours the guard variable."""
    before = len(conftest.net_attempts())
    code = ("import sys; sys.path.insert(0, %r); from monday.accounts import AlpacaClient; "
            "AlpacaClient('k', 's').get('/v2/account')" % ROOT)
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                       env={"PATH": os.environ.get("PATH", "")}, timeout=60)
    assert r.returncode != 0, r.stdout
    assert _grew(before)


def test_loopback_stays_open():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    t = threading.Thread(target=lambda: srv.accept()[0].close())
    t.start()
    socket.create_connection(("127.0.0.1", port), timeout=5).close()
    t.join(5)
    srv.close()


def test_no_proxy_can_carry_a_remote_request_past_the_loopback_allowance():
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        assert k not in os.environ
