"""A2B-14: a rerun that fails must not leave an earlier pass standing for the entry gate.

`run()` removed the day's marker "before anything else is attempted, so a run that fails must not
leave an earlier run's pass behind" - but it removed it AFTER `keys(args)`, and `keys` raises `NoKeys`
when it has no credentials. A rerun without keys therefore exited before the removal and left the
earlier pass exactly where the gate reads it, so the session opened on a check that did not run. The
comment says a missing key is not a verdict about the account, and that is right; but a check that did
not run must not leave a verdict behind.
"""
import json
import os
import sys
from argparse import Namespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import pytest                                                       # noqa: E402

import paper_account_check as pac                                   # noqa: E402


def _home_with_a_pass(tmp_path):
    day = pac.today_et()
    path = pac.marker_path(str(tmp_path), day)
    with open(path, "w") as f:
        json.dump({"date": day, "pass": True, "check": "entry-flatten", "account_id": "PA-test"}, f)
    return str(tmp_path), day, path


def _args(home):
    return Namespace(check="entry-flatten", home=home, creds=None, symbol="AAPL", qty=1, wait=90,
                     base=None)


def test_a_rerun_without_keys_does_not_leave_the_earlier_pass(tmp_path, monkeypatch):
    home, day, path = _home_with_a_pass(tmp_path)
    for k in ("ALPACA_KEY_ID", "ALPACA_SECRET_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert os.path.exists(path), "the fixture did not write the pass this test is about"

    with pytest.raises(pac.NoKeys):
        pac.run(_args(home))

    assert not os.path.exists(path), (
        "a rerun that never reached the broker left today's pass in place: the entry gate reads that "
        "file and the session opens on a check that did not run")
    ok, reason, _marker = __import__("monday.engine", fromlist=["x"]).read_readiness(home, day)
    assert ok is False and "missing" in reason, (ok, reason)


def test_a_run_that_raises_does_not_leave_the_earlier_pass(tmp_path, monkeypatch):
    """The same property on the other failure the run can hit: a broker read that does not answer."""
    home, day, path = _home_with_a_pass(tmp_path)
    monkeypatch.setenv("ALPACA_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")

    def boom(args):
        raise pac.ReadFailed("the broker did not answer /v2/positions")

    monkeypatch.setattr(pac, "check_entry_flatten", boom)
    out = pac.run(_args(home))
    assert out["pass"] is False
    assert not os.path.exists(path), "a failed rerun left today's pass in place"
