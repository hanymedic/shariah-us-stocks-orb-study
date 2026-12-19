"""Test-only network guard (NET): no test, and no process a test starts, may reach the network.

The suite runs on the box beside real paper keys, so a test that builds a real broker client could
read or send orders on the real paper accounts. When PT_TEST_NO_NETWORK=1 this module replaces the
socket entry points: a connection or name lookup to anything but loopback raises NetworkBlocked and
is appended to the file named by PT_TEST_NET_LOG, so an attempt that the caller swallows (a broker
client answers status 0, a backstop falls back to 15:50) still fails the test that made it.

tests/conftest.py installs it in the pytest process and puts this directory on PYTHONPATH for every
subprocess a test starts, where Python loads it as `sitecustomize` at start-up. A Python started with
-I/-E ignores PYTHONPATH; for those, monday.accounts.AlpacaClient refuses on the same variable.
"""
import ipaddress
import os
import socket

ENV = "PT_TEST_NO_NETWORK"
LOG_ENV = "PT_TEST_NET_LOG"
_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


class NetworkBlocked(RuntimeError):
    """A test reached for the network. Deliberately not an OSError: no retry loop may absorb it."""


def is_loopback(host):
    if host is None:
        return True                      # getaddrinfo(None, port): the local wildcard
    if isinstance(host, bytes):
        host = host.decode(errors="replace")
    host = str(host).strip("[]").lower()
    if host in _LOCAL_NAMES or host == "":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _record(what, target):
    line = "%s pid=%d %s %r\n" % (what, os.getpid(), "blocked", target)
    path = os.environ.get(LOG_ENV)
    if path:
        try:
            with open(path, "a") as f:
                f.write(line)
        except OSError:
            pass
    ATTEMPTS.append(line.strip())


ATTEMPTS = []
_installed = False


def install():
    global _installed
    if _installed:
        return
    _installed = True
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def _check(sock, address, what):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            if not is_loopback(address[0]):
                _record(what, address)
                raise NetworkBlocked("test network guard: %s to %r refused (only loopback is allowed "
                                     "under PT_TEST_NO_NETWORK=1)" % (what, address))

    def connect(self, address):
        _check(self, address, "connect")
        return real_connect(self, address)

    def connect_ex(self, address):
        _check(self, address, "connect")
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if not is_loopback(host):
            _record("getaddrinfo", host)
            raise NetworkBlocked("test network guard: name lookup of %r refused" % (host,))
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.getaddrinfo = getaddrinfo


def _chain_next_sitecustomize():
    """Run the sitecustomize this one shadows, so the interpreter starts as it would without us."""
    here = os.path.dirname(os.path.abspath(__file__))
    import sys
    for entry in sys.path:
        if not entry or os.path.abspath(entry) == here:
            continue
        cand = os.path.join(entry, "sitecustomize.py")
        if os.path.isfile(cand):
            try:
                with open(cand) as f:
                    exec(compile(f.read(), cand, "exec"), {"__name__": "sitecustomize", "__file__": cand})
            except Exception:
                pass
            return


if __name__ == "sitecustomize":
    if os.environ.get(ENV) == "1":
        install()
    _chain_next_sitecustomize()
