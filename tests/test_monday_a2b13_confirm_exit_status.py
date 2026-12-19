"""A2B-13: the confirmation's verdict has to reach the process exit status.

`confirm` labels its record `close_confirmation_failed` and writes alert_1552.json when positions or
orders cannot be read - the checker is right. The command line then printed the record and returned 0,
and the session loop recorded `confirmed: True` and ended the same way, so anything watching the exit
status (a timer unit, a deploy gate, an operator's `echo $?`) could not tell a flat account from a
verification that never happened. The zeros in the printed payload are the engine's last-known counts,
not the broker's answer.

Exit statuses now: 0 the day verified; 2 the session was refused; 3 the session ran and the
confirmation failed.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import engine as engine_mod                            # noqa: E402
from monday.engine import MondayEngine, main                        # noqa: E402

import pytest                                                       # noqa: E402

import monday_fakes as fakes                                        # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_broker(monkeypatch):
    """NET: `main` builds its own engine; its broker clients are fakes, never the real paper API."""
    fakes.no_real_broker(monkeypatch)

FAILED = {"kind": "close_confirmation_failed", "problems": [
    {"account": "A", "error": "orders_unreadable", "detail": "503"},
    {"account": "A", "error": "positions_unreadable", "detail": "503"}],
    "positions": {"A": 0}, "pending": {"A": 0}}
CLEAN = {"kind": "close_confirmed", "problems": [], "positions": {"A": 0}, "pending": {"A": 0}}


def _patch_confirm(monkeypatch, rec):
    monkeypatch.setattr(MondayEngine, "confirm", lambda self, now=None: dict(rec))


def test_the_confirm_command_exits_nonzero_when_the_confirmation_failed(tmp_path, monkeypatch):
    _patch_confirm(monkeypatch, FAILED)
    assert main(["confirm", "--home", str(tmp_path)]) == 3, (
        "the confirm command exited 0 over a confirmation that could not read either account")


def test_the_confirm_command_exits_zero_when_the_account_is_flat(tmp_path, monkeypatch):
    _patch_confirm(monkeypatch, CLEAN)
    assert main(["confirm", "--home", str(tmp_path)]) == 0


def test_a_session_whose_confirmation_failed_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "run_session",
                        lambda home: {"ok": True, "closed": True, "confirmed": False,
                                      "exit": "confirmed"})
    assert main(["--home", str(tmp_path)]) == 3, (
        "the session ended exit 0 with confirmed False: the day did not verify")


def test_a_refused_session_still_exits_two(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_mod, "run_session",
                        lambda home: {"ok": False, "refused": "FeedRefused: sip", "closed": False,
                                      "confirmed": False})
    assert main(["--home", str(tmp_path)]) == 2
