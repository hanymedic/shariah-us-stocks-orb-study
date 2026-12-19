"""A2B-43: recorded account divergences reach the state file the report and the portal read.

`_entries` appends a divergence to the account in memory when A takes an entry B could not - B's runner
holding a slot, or a halt. `save_state` writes its own projection of each account and that projection had
no `divergences` key, while report.build counts `state["accounts"][name]["divergences"]` and the portal
projects the same field. Both therefore published zero on every day, including the days the comparison
exists to show: the days the two accounts took different entries.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)

from monday import report                                           # noqa: E402


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def test_a_divergence_is_in_the_saved_state_and_the_report(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.accounts["A"].divergences.append(
        {"symbol": "S001", "t": "2026-12-14 10:05:02 ET", "account_with": "A",
         "account_without": "B", "reason": "B had no free slot (its second half holds one)"})
    engine.save_state(now[0])
    saved = json.load(open(os.path.join(home, "state.json")))
    assert saved["accounts"]["A"].get("divergences"), (
        "the divergence was dropped by save_state, so nothing downstream can count it")
    assert len(saved["accounts"]["A"]["divergences"]) == 1
    rep = report.build(home)
    assert rep["accounts"]["A"]["divergences"] == 1, (
        "the report says %r divergences on a day A recorded one"
        % (rep["accounts"]["A"]["divergences"],))


def test_no_divergence_still_reads_zero(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.save_state(now[0])
    assert report.build(home)["accounts"]["A"]["divergences"] == 0
