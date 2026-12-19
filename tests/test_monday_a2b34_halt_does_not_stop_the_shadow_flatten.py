"""A2B-34: a halted account stops new shadow trades, not the exits of the ones already open.

`ShadowBook.cycle` returned on `if halted: return []` BEFORE `self.track(...)`, so a halt on account A
also stopped the marking and the exits of shadow positions - the 15:50 flatten included. A restriction
on new trading therefore held an open shadow position past the close, which is the one thing the
flatten exists to prevent (SPEC v06 §3 and §7).
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import shadow as shadowbook                            # noqa: E402

EST = fakes.EST
CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30,
       "max_spread_pct": 0.30, "commission_per_share": 0.005, "slippage_pct": 0.02,
       "start_capital": 100000.0, "flat_by": "15:50"}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


class Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec


def sig(sym, rel=2.0):
    return {"symbol": sym, "ready": True, "cond": {"c1": True, "c2": True, "c3": True, "c4": True,
                                                   "c5": True, "c6": True, "c7": True},
            "orh": 100.2, "bar_t": "10:00", "bar_o": 100.3, "bar_c": 100.5, "bar_v": 3000,
            "vol_base": 1000.0, "vol_ratio": 3.0, "vwap": 100.1, "ema9": 100.2,
            "stock_gain": 2.0, "qqq_gain": 0.2, "spread_pct": 0.02, "ask": 100.5, "bid": 100.48,
            "rel_strength": rel}


def _opened():
    """One open shadow trade on BBB, opened the way the engine opens it."""
    log = Log()

    def snap(snapshot):
        return {"ask": 100.5, "bid": 100.48, "last": 100.49,
                "quote_ts": at("10:00").isoformat()}

    b = shadowbook.ShadowBook({"AAA": 1, "BBB": 120, "CCC": 150}, CFG, log, snap, stamp)
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}},
            real_candidates=[], taken=[], slots_free_before=2, force_flat=False)
    assert st["shadow_book"], "the fixture did not open the shadow trade this test is about"
    return b, log, st


def test_a_halted_account_still_flattens_its_open_shadow_position():
    b, log, st = _opened()
    open_before = len(st["shadow_book"])
    # 15:50, the flatten, with the account halted: no new trades, but the open one must close
    b.cycle(at("15:50"), st, {}, {}, real_candidates=[], taken=[], slots_free_before=2,
            force_flat=True, halted=True)
    assert not st["shadow_book"], (
        "%d shadow position(s) still open after the flatten because the account was halted" % open_before)
    assert st["shadow_book_closed"], "the flatten closed nothing: the record is not booked"
    exits = [r for _n, r in log.rows if r.get("kind") == "shadow_leg_exit"]
    assert exits, "no exit was logged for the flattened shadow trade"


def test_a_halted_account_takes_no_new_shadow_trades():
    log = Log()

    def snap(snapshot):
        return {"ask": 100.5, "bid": 100.48, "last": 100.49, "quote_ts": at("10:05").isoformat()}

    b = shadowbook.ShadowBook({"AAA": 1, "BBB": 120, "CCC": 150}, CFG, log, snap, stamp)
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:05"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}},
            real_candidates=[], taken=[], slots_free_before=2, force_flat=False, halted=True)
    assert not st["shadow_book"], "a halted account opened a new shadow trade"
