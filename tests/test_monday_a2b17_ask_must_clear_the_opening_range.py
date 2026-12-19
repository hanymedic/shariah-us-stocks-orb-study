"""A2B-17: the ask that buys must clear the opening range, on the quote that buys.

Condition 1 has two halves: the completed candle closed above the opening-range high, and the ask is
above it too. `compute_signal` judges the second half on the LATEST snapshot quote, while the order is
priced from the decision quote - the last quote at or before the candle's close plus the decision
latency, which can be seconds earlier. When a later quote qualifies the name and the earlier one does
not, the order went out at a limit below the breakout the rule is about. SPEC v06 §4 puts both
execution conditions on the decision quote.

The auditor's reproduction: ORH 100.25, a later quote at 100.30 that made the signal ready, the
decision cutoff selecting 99.99, and both accounts submitted S001.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402
from monday.accounts import Account                              # noqa: E402
from monday.engine import MondayEngine                           # noqa: E402

EST = fakes.EST
ORH = 100.25


def _engine(tmp_path):
    import json
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    clients = {"A": fakes.FakeAccountClient("A", prices={"S001": (100.30, 100.31)}),
               "B": fakes.FakeAccountClient("B", prices={"S001": (100.30, 100.31)})}
    eng = MondayEngine(str(tmp_path), cfg=cfg, clients=clients,
                       clock=lambda: datetime(2026, 12, 14, 10, 5, 1, tzinfo=EST))
    eng.attach_accounts()
    eng.tradeable = ["S001"]
    eng.ranks = {"S001": 1}                     # a candidate is a name in the top hundred by rank
    eng.assets = {"S001": {"symbol": "S001", "tradable": True, "status": "active"}}
    # the readiness gate runs before any candidate: a session without today's pass refuses every entry
    eng.state["session_date"] = "2026-12-14"
    with open(os.path.join(str(tmp_path), "paper_check_2026-12-14.json"), "w") as f:
        json.dump({"date": "2026-12-14", "pass": True, "account_id": "PA-test"}, f)
    return eng


def test_the_decision_ask_below_the_opening_range_is_refused(tmp_path):
    eng = _engine(tmp_path)
    sig = {"symbol": "S001", "ready": True, "rank": 1, "cond": {k: True for k in
           ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
           "orh": ORH, "bar_ts": "2026-12-14T10:03:00-05:00", "ask": 100.31}
    # the decision quote: the last quote at or before the close plus the latency, and it is BELOW the
    # opening range, while the latest snapshot is above it
    # the quote timestamp is one second before the cycle's clock: the engine recomputes the age from
    # it, and a fixture a minute old is refused by the send-time staleness gate before the entry path
    # this test is about is ever reached
    dq = {"ask": 99.99, "bid": 99.98, "quote_ts": "2026-12-14T10:05:00-05:00", "age_sec": 1.0,
          "latency_sec": 0.0, "latency_source": "declared_2s", "refused": False}
    eng._decision_quote = lambda sym, s, now: dict(dq)
    eng._entries(eng.clock(), {"S001": sig})
    buys = [o for acc in eng.accounts.values() for o in acc.client.posted
            if o.get("side") == "buy" and o.get("symbol") == "S001"]
    assert not buys, (
        "an order was sent at a decision ask of %.2f while the opening range is %.2f: condition 1's "
        "execution half must hold on the quote that buys" % (dq["ask"], ORH))


def test_the_decision_ask_above_the_opening_range_still_trades(tmp_path):
    eng = _engine(tmp_path)
    sig = {"symbol": "S001", "ready": True, "rank": 1, "cond": {k: True for k in
           ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
           "orh": ORH, "bar_ts": "2026-12-14T10:03:00-05:00", "ask": 100.31}
    dq = {"ask": 100.31, "bid": 100.30, "quote_ts": "2026-12-14T10:05:00-05:00", "age_sec": 1.0,
          "latency_sec": 0.0, "latency_source": "declared_2s", "refused": False}
    eng._decision_quote = lambda sym, s, now: dict(dq)
    eng._entries(eng.clock(), {"S001": sig})
    buys = [o for acc in eng.accounts.values() for o in acc.client.posted
            if o.get("side") == "buy" and o.get("symbol") == "S001"]
    assert buys, "a qualifying entry was refused: the new check is too strict"
