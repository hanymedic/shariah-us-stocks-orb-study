"""EA-7: the close and confirm timers ran on an empty state and overwrote the day's.

`main` builds `MondayEngine(home)` and calls `eng.close()`/`eng.confirm()` without `load_state`,
which only `preopen` calls. `close()` ends in `save_state`, so the timer's process wrote
`session_date: null` over the session's state - and `backstop.session_had` then reported that no
pre-open had happened and nothing was owed, turning a failed flatten into a silent one.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import engine as engine_mod                          # noqa: E402
from test_monday_engine import DAY, cfg_for                      # noqa: E402


def _home(tmp_path):
    pool = fakes.make_pool(tmp_path, n=190, tradeable=190)
    cfg = cfg_for(tmp_path, pool)
    symbols = ["S%03d" % i for i in range(1, 191)] + ["QQQ"]
    clients = {"data": fakes.FakeAccountClient("data", daily_bars={}),
               "A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")}
    eng = engine_mod.MondayEngine(str(tmp_path), cfg=cfg, clients=clients)
    eng.attach_accounts()
    fakes.clear_day(str(tmp_path), DAY)
    state = {"session_date": DAY, "preopen_done": True, "flat_by": "15:50", "confirm_by": "15:52",
             "accounts": {}}
    with open(os.path.join(str(tmp_path), "state.json"), "w") as f:
        json.dump(state, f)
    return str(tmp_path)


def test_a_close_process_that_cannot_load_the_state_does_not_overwrite_it(tmp_path, monkeypatch):
    fakes.no_real_broker(monkeypatch)     # NET: `main` builds its own engine
    home = _home(tmp_path)
    before = json.load(open(os.path.join(home, "state.json")))
    # `close` is the one that saves state at the end, so it is the one that overwrote the day
    engine_mod.main(["close", "--home", home])
    after = json.load(open(os.path.join(home, "state.json")))
    assert after.get("session_date") == before["session_date"], \
        "the timer's process wrote its own empty state over the session's"
    assert after.get("preopen_done") is True, after
