"""B8: the cash guard keeps (100 - cash_guard_pct)% of the account's START capital unspent.

`monday/sizing.py` states the rule as "the account never spends below this share of its start
capital", and the replay book and the study method say the same; the code took 98% of the CURRENT
cash, so the reserve shrank as the cash did. SPEC §5 names no cash guard; this is the code's own stated
rule, now the rule the code runs, in the one function live and replay share.

start 100,000, cash 20,000, price 100: the reserve is 2% of 100,000 = 2,000, so 18,000 may be spent
(180 shares). 98% of the current cash would spend 19,600 (196 shares).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                     # noqa: E402
from monday import sizing                        # noqa: E402
from monday.accounts import Account              # noqa: E402
from monday.books import VirtualBook             # noqa: E402
from monday.replay import books as B             # noqa: E402

CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "max_positions": 2, "stop_loss_pct": 0.65, "take_profit_pct": 1.30,
       "max_spread_pct": 0.30, "max_quote_age_sec": 5, "cooldown_minutes": 30,
       "time_in_force": "day", "flat_by": "15:50"}


def test_the_shared_rule_reserves_a_share_of_the_start():
    qty, notional, why = sizing.size(100000.0, 0.0, 20000.0, 100.0, start_capital=100000.0)
    assert (qty, notional, why) == (180, 18000.0, None)


def test_no_cash_above_the_reserve_is_no_size():
    assert sizing.size(100000.0, 0.0, 2000.0, 10.0, start_capital=100000.0)[0] == 0


def test_the_replay_book_reserves_a_share_of_its_start():
    book = B.BookAccount(B.BookSpec("V0", size_pct=20.0), start=100000.0)
    book.cash = 20000.0
    book.equity = lambda marks: 100000.0
    assert book.size(100.0, {}) == 180


def test_the_live_account_reserves_a_share_of_its_start():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.0)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: None)
    a.equity, a.cash = 100000.0, 20000.0
    a.deployed = lambda: 0.0
    # sized at the order's limit, 100.03 at a 100.00 ask: floor(18,000 / 100.03) = 179
    assert a.size_for(100.0)[0] == 179


def test_the_live_book_reserves_a_share_of_its_start():
    book = VirtualBook("V0", {"stop": "pct", "target": True}, CFG, lambda *a: None)
    book.cash = 20000.0
    assert book.size_for(100.0) == 180
