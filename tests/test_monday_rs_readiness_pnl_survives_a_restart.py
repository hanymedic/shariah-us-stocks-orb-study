"""RS: the readiness check's own P&L survives an engine restart.

The 09:30:30 paper-account check trade is kept out of the strategy's figures: `Account.state()`
subtracts `realized_readiness` from the running `realized`, and `save_state` writes the strategy-only
`realized_gross`. `save_state` wrote the raw `realized` (check trade included) but not the check's own
P&L, and `load_state` restored only `realized`, so after a restart `realized_readiness` was 0 and the
check trade was counted in the strategy's figures again. The symbols the check still holds are lost
the same way, so a check position that closes after the restart would be counted as the strategy's.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
from monday import engine as engine_mod                            # noqa: E402
from test_monday_engine import DAY, cfg_for                        # noqa: E402


def _engine(home, pool):
    cfg = cfg_for(home, pool)
    clients = {"data": fakes.FakeAccountClient("data"), "A": fakes.FakeAccountClient("A"),
               "B": fakes.FakeAccountClient("B")}
    eng = engine_mod.MondayEngine(str(home), cfg=cfg, clients=clients)
    eng.attach_accounts()
    return eng


@pytest.fixture
def restarted(tmp_path):
    pool = fakes.make_pool(tmp_path, n=190, tradeable=190)
    first = _engine(tmp_path, pool)
    first.state["session_date"] = DAY
    a = first.accounts["A"]
    a.realized = 40.0                  # strategy +50, readiness check -10
    a.realized_readiness = -10.0
    a.__dict__.setdefault("_readiness_symbols", set()).add("S002")   # the check still holds S002
    before = a.state()
    first.save_state()
    second = _engine(tmp_path, pool)
    assert second.load_state(DAY)
    return before, second.accounts["A"], json.load(open(os.path.join(str(tmp_path), "state.json")))


def test_the_strategy_figure_is_the_same_after_the_restart(restarted):
    before, a, _ = restarted
    assert before["realized"] == 50.0
    after = a.state()
    assert after["realized"] == 50.0, (
        "after the restart the strategy's realized is %r: the readiness check's -10 was counted in it"
        % after["realized"])
    assert after["realized_readiness_check"] == -10.0


def test_the_check_s_open_position_is_still_the_check_s(restarted):
    _, a, _ = restarted
    assert a._is_readiness("S002"), "a check position closing after the restart would count as strategy"


def test_the_state_file_carries_the_check_s_pnl(restarted):
    _, _, saved = restarted
    acc = saved["accounts"]["A"]
    assert acc["realized_readiness_check"] == -10.0
    assert acc["readiness_symbols"] == ["S002"]
