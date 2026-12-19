"""B7: the V6a/V6b floor is a price, rounded to the cent by the one shared half-up function, live and
replay alike (SPEC §6.4, §8.1 V6 rows, §8.2 "rounded by the shared half-up function").

entry 100, high-water 102.225: entry + 0.60 x (HWM - entry) = 101.335, which Python's round() writes
as 101.33 (the binary value sits under the half) and half-up writes as 101.34.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402
from monday.books import VirtualBook                             # noqa: E402
from monday.replay import books as RB                            # noqa: E402
from monday.signals import round_half_up                         # noqa: E402

EST = fakes.EST
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30,
       "books": {"V6a": {"stop": "pct", "target": False, "profit_floor_pct": 1.30, "giveback_pct": 40},
                 "V6b": {"stop": "pct", "target": False, "profit_floor_pct": 0.65, "giveback_pct": 40}}}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def market(prices, when="10:00"):
    m = marketdata.ReplayMarket(list(prices))
    m.load({}, {s: (bid, ask, at(when)) for s, (bid, ask) in prices.items()})
    for s, (bid, ask) in prices.items():
        m.last_trade[s] = (bid, at(when))
    return m


def test_the_shared_function_disagrees_with_round_here():
    x = 100.0 + 0.60 * (102.225 - 100.0)
    assert round(x, 2) == 101.33 and round_half_up(x) == 101.34


@pytest.mark.parametrize("trail", ["V6a", "V6b"])
def test_the_replay_floor_is_a_half_up_cent(trail):
    pos = {"entry": 100.0, "trail": trail, "hwm": 100.0, "floor": None}
    RB.update_trail(pos, {"h": 102.225, "l": 101.9, "o": 102.0, "c": 102.1, "i": 20})
    assert pos["floor"] == 101.34, pos


def test_the_replay_first_floor_is_a_half_up_cent():
    # V6b's first floor is entry x 1.0065; on an entry of 33.37 that is 33.586905 -> 33.59
    pos = {"entry": 33.37, "trail": "V6b", "hwm": 33.37, "floor": None}
    RB.update_trail(pos, {"h": 33.59, "l": 33.5, "o": 33.5, "c": 33.55, "i": 20})
    assert pos["floor"] == round_half_up(33.37 * 1.0065) == 33.59, pos


def test_the_replay_half_up_is_the_shared_function():
    for x in (1.005, 101.335, 2.675, 100.645, 33.586905):
        assert RB.half_up_cent(x) == round_half_up(x)


def test_the_live_trail_level_is_a_half_up_cent_and_triggers_at_that_price():
    book = VirtualBook("V6a", dict(CFG["books"]["V6a"]), CFG, lambda *a: None)
    m = market({"AAA": (99.99, 100.0)})
    book.on_minute(at("10:00"), [{"symbol": "AAA", "ready": True, "rel_strength": 1.0, "rank": 1}], m)
    book.settle(at("10:01"), m)
    assert book.positions["AAA"]["entry"] == pytest.approx(100.0)
    m.load({}, {"AAA": (102.225, 102.24, at("11:00"))})
    m.last_trade["AAA"] = (102.225, at("11:00"))
    book.on_minute(at("11:00"), [], m)
    assert book.positions["AAA"]["trail_level"] == 101.34
    # a print at the half-up level is at the trail: the giveback exit fires
    m.load({}, {"AAA": (101.34, 101.36, at("11:30"))})
    m.last_trade["AAA"] = (101.34, at("11:30"))
    book.on_minute(at("11:30"), [], m)
    assert book.closed and book.closed[0]["rule"] == "trail_giveback", book.closed
