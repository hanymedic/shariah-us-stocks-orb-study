"""PS2: the box's portal unit gives the running-total series a directory it can write.

`paper-trading-portal.service` mounts /var/lib/paper-trading read-only (ReadOnlyPaths, under
ProtectSystem=strict) and set no PORTAL_SERIES_DIR, so portal_model.series_home fell back to
`<PT_HOME>/portal_series` - inside the read-only mount - and the per-book running total could never be
written. The unit now sets PORTAL_SERIES_DIR to its own systemd StateDirectory, which systemd creates,
gives to the unit's user and leaves writable under ProtectSystem=strict.

The test parses the unit file, as the P2 test does, and checks the path against the unit's own
read-only and read-write lists.
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNIT = os.path.join(ROOT, "monday", "deploy", "paper-trading-portal.service")


def _directives():
    out = {}
    for line in open(UNIT):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line or line.startswith("["):
            continue
        k, v = line.split("=", 1)
        out.setdefault(k, []).append(v)
    return out


def _under(path, roots):
    path = os.path.normpath(path)
    for r in roots:
        r = os.path.normpath(r.lstrip("-+"))
        if path == r or path.startswith(r.rstrip("/") + "/"):
            return True
    return False


def test_the_series_dir_is_set_and_writable_under_the_units_sandbox():
    d = _directives()
    env = dict(e.split("=", 1) for e in d.get("Environment", []))
    series = env.get("PORTAL_SERIES_DIR")
    assert series and os.path.isabs(series), (
        "no PORTAL_SERIES_DIR: the series falls back to <PT_HOME>/portal_series, inside the read-only "
        "mount, and the running total is never written")
    read_only = [p for v in d.get("ReadOnlyPaths", []) for p in v.split()]
    assert not _under(series, read_only), (series, read_only)
    writable = [p for v in d.get("ReadWritePaths", []) for p in v.split()]
    writable += [os.path.join("/var/lib", p) for v in d.get("StateDirectory", []) for p in v.split()]
    assert _under(series, writable), (series, writable)
    # the engine's tree stays read-only to the portal
    assert _under("/var/lib/paper-trading/current", read_only), read_only
