"""A2B-18: B's second half is a second submission, and the quote's age is tested once.

`enter` measures the decision quote's age before the FIRST post and refuses if it is over the limit.
Account B's split entry then posts the second half with no further test, so a first response that takes
longer than the remaining age puts the second submission past §5's five-second limit on a quote that is
no longer the price - and both halves become pending orders at a stale price. The limit is on each
submission.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}


def at(hhmm="10:00", sec=0):
    return datetime.fromisoformat("2026-12-14T%s:00-05:00" % hhmm) + timedelta(seconds=sec)


def _b(rows, clock, slow_first_post_by=None):
    client = fakes.FakeAccountClient("B", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    real_post = client.post
    calls = {"n": 0}

    def post(path, body):
        calls["n"] += 1
        if calls["n"] == 1 and slow_first_post_by:
            clock["now"] = clock["now"] + timedelta(seconds=slow_first_post_by)
        return real_post(path, body)
    client.post = post
    acc = Account("B", client, dict(CFG), None, lambda n, r: rows.append((n, r)),
                  clock=lambda: clock["now"])
    return acc, client, calls


def test_the_second_half_is_not_sent_on_a_quote_that_expired_during_the_first_post():
    rows = []
    clock = {"now": at()}
    acc, client, calls = _b(rows, clock, slow_first_post_by=6)
    sig = {"decision_quote": {"quote_ts": at().isoformat(), "age_sec": 0.0}}
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 1, (
        "the second half was posted on a quote %s s old against a 5 s limit: both halves went pending "
        "on a price that was no longer the price" % (6,))
    events = [r for n, r in rows if r.get("kind") == "second_half_refused_stale_at_send"]
    assert events, [r.get("kind") for n, r in rows]
    assert events[0]["age_at_send_sec"] == 6.0, events[0]
    assert events[0]["limit_sec"] == 5.0, events[0]
    # the first half is untouched: it was accepted on a quote that was fresh when it was sent
    assert [p.get("half") for p in acc.pending] == [1], [p.get("half") for p in acc.pending]


def test_the_second_half_still_goes_when_the_quote_is_fresh():
    rows = []
    clock = {"now": at()}
    acc, client, calls = _b(rows, clock, slow_first_post_by=1)
    sig = {"decision_quote": {"quote_ts": at().isoformat(), "age_sec": 0.0}}
    acc.enter("AAA", 100.0, sig, qty=100)
    assert calls["n"] == 2, "the second half was withheld on a quote that was inside the limit"
    assert sorted(p.get("half") for p in acc.pending) == [1, 2], [p.get("half") for p in acc.pending]
