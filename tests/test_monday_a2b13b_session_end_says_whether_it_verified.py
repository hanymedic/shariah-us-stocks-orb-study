"""A2B-13b: the session_end record says whether the confirmation passed, not that it ran.

`run_session` set `confirmed = True` after calling `confirm()` and wrote `"confirmed": True` into
session_end whatever the confirmation found. The confirmation's own record and alert_1552.json carried
the truth, but the day's end - the thing the next process and the outer reader look at - said verified.
This is the record half of A2B-13; the exit-status half is in tests/test_monday_a2b13_confirm_exit_status.py.

Both sessions here are driven end to end through `run_session`, so the record is the one the loop wrote,
not one a test built.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_gr7_session_end as gr7                            # noqa: E402

from monday.engine import MondayEngine                               # noqa: E402

DAY = gr7.DAY1


def _state(home):
    return json.load(open(os.path.join(home, "state.json")))


def test_a_clean_session_records_a_verified_end(tmp_path):
    home = str(tmp_path)
    cfg = gr7.home_config(tmp_path)
    res, eng, _clock = gr7.session(home, cfg, gr7.brokers(), DAY)
    end = _state(home)["session_end"]
    assert res["confirmed"] is True, res
    assert end["confirmed"] is True, end
    assert end["confirmation"] == "close_confirmed", end
    assert end["problems"] == [], end["problems"]


def test_a_session_whose_confirmation_failed_records_an_unverified_end(tmp_path, monkeypatch):
    home = str(tmp_path)
    cfg = gr7.home_config(tmp_path)
    real = MondayEngine.confirm

    def failing(self, now=None):
        # the real confirmation, run against accounts whose reads all fail: the failure comes from the
        # checker, not from a stub that pretends to be it
        for acc in self.accounts.values():
            acc.client.get = lambda path, params=None, data=False: (503, {"error": "boom"})
        return real(self, now)

    monkeypatch.setattr(MondayEngine, "confirm", failing)
    res, eng, _clock = gr7.session(home, cfg, gr7.brokers(), DAY)
    end = _state(home)["session_end"]
    assert res["confirmed"] is False, res
    assert end["confirmed"] is False, (
        "the day ended recorded as verified after a confirmation that could read nothing: %r" % (end,))
    assert end["confirmation"] == "close_confirmation_failed", end
    assert end["problems"], end
    assert os.path.exists(os.path.join(home, "alert_1552.json"))
