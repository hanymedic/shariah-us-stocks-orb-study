"""A2B-40: the published page describes the cycle that published it.

`_mark_and_publish` built the portal payload from `state.json` on disk and saved this cycle's state one line
later, so `portal_live.json` always described the PREVIOUS cycle. A current heartbeat and a current-looking
page could disagree about whether an account had halted, and every account figure on the page was a minute
stale. The auditor's reproduction: set A halted and published once - the heartbeat said True, portal_live
said False, and the state flag said True.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def test_the_page_and_the_heartbeat_agree_on_a_halt_in_the_same_cycle(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.accounts["A"].halted = True
    engine._mark_and_publish(now[0], {}, False)
    page = json.load(open(os.path.join(home, "portal_live.json")))
    saved = json.load(open(os.path.join(home, "state.json")))
    assert saved["accounts"]["A"]["halted"] is True
    assert page["accounts"]["A"]["halted"] is True, (
        "the page published in the cycle that halted A says halted=%r while the state file says %r: the "
        "payload is built from the previous cycle's state"
        % (page["accounts"]["A"]["halted"], saved["accounts"]["A"]["halted"]))


def test_a_divergence_recorded_this_cycle_is_on_this_cycle_s_page(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    engine.accounts["A"].divergences.append({"symbol": "S001", "t": "2026-12-14 10:05:02 ET",
                                             "account_with": "A", "account_without": "B",
                                             "reason": "B had no free slot"})
    engine._mark_and_publish(now[0], {}, False)
    page = json.load(open(os.path.join(home, "portal_live.json")))
    assert len(page["divergences"]) == 1, page["divergences"]
