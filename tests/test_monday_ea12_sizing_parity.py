"""EA-12: the live account and the replay book size an entry with one rule.

`accounts.size_for` took the minimum of the position, the 40% deployment headroom and the cash guard;
`books.can_enter` refused the entry once the projection passed 40%. Same spec sentence, two answers, so
the replay lost trades the live engine took and every comparison carried the difference. The test is the
agreement, not a written-down number: the same inputs must give the same quantity or the same refusal.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import monday_fakes as fakes                     # noqa: E402
from monday.accounts import Account, limit_quote  # noqa: E402
from monday.replay import books as B             # noqa: E402
from monday import sizing                        # noqa: E402

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}

# equity, already deployed, cash, price - including the boundary where the old readings split
GRID = [(100000.0, 0.0, 100000.0, 50.0),
        (100000.0, 39000.0, 61000.0, 50.0),      # 1% of headroom left: shrink, do not refuse
        (100000.0, 39500.0, 60500.0, 50.0),
        (100000.0, 40000.0, 60000.0, 50.0),      # no headroom: refuse
        (100000.0, 0.0, 5000.0, 50.0),           # the cash guard decides
        (100000.0, 0.0, 100000.0, 0.0)]          # no price: refuse


def _live(equity, deployed, cash, price):
    client = fakes.FakeAccountClient("A", prices={"AAA": (price, price)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: None)
    a.equity, a.cash = equity, cash
    a.deployed = lambda: deployed
    return a.size_for(price)


def _replay(equity, deployed, cash, price, valuation_price=None):
    spec = B.BookSpec("V0", size_pct=20.0)
    book = B.BookAccount(spec, start=equity, max_positions=2, deployment_pct=40.0)
    # the book's own equity accounting is not what is under test: it must see the same equity, cash and
    # deployed value the account sees, or the comparison measures two different accounts
    book.cash = cash
    book.equity = lambda marks: equity
    book.positions = {"XXX": {"shares": deployed / price, "entry": price}} if deployed else {}
    marks = {"AAA": price, "XXX": price}
    ok, why = book.can_enter("AAA", 10, marks)
    if not ok:
        return 0, 0.0
    return book.size(valuation_price if valuation_price is not None else price, marks), None


def test_the_live_account_and_the_replay_book_give_the_same_answer():
    """A2B-21: the comparison is of the RULE, so both sides must be given the price they value at.

    The live account now sizes at the order's limit price, because `deployed()` values a working buy at
    its limit (A2B-21); the replay book sizes at the price it pays, which is that same limit. Handing
    the replay the ask while the live side values at the limit would measure the entry offset, not the
    sizing rule, so the replay gets the limit the live side computes.
    """
    for equity, deployed, cash, price in GRID:
        limit = float(limit_quote(price, CFG)["price"]) if price else price
        live_qty, live_notional = _live(equity, deployed, cash, price)
        replay = _replay(equity, deployed, cash, price, valuation_price=limit)
        replay_qty = replay[0]
        assert live_qty == replay_qty, \
            "live %r vs replay %r for equity=%s deployed=%s cash=%s price=%s" % (
                live_qty, replay_qty, equity, deployed, cash, price)


def test_the_boundary_is_a_headroom_and_not_a_wall():
    # 1% of headroom left is a smaller trade, not a refused one: the old replay answer was "deployment"
    qty, notional, why = sizing.size(100000.0, 39000.0, 61000.0, 50.0)
    assert why is None and qty > 0, (qty, notional, why)
    assert notional == 1000.0, notional
    # and with no headroom at all the answer is the refusal, in both trees
    assert sizing.size(100000.0, 40000.0, 60000.0, 50.0)[2] == "deployment"
    assert _replay(100000.0, 40000.0, 60000.0, 50.0)[0] == 0
    assert _live(100000.0, 40000.0, 60000.0, 50.0)[0] == 0
