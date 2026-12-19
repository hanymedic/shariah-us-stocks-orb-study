"""A2B-20: `equity_ok` must mean "an equity was measured", not "the answer was a dict".

`refresh` set `self.equity_ok = bool(code == 200 and isinstance(acct, dict))`. An empty 200 body IS a
dict, so `equity_ok` went True while `acct.get("equity")` was None and `float(None or self.equity)` kept
whatever equity the object already had - on a fresh process, `start_capital`. The flag the pre-open
checks before it fixes the day's stop was satisfied by a read that measured nothing. A real zero had the
same problem from the other side: `acct.get("equity") or self.equity` treats 0.00 as "missing".
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday.accounts import Account                              # noqa: E402

CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day",
       "daily_stop_pct": 2.0, "start_capital": 100000.0}


class BodyClient(fakes.FakeAccountClient):
    """A broker whose /v2/account answer is chosen by the test, body and all."""

    def __init__(self, body, code=200, *a, **kw):
        super().__init__(*a, **kw)
        self.body = body
        self.code = code

    def get(self, path, params=None, data=False):
        if path == "/v2/account" and not data:
            return self.code, self.body
        return super().get(path, params, data=data)


def _account(body, code=200):
    client = BodyClient(body, code, name="A", equity=100000.0, cash=100000.0)
    return Account("A", client, dict(CFG), None, lambda n, r: None), client


def test_an_empty_200_is_not_a_measured_equity():
    a, _c = _account({})
    a.equity = 100000.0                     # what a fresh process holds
    a.refresh()
    assert a.equity_ok is False, "an empty 200 body was accepted as a measured equity"
    assert a.equity == 100000.0, a.equity


def test_a_zero_equity_is_a_measurement_and_is_kept():
    a, _c = _account({"equity": 0, "cash": 0})        # numeric zero, as a JSON body can carry it
    a.equity = 100000.0
    a.refresh()
    assert a.equity_ok is True, "a real 0.00 equity was rejected"
    assert a.equity == 0.0, a.equity


def test_a_real_equity_is_measured():
    a, _c = _account({"equity": "101234.56", "cash": "5000.00"})
    a.refresh()
    assert a.equity_ok is True
    assert a.equity == pytest.approx(101234.56)
    assert a.cash == pytest.approx(5000.00)


def test_a_failed_read_is_not_a_measurement():
    a, _c = _account({"equity": "101234.56"}, code=500)
    a.equity = 100000.0
    a.refresh()
    assert a.equity_ok is False
    assert a.equity == 100000.0
