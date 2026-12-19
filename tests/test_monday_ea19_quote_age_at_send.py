"""EA-19: the quote's age is measured at the SEND, not at the cycle's start.

`_decision_quote` computed `age = now - ts` with `now` the cycle's start, and `accounts.enter` posted
the order later with no re-check: two reconciles, 190 signals, REST snapshots, A's orders and B's
runner exits each waiting up to 3 s happen in between. The record then wrote the cycle's age as if it
were the send's.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import monday_fakes as fakes                 # noqa: E402
from monday.accounts import Account          # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}
DAY = "2026-12-14"


ET = timezone(timedelta(hours=-5))          # the same offset the quote timestamps carry


def _at(hhmmss):
    return datetime.fromisoformat("%sT%s" % (DAY, hhmmss)).replace(tzinfo=ET)


def _account(rows, hhmmss):
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    return Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)),
                   clock=lambda: _at(hhmmss)), client


def _sig(quote_ts, decision_age):
    """The decision quote the engine hands to `enter`, with its own (cycle-start) age."""
    return {"symbol": "AAA", "rank": 1, "cond": {"c1": True}, "bar_ts": "%sT10:00:00-05:00" % DAY,
            "decision_quote": {"bid": 100.0, "ask": 100.02, "quote_ts": quote_ts,
                               "age_sec": decision_age, "refused": False}}


def test_a_quote_that_aged_past_the_limit_before_the_send_is_not_sent():
    # the cycle started at 10:00:00 with a one second old quote; the send happens at 10:00:59
    rows = []
    a, client = _account(rows, "10:00:59")
    out = a.enter("AAA", 100.02, _sig("%sT10:00:00-05:00" % DAY, 0.0), qty=10)
    assert out["ok"] is False and out["reason"] == "quote_stale_at_send", out
    assert out["age_at_send_sec"] > 5, out
    assert client.posted == [], "a stale quote was sent anyway: %r" % (client.posted,)
    kinds = [r.get("kind") for n, r in rows]
    assert "entry_refused_stale_at_send" in kinds, kinds
    refused = [r for n, r in rows if r.get("kind") == "entry_refused_stale_at_send"][0]
    assert refused["age_at_send_sec"] > refused["age_at_decision_sec"], refused


def test_a_quote_still_inside_the_limit_is_sent_and_the_record_carries_the_send_age():
    rows = []
    a, client = _account(rows, "10:00:04")
    out = a.enter("AAA", 100.02, _sig("%sT10:00:00-05:00" % DAY, 0.0), qty=10)
    assert out["ok"] is not False, out
    assert client.posted, "the entry was not sent"
    sent = [r for n, r in rows if r.get("kind") == "entry_sent"][0]
    assert 3.9 <= sent["quote_age_at_send_sec"] <= 4.1, sent["quote_age_at_send_sec"]
    assert sent["quote_age_at_decision_sec"] == 0.0, sent
