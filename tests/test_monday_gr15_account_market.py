"""GR-15: the accounts get the market object, so a refused exit can say what the quote was.

`attach_accounts()` runs before `LiveMarket` exists, so `Account.market` stayed None for the whole
session: `exit_position` never classified a quote defect, and `_unprotected` and `_replace_leg`
logged no bid, ask or last. The session then has no record of the prices a refused exit was judged
on, which is the evidence that path exists to produce.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_gr7_session_end as gr7                            # noqa: E402  the session harness

from monday import marketdata                                        # noqa: E402
from monday.engine import MondayEngine, run_session                   # noqa: E402


def test_the_accounts_get_the_market_object_the_session_runs_on(tmp_path):
    """The live shape: the engine is built without a market, and the session builds one after the
    accounts are attached. That order is the defect - with a market passed in at construction the
    accounts happen to get it, which is why the bug survived every test that did it that way."""
    home = str(tmp_path)
    cfg = gr7.home_config(tmp_path)
    clients = gr7.brokers()
    clock = gr7.Clock(gr7.at(gr7.DAY1, "09:29"))
    eng = MondayEngine(home, cfg=cfg, clients=clients, clock=clock, sleep=clock.sleep)
    assert eng.market is None
    res = run_session(home, stream=gr7.FakeStream(), engine=eng, stop_after="09:33")
    assert res.get("ok"), res
    assert eng.accounts, "no accounts were attached"
    assert eng.market is not None, "the session never built a market"
    assert all(a.market is eng.market for a in eng.accounts.values()), \
        {n: a.market for n, a in eng.accounts.items()}
