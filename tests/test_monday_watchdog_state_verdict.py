"""The documented command said ok while both close guards said the close failed.

`monday.watchdog state` is the one line an outside watcher reads, and its verdict was
`active in ("active", None) and hb.get("chain_ok") is not False and not alerts`, where `alerts` came
only from `watchdog_alerts.jsonl` and `watchdog.jsonl`. `alert_1552.json` was read into `alert_files`
and never reached the verdict, and `alert_backstop.json` was not read at all. So a home where the
15:50 flatten failed, the backstop wrote its alert at 15:51 and the confirmation wrote its alert at
15:52 answered `verdict: "ok"`, `alert_count: 0`, `alerts: []`, with the file sitting in the output.

The other two arms of the same line treated silence as health: `active in ("active", None)` counted a
`systemctl is-active` that answered nothing as a running engine, and `hb.get("chain_ok") is not False`
counted a heartbeat that never carried a chain verdict as a verified chain. The engine writes
`chain_ok` on every heartbeat, so a heartbeat without one did not come from a cycle that verified it.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import watchdog                                        # noqa: E402

NOW = 1765728000.0          # any fixed instant; the verdict does not depend on it


def _home(tmp_path, heartbeat=None, files=None):
    home = str(tmp_path)
    hb = {"at": "2026-12-14 15:52:10 ET", "at_epoch": NOW - 8, "minute": "15:52", "pid": 4242,
          "feed": "sip", "market": "CLOSING", "chain_ok": True, "chain_head": "abc123",
          "records": 900, "chain_verified": "full"}
    hb.update(heartbeat or {})
    for k, v in list(hb.items()):
        if v is _DROP:
            del hb[k]
    with open(os.path.join(home, "heartbeat.json"), "w") as f:
        json.dump(hb, f)
    for name, doc in (files or {}).items():
        with open(os.path.join(home, name), "w") as f:
            json.dump(doc, f)
    return home


_DROP = object()


def _systemctl(monkeypatch, out="active", raises=None):
    class R:
        stdout = out
        stderr = ""
        returncode = 0

    def run(argv, **kw):
        if raises is not None:
            raise raises
        return R()
    # state() imports subprocess locally, so the patch goes on the module itself
    monkeypatch.setattr(subprocess, "run", run)


def _clean(monkeypatch):
    _systemctl(monkeypatch)


def test_ok_while_the_close_failed(tmp_path, monkeypatch):
    """The Monday-night sequence: flatten fails, backstop alert 15:51, confirmation alert 15:52."""
    _clean(monkeypatch)
    home = _home(tmp_path, files={
        "alert_1552.json": {"kind": "close_confirmation_failed", "at": "2026-12-14 15:52:01 ET",
                            "problems": [{"account": "A", "positions": ["AAA"]}],
                            "positions": {"A": 1, "B": 0}, "pending": {"A": 0, "B": 0}},
        "alert_backstop.json": {"alerts": [{"kind": "flat_missing", "at": "15:51:05",
                                            "obligation": "close_1550", "due_at": "15:50"}]}})
    doc = watchdog.state(home, now=NOW)
    assert doc["verdict"] != "ok", doc
    reasons = " ".join(doc.get("verdict_reasons") or [])
    assert "alert_1552.json" in reasons and "alert_backstop.json" in reasons, doc["verdict_reasons"]
    # the contents travel with the verdict, so the reason can be read without opening the files
    assert doc["alert_files"]["alert_1552.json"]["problems"][0]["positions"] == ["AAA"], doc["alert_files"]
    assert doc["alert_files"]["alert_backstop.json"]["alerts"][0]["kind"] == "flat_missing", doc["alert_files"]


def test_an_unanswered_systemctl_is_attention(tmp_path, monkeypatch):
    _systemctl(monkeypatch, out="")
    doc = watchdog.state(_home(tmp_path), now=NOW)
    assert doc["verdict"] != "ok", doc
    assert any(r.startswith("unit_state_unknown") for r in doc.get("verdict_reasons") or []), doc


def test_a_heartbeat_with_no_chain_verdict_is_attention(tmp_path, monkeypatch):
    _clean(monkeypatch)
    doc = watchdog.state(_home(tmp_path, heartbeat={"chain_ok": _DROP}), now=NOW)
    assert doc["verdict"] != "ok", doc
    assert any(r.startswith("chain_unverified") for r in doc.get("verdict_reasons") or []), doc


def test_a_clean_home_with_a_verified_chain_is_still_ok(tmp_path, monkeypatch):
    """The control: the fix must not turn every home into attention."""
    _clean(monkeypatch)
    doc = watchdog.state(_home(tmp_path), now=NOW)
    assert doc["verdict"] == "ok", doc
    assert doc.get("verdict_reasons") in (None, []), doc
    assert doc["alert_count"] == 0 and doc["alert_files"] == {}, doc
