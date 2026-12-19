"""A2B-30: a virtual book's open position keeps its quote subscription.

`_ensure_quotes` built its interest set from the names whose conditions 1-6 hold and from the paper
accounts' open symbols and pending orders. A book's position is a position - it exits on the same quotes -
but it lives in `books.books[name].positions`, not in an account, so a name that stopped qualifying and
was held only by a book was unsubscribed in the same call that should have kept it: the book lost fresh
marks while it still held the shares, and `want_quotes` drops the cached quote with the subscription.

The auditor's reproduction: open V0 on LiveMarket, clear the cached quote, supply a non-qualifying next
minute - the position existed and quote_interest was empty.
"""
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


def test_a_book_position_keeps_its_subscription_when_the_name_stops_qualifying(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.books.books["V0"].positions["S001"] = {"entry": 100.0, "qty": 10, "stop": 99.0,
                                                  "target": 101.0, "ask": 100.01}
    engine._ensure_quotes(now[0], {})            # no ready signal: the only interest is the position
    assert "S001" in engine.market.quote_interest, (
        "a book holds S001 and the engine asked for no quote for it: the position cannot be marked or "
        "exited on a price it is no longer subscribed to (interest was %r)"
        % (sorted(engine.market.quote_interest),))


def test_a_shadow_position_keeps_its_subscription_too(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine.state["shadow_book"] = [{"symbol": "S001", "entry": 100.0, "qty": 10}]
    engine._ensure_quotes(now[0], {})
    assert "S001" in engine.market.quote_interest, sorted(engine.market.quote_interest)


def test_the_pool_is_subscribed_and_nothing_outside_it_is_without_a_position(tmp_path):
    """The control, restated on 2026-12-14 when the owner authorised a mid-session fix.

    The old control asserted that no name was subscribed without a position or a signal. That rule is
    unsatisfiable with the conditions as written: c1 needs the ask (signals.py:235) and c7 the spread,
    so a name with no quote fails both, is gated `no_quote`, and the on-demand rule - which only added
    names whose failures were already quote-only - could never ask for the quote that would let it
    qualify. The engine held 116 of 120 names in `no_quote` and could not enter a trade.

    The contract now: every name in the tradable pool is subscribed, because that is the pool the
    session trades; a name outside the pool is subscribed only while it is ready, held, or working an
    order. The control therefore checks both halves - the pool name is in, the outsider is out - so
    the two tests above still prove that a position keeps a subscription.
    """
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    engine._ensure_quotes(now[0], {})
    pool = set(engine.tradeable or [])
    assert pool, "the fixture must lock a tradable pool or this control proves nothing"
    assert pool <= set(engine.market.quote_interest), (
        "the tradable pool is not subscribed for quotes (interest was %r, pool %r)"
        % (sorted(engine.market.quote_interest), sorted(pool)))
    outside = set(engine.market.quote_interest) - pool
    assert not outside, (
        "a name outside the pool was subscribed with no position, no signal and no order: %r"
        % sorted(outside))
