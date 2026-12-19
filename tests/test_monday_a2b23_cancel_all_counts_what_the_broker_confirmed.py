"""A2B-23: the cancel_all row reports the cancellations the broker confirmed.

The row derived `canceled` from the optional selection argument - `0 if only is None else len(only)` - so
cancelling every working order with no selection logged ZERO cancelled, and a selection logged the ids it
asked for whether or not the broker accepted the cancel. The row is the only record of the cycle boundary,
so the count that reads as "nothing was cancelled" was printed on the cycles that cancelled everything.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 60, "cooldown_minutes": 30, "time_in_force": "day"}


def at(hhmm="10:00"):
    from datetime import datetime
    return datetime.fromisoformat("2026-12-14T%s:00-05:00" % hhmm)


def _b(rows):
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    acc = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at)
    return acc, client


def _cancel_all_rows(rows):
    return [r for _n, r in rows if r.get("kind") == "cancel_all"]


def test_cancelling_everything_reports_the_cancellations():
    rows = []
    acc, client = _b(rows)
    acc.enter("AAA", 100.0, {}, qty=100)              # leaves working buys (B splits into halves)
    assert acc.pending, "the fixture left nothing pending to cancel"
    n = len(acc.pending)
    acc.cancel_all("the cycle boundary")
    row = _cancel_all_rows(rows)[-1]
    assert row["pending_before"] == n, row
    assert row["canceled"] == n, (
        "the row reports %r cancelled of %r working with no selection: it counted the selection, not the "
        "broker's answers" % (row["canceled"], n))
    assert row["still_pending"] == 0 and row["filled"] == 0, row


def test_a_selection_counts_only_the_confirmed_cancels():
    rows = []
    acc, client = _b(rows)
    acc.enter("AAA", 100.0, {}, qty=100)
    ids = [p["order_id"] for p in acc.pending]
    assert len(ids) >= 2, ids
    real_cancel = acc.cancel
    acc.cancel = lambda oid: None if oid == ids[1] else real_cancel(oid)   # the second cancel is refused
    acc.cancel_all("the cycle boundary", only=ids)
    row = _cancel_all_rows(rows)[-1]
    assert row["canceled"] == 1, (
        "a selection of %d ids reported %r cancelled; one of the two cancels was refused"
        % (len(ids), row["canceled"]))
    assert row["still_pending"] >= 1, row
