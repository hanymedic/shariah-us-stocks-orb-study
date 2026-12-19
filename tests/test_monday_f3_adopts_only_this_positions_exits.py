"""F3: only this position's own exits, from today's session, are adopted as trades.

The defect: `adopt_exit_legs` reads the broker's last 500 orders with no date and no tie to the
position. A filled sell from yesterday, or from an earlier round trip today, was adopted as the exit
of a later entry decision that never filled: a phantom trade in the book, and a phantom stop that
banned the name for the rest of the day.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_adopt_legs as t                               # noqa: E402


def _client():
    return t.FilledVisibleClient("A", prices={"AAA": (100.0, 100.02)})


def test_yesterdays_stop_is_not_adopted_on_a_fresh_day():
    a, c, _log = t.account(client=_client())
    r = a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.reconcile()
    c.fill_leg(r["order_id"], "stop", 99.35)
    a.refresh()
    a.reconcile()
    assert a.stopped == ["AAA"], "the fixture needs yesterday's stop"

    # a fresh process on the next day: same broker history, today's decision that has not filled
    b, _c, blog = t.account(client=c)
    b.entries["AAA"] = {"decision_ask": 101.0, "stop": 100.34, "target": 102.31, "qty": 10}
    b.refresh()
    b.reconcile()

    assert b.closed == [], "yesterday's stop was booked as today's trade"
    assert b.stopped == [] and b.blocked == {}, "a phantom stop banned the name"
    assert "exit_leg_filled" not in blog.kinds()


def test_an_earlier_exit_is_not_adopted_for_a_later_missed_entry():
    a, c, log = t.account(client=_client())
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.reconcile()
    a.exit_position("AAA", "test", "time", force=True)
    a.refresh()
    a.reconcile()
    assert [x["rule"] for x in a.closed] == ["time"]
    realized = a.realized

    a.entries["AAA"] = {"decision_ask": 100.5, "stop": 99.85, "target": 101.81, "qty": 10}
    a.refresh()
    a.reconcile()

    assert [x["rule"] for x in a.closed] == ["time"], "the first round trip's exit was booked twice"
    assert a.realized == pytest.approx(realized)
    assert "AAA" in a.entries, "the missed decision was closed by an exit it never had"


def test_an_exit_filled_before_this_entry_is_not_its_exit():
    a, c, log = t.account(client=_client())
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    a.entries["AAA"]["fills"][0]["t"] = "2026-12-14T15:00:05Z"          # 10:00:05 ET
    c.orders["old-1"] = {"id": "old-1", "symbol": "AAA", "side": "sell", "type": "stop",
                         "qty": "10", "filled_qty": "10", "filled_avg_price": "99.00",
                         "filled_at": "2026-12-14T14:45:00Z",          # 09:45 ET, before the entry
                         "status": "filled", "legs": []}
    c.orders["old-2"] = {"id": "old-2", "symbol": "AAA", "side": "sell", "type": "stop",
                         "qty": "10", "filled_qty": "10", "filled_avg_price": "99.00",
                         "filled_at": "2026-12-13T15:30:00Z",          # a later time, yesterday
                         "status": "filled", "legs": []}
    c.positions = []
    fresh, _c, flog = t.account(client=c)
    fresh.entries = {"AAA": dict(a.entries["AAA"])}
    fresh.refresh()
    fresh.adopt_exit_legs()
    assert fresh.closed == [] and fresh.stopped == []


def test_a_leg_of_this_entry_is_adopted_by_its_parent():
    a, c, log = t.account(client=_client())
    r = a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    c.orders["leg-x"] = {"id": "leg-x", "symbol": "AAA", "side": "sell", "type": "stop",
                         "qty": "10", "filled_qty": "10", "filled_avg_price": "99.35",
                         "parent_id": r["order_id"], "status": "filled", "legs": []}
    c.positions = []
    fresh, _c, flog = t.account(client=c)
    fresh.entries = {"AAA": dict(a.entries["AAA"])}
    fresh.refresh()
    fresh.adopt_exit_legs()
    assert [(x["rule"], x["exit"]) for x in fresh.closed] == [("stop", 99.35)]
    assert fresh.stopped == ["AAA"]
