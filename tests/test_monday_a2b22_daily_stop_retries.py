"""A2B-22: a daily stop whose liquidation fails must not leave the position open and the account shut.

`daily_stop` opened with `if self.halted or not self.daily_stop_hit(): return False` and then set
`self.halted = True` BEFORE it cancelled and liquidated. So the flag that blocks the retry was set
before the attempt that can fail: any liquidation that did not complete - a refused sell, an
unconfirmed leg, a failed read - left the account halted with the position still held, and every later
call returned on its first line. A position left open on the stop is the worst failure in the set.

The halt still happens first: no new entry may be taken while a liquidation is in flight. What changes
is that an unfinished liquidation stays pending and is retried, and the account is not "done" until
nothing is held.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day",
       "daily_stop_pct": 2.0}


def _account(rows):
    client = fakes.FakeAccountClient("A", equity=97000.0, cash=97000.0,
                                     prices={"AAA": (99.0, 99.02)}, fill_mode="immediate")
    client.positions = [{"symbol": "AAA", "qty": "10", "avg_entry_price": "100.0",
                         "market_value": "990.0"}]
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)))
    a.set_opening_equity(100000.0)          # the day's floor is 98,000; equity is 97,000
    a.refresh()
    a.equity = 97000.0
    assert a.daily_stop_hit(), "the fixture is not below the day's floor"
    return a, client


def test_a_failed_liquidation_is_retried_and_the_position_does_not_stay_open():
    rows = []
    a, client = _account(rows)
    real = a.exit_position
    attempts = []

    def refuses_once(sym, reason, rule, qty=None, force=False):
        attempts.append(sym)
        if len(attempts) == 1:
            return None                     # the sell was refused: nothing liquidated
        return real(sym, reason, rule, qty=qty, force=force)

    a.exit_position = refuses_once
    assert a.daily_stop() is True
    assert a.halted is True, "the account must stop taking entries immediately"
    assert a.held(), "the fixture did not leave the position held after the refused sell"

    # the next cycle: the stop must try again rather than return on its first line
    assert a.daily_stop() is True, "the retry was refused by the halt flag set before the liquidation"
    assert len(attempts) == 2, "the liquidation was not retried: %r" % (attempts,)
    assert not a.held(), "the position is still open after the retry: %r" % (a.held(),)


def test_the_halt_holds_entries_while_the_liquidation_is_pending():
    rows = []
    a, client = _account(rows)
    a.exit_position = lambda *args, **kw: None            # every sell refused
    assert a.daily_stop() is True
    assert a.halted is True
    st = a.state()
    assert st.get("stop_liquidation_pending") is True, st
    assert a.daily_stop() is True, "a pending liquidation must keep being attempted"
