"""SH3: the shadow book enters exactly like the virtual books (the owner's decision of 2026-12-15, option 2).

SPEC v10 §3.4 and §8.2: the shadow's entry is the §6 limit (ask plus min(max(1c, 2 bps), 3 bps), rounded up
to the cent) priced on the §4.4 decision quote, sent at the decision moment, arriving 500 ms later and
resting for `execution.entry_window_sec`. It fills at the ask standing on arrival when that is marketable,
else at the first ask at or under the limit inside the window, else it is cancelled and recorded as a
missed shadow trade (`shadow_entry_unfilled`), which the daily summary counts as not opened. A working
order holds its cash, and it survives a restart the way the books' `pending` does.

The shadow used to enter at the decision ask itself and always count as filled.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import books, marketdata, signals                      # noqa: E402
from monday import shadow as shadowbook                            # noqa: E402

EST = fakes.EST
CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "decision_latency_declared_sec": 2.0, "entry_window_sec": 10,
       "commission_per_share": 0.005, "slippage_pct": 0.02, "start_capital": 100000.0}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def sig():
    # the 10:00 candle closed at 10:01:00; the decision moment is 10:01:02, the arrival 10:01:02.5
    return {"symbol": "BBB", "ready": True, "cond": {"c%d" % i: True for i in range(1, 8)},
            "orh": 99.0, "bar_t": "10:00", "bar_ts": at("10:00").isoformat(), "bar_o": 99.5,
            "bar_c": 100.0, "bar_v": 3000, "vwap": 99.0, "ema9": 99.2, "stock_gain": 2.0,
            "qqq_gain": 0.2, "spread_pct": 0.02, "ask": 100.5, "bid": 100.49, "rel_strength": 2.0}


def market(quotes):
    m = marketdata.ReplayMarket(["BBB"])
    for sec, ask in quotes:
        m.on_quote("BBB", round(ask - 0.01, 2), ask, at("10:01", sec))
    m.last_trade["BBB"] = (100.45, at("10:01"))
    return m


def book(m, rows=None):
    rows = [] if rows is None else rows
    b = shadowbook.ShadowBook({"BBB": 120}, CFG, lambda n, r: rows.append(r), signals.quote_prices,
                              stamp)
    b.equity = 100000.0
    b.quote_at = m.quote_at
    b.quote_path = m.quote_path
    b.latency_s = 2.0
    return b, rows


def new_state():
    return {"shadow_book": [], "shadow_book_closed": [], "shadow_pending": [], "blocked": {},
            "stopped": []}


def cycle(b, m, now, sigs, st):
    b.cycle(now, st, sigs, {"BBB": m.snapshot("BBB")}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    return st


LIMIT = books.book_entry_limit(100.50, {}, CFG)[0]                 # 100.53


def test_the_order_rests_and_fills_at_the_first_ask_under_the_limit_in_the_window():
    # 100.50 is the decision ask; 100.80 stands on arrival (above the limit); 100.52 comes at 10:01:06
    m = market([(0.5, 100.00), (1.9, 100.50), (2.2, 100.80), (6.0, 100.52)])
    b, rows = book(m)
    st = new_state()
    cycle(b, m, at("10:01", 7.0), {"BBB": sig()}, st)
    assert not st["shadow_book"], "the shadow counted as filled while its order was still resting"
    assert len(st["shadow_pending"]) == 1
    o = st["shadow_pending"][0]
    assert o["limit"] == pytest.approx(LIMIT) and o["ask"] == pytest.approx(100.50)
    assert b.deployed(st) == pytest.approx(o["reserved"]), "a working order must hold its cash"
    cycle(b, m, at("10:02", 1.0), {}, st)
    assert not st["shadow_pending"]
    assert st["shadow_book"], rows
    t = st["shadow_book"][0]
    assert t["entry"] == pytest.approx(100.52), "filled at %s, not the first ask under the limit" % t["entry"]
    assert t["stop"] == signals.round_half_up(100.52 * (1 - 0.0065))
    assert [r for r in rows if r.get("kind") == "shadow_entry"]


def test_a_marketable_order_fills_at_the_ask_standing_on_arrival():
    m = market([(1.9, 100.50), (2.2, 100.45)])
    b, rows = book(m)
    st = new_state()
    cycle(b, m, at("10:01", 5.0), {"BBB": sig()}, st)
    cycle(b, m, at("10:02", 1.0), {}, st)
    assert st["shadow_book"]
    assert st["shadow_book"][0]["entry"] == pytest.approx(100.45), \
        "the shadow entered at the decision ask, not the ask its order met on arrival"


def test_an_order_the_ask_never_comes_back_to_is_a_missed_shadow_trade():
    m = market([(1.9, 100.50), (2.2, 100.80), (6.0, 100.90)])
    b, rows = book(m)
    st = new_state()
    cycle(b, m, at("10:01", 5.0), {"BBB": sig()}, st)
    cycle(b, m, at("10:02", 1.0), {}, st)
    assert not st["shadow_book"] and not st["shadow_pending"]
    assert b.deployed(st) == 0
    missed = [r for r in rows if r.get("kind") == "shadow_entry_unfilled"]
    assert missed and missed[-1]["symbol"] == "BBB" and missed[-1]["limit"] == pytest.approx(LIMIT)
    s = shadowbook.summary(rows)
    assert s["trades_opened"] == 0 and s["still_open"] == 0 and s["trades_unfilled"] == 1


def test_a_working_order_survives_a_restart():
    m = market([(1.9, 100.50), (2.2, 100.80), (6.0, 100.52)])
    rows = []
    b, _ = book(m, rows)
    st = new_state()
    cycle(b, m, at("10:01", 5.0), {"BBB": sig()}, st)
    assert st["shadow_pending"]
    b2, _ = book(m, rows)                    # a new book object over the same saved state
    cycle(b2, m, at("10:02", 1.0), {}, st)
    assert st["shadow_book"] and st["shadow_book"][0]["entry"] == pytest.approx(100.52)


def test_the_engine_keeps_the_working_orders_in_its_saved_state(tmp_path):
    import test_monday_engine as base
    eng, _cfg, _symbols = base.build(tmp_path)
    eng._signals = lambda now, symbols=None: {}
    eng._ensure_quotes = lambda now, sigs: sigs
    eng.on_minute(base.at("10:00"))
    view = eng._shadow_state(base.at("10:00"))
    assert view.get("shadow_pending") is eng.state.setdefault("shadow_pending", [])
    assert getattr(eng.shadow, "quote_path", None) == eng.market.quote_path
