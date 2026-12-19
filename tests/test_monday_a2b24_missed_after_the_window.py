"""A2B-24: a cancellation noticed after the entry window still joins the missed-order book.

The drain of each account's cancelled-unfilled entries lived at the end of `_entries`, and that function
returns early when the entry window is closed (15:30 by default) or when the readiness gate refuses. So a
pending order that survived into the last minute and was cancelled at 15:31 stayed in the account's
`missed` list for the rest of the day: one account miss, no pending missed-book record, no §9 row, and the
comparison silently short by one trade. §9's comparison is a portfolio against a portfolio, so a missing
row is a biased denominator.

The drain now runs from the cycle, which knows nothing of the entry window.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)

EST = sd.EST if hasattr(sd, "EST") else None


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _miss(engine):
    """The account's own record of a cancelled-unfilled entry, as `Account.reconcile` writes it."""
    return {"symbol": "S001", "order_id": "ord-missed-1", "limit_price": 100.0,
            "decision_ask": 100.01, "stop": 99.35, "target": None, "qty": 5,
            "t": "2026-12-14 15:31:02 ET", "cycle": "15:31",
            "reason": "entry_window"}


def _at(engine, now, hhmm):
    base = engine.state["session_date"]
    return datetime.fromisoformat("%sT%s:02" % (base, hhmm)).replace(tzinfo=now[0].tzinfo)


def test_a_cancellation_after_the_last_entry_cycle_is_registered(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.accounts["A"].missed = [_miss(engine)]
    now[0] = _at(engine, now, "15:31")
    engine.on_minute()
    assert engine.missed.pending or engine.missed.positions or engine.missed.dropped, (
        "the missed entry never reached the missed-order book: it is still sitting in the account's "
        "list (%r) where nothing reads it again" % (engine.accounts["A"].missed,))
    assert not engine.accounts["A"].missed, "the account's list was not drained"
    assert not [d for d in engine.missed.dropped if d.get("symbol") == "S001"], engine.missed.dropped


def test_a_cancellation_inside_the_window_is_still_registered(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.accounts["A"].missed = [_miss(engine)]
    now[0] = _at(engine, now, "10:05")
    engine.on_minute()
    assert engine.missed.pending or engine.missed.positions or engine.missed.dropped, engine.missed.dropped
    assert not engine.accounts["A"].missed
