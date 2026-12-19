"""GR-20: the page payload reuses the cycle's own report; it never verifies the day again.

`build_payload` built a new Chain and called `report()` with the default `tail=False`, which is a full
verification of the whole day - called from `_mark_and_publish`, in every cycle. L28 measured that
pass at about 30 s over 74,700 records and moved the cycle to `report(tail=True)` for exactly that
reason; this line put the full pass back inside the trading loop, through the page.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import portal                                        # noqa: E402
from test_monday_engine import build, at                        # noqa: E402


def test_the_cycle_payload_does_not_build_a_second_chain(tmp_path, monkeypatch):
    eng, cfg, symbols = build(tmp_path)

    def boom(*a, **k):
        raise AssertionError("the page payload built its own Chain and verified the day again")

    monkeypatch.setattr(portal.chainmod, "Chain", boom)
    eng.on_minute(at("10:00"))
    payload = json.load(open(os.path.join(str(tmp_path), "portal_live.json")))
    assert payload["system"]["chain"]["ok"] is True
    assert payload["minute"] == "10:00"


def test_the_cycle_verifies_once_and_only_its_own_tail(tmp_path, monkeypatch):
    from monday import chain as chainmod

    eng, cfg, symbols = build(tmp_path)
    calls = []
    real = chainmod.Chain.report

    def counted(self, *a, **k):
        calls.append(k)
        return real(self, *a, **k)

    monkeypatch.setattr(chainmod.Chain, "report", counted)
    eng.on_minute(at("10:00"))
    assert len(calls) == 1, "the cycle verified the chain %d times" % len(calls)
    assert calls[0].get("tail") is True, "a full verification ran inside the trading loop"


def test_a_standalone_payload_verifies_only_its_own_tail(tmp_path, monkeypatch):
    """serve.py calls build_payload with no report: it must still verify cheaply, not the whole day."""
    from monday import chain as chainmod

    eng, cfg, symbols = build(tmp_path)
    eng.on_minute(at("10:00"))
    calls = []
    real = chainmod.Chain.report

    def counted(self, *a, **k):
        calls.append(k)
        return real(self, *a, **k)

    monkeypatch.setattr(chainmod.Chain, "report", counted)
    payload = portal.build_payload(str(tmp_path), files=cfg["log_files"])
    assert payload["system"]["chain"]["ok"] is True
    assert calls and calls[0].get("tail") is True
