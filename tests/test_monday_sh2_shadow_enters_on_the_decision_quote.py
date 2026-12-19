"""SH2: the shadow book's entry stands on the §4.4 decision quote, as the books' entries do.

SPEC v10 §3.4: "Its virtual entries use the decision quote of §4"; §4.4: that quote is the last one at
or before the candle's close plus the decision latency (2 s until measured), and the 5 s age guard of §5
applies to it; §8.5: the shadow book trades by the books' rules. The shadow book priced its entry from
`market.snapshot(sym)` at the cycle instant - the quote standing whenever the cycle reached it - so its
entry, stop and target were not the ones the decision quote gives, and a name whose decision quote was
missing, stale or under the opening range was entered on a later snapshot.
"""
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import marketdata, signals                             # noqa: E402
from monday import shadow as shadowbook                            # noqa: E402

EST = fakes.EST
CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "decision_latency_declared_sec": 2.0,
       "commission_per_share": 0.005, "slippage_pct": 0.02, "start_capital": 100000.0}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def sig(orh=99.0):
    # the 10:00 candle closed at 10:01:00; the decision moment is 10:01:02
    return {"symbol": "BBB", "ready": True, "cond": {"c%d" % i: True for i in range(1, 8)},
            "orh": orh, "bar_t": "10:00", "bar_ts": at("10:00").isoformat(), "bar_o": 99.5,
            "bar_c": 100.0, "bar_v": 3000, "vwap": 99.0, "ema9": 99.2, "stock_gain": 2.0,
            "qqq_gain": 0.2, "spread_pct": 0.02, "ask": 100.5, "bid": 100.49, "rel_strength": 2.0}


def market(quotes):
    m = marketdata.ReplayMarket(["BBB"])
    for sec, ask in quotes:
        m.on_quote("BBB", round(ask - 0.01, 2), ask, at("10:01", sec))
    m.last_trade["BBB"] = (100.45, at("10:01"))
    return m


def book(m):
    rows = []
    b = shadowbook.ShadowBook({"BBB": 120}, CFG, lambda n, r: rows.append(r), signals.quote_prices,
                              stamp)
    b.equity = 100000.0
    b.quote_at = m.quote_at
    b.quote_path = m.quote_path      # SH3: the entry rests against the recorded ask path
    b.latency_s = 2.0
    return b, rows


def cycle(b, m, now, sigs):
    st = b.__dict__.setdefault("_st", {"shadow_book": [], "shadow_book_closed": [], "blocked": {},
                                       "stopped": []})
    b.cycle(now, st, sigs, {"BBB": m.snapshot("BBB")}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    return st


RUN = [(0.5, 100.00), (1.9, 100.50), (4.0, 101.00)]     # 100.50 stands at 10:01:02; 101.00 at the cycle


def test_the_entry_is_the_decision_ask_not_the_cycles_snapshot():
    m = market(RUN)
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 5.0), {"BBB": sig()})
    st = cycle(b, m, at("10:02", 1.0), {})            # SH3: the window is read, the fill booked
    assert st["shadow_book"], rows
    t = st["shadow_book"][0]
    assert t["entry"] == pytest.approx(100.50), (
        "the shadow entered at the cycle's snapshot ask %s, not the §4.4 decision quote 100.50"
        % t["entry"])
    assert t["stop"] == signals.round_half_up(100.50 * (1 - 0.0065))


def test_a_decision_ask_under_the_opening_range_opens_nothing():
    m = market(RUN)
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 5.0), {"BBB": sig(orh=100.60)})
    assert not st["shadow_book"], "the decision ask 100.50 is under the opening range 100.60"
    refused = [r for r in rows if r.get("kind") == "shadow_entry_refused"]
    assert refused and refused[-1]["reason"] == "decision_ask_below_opening_range"


def test_no_quote_at_the_decision_moment_is_the_no_ask_refusal():
    m = market([(4.0, 101.00)])                          # nothing at or before 10:01:02
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 5.0), {"BBB": sig()})
    assert not st["shadow_book"], "the shadow entered on a quote that came after the decision"
    refused = [r for r in rows if r.get("kind") == "shadow_entry_refused"]
    assert refused and refused[-1]["reason"] == "no_ask"
    assert "bid" in refused[-1] and "last" in refused[-1] and "quote_ts" in refused[-1]


def test_a_stale_decision_quote_opens_nothing():
    m = market([(-12.0, 100.00), (4.0, 101.00)])
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 5.0), {"BBB": sig()})
    assert not st["shadow_book"], "a 14 s old decision quote passed the 5 s guard"
    refused = [r for r in rows if r.get("kind") == "shadow_entry_refused"]
    assert refused and refused[-1]["reason"] == "quote_stale"


def test_a_cycle_before_the_decision_moment_is_settled_on_the_decision_quote():
    m = market([(0.5, 100.00)])
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 1.0), {"BBB": sig()})
    # SH3: the order is sent on the newest quote then, and rests until its window is read
    assert st["shadow_pending"] and st["shadow_pending"][0]["ask"] == pytest.approx(100.00)
    m.on_quote("BBB", 100.39, 100.40, at("10:01", 1.8))   # after that cycle, before 10:01:02
    m.last_trade["BBB"] = (100.40, at("10:01", 30))
    st = cycle(b, m, at("10:02", 1.0), {})
    t = st["shadow_book"][0]
    assert t["entry"] == pytest.approx(100.40), "the entry kept the quote known before the decision"
    assert t["stop"] == signals.round_half_up(100.40 * (1 - 0.0065))
    assert t["leg_a"]["stop"] == t["stop"] and t["leg_b"]["stop"] == t["stop"]
    assert [r for r in rows if r.get("kind") == "shadow_entry_revised"]


def test_a_trade_whose_decision_quote_fails_is_withdrawn_and_not_counted():
    m = market([(0.5, 100.30)])                         # above the range when the cycle runs
    b, rows = book(m)
    st = cycle(b, m, at("10:01", 1.0), {"BBB": sig(orh=100.20)})
    assert st["shadow_pending"]                           # SH3: a working order, not yet a trade
    m.on_quote("BBB", 100.14, 100.15, at("10:01", 1.8))   # the decision ask is under the range
    st = cycle(b, m, at("10:02", 1.0), {})
    assert not st["shadow_book"] and not st["shadow_book_closed"] and not st["shadow_pending"]
    s = shadowbook.summary(rows)
    assert s["trades_opened"] == 0 and s["still_open"] == 0


def test_the_engine_hands_the_shadow_the_series_and_the_latency(tmp_path):
    import test_monday_engine as base
    eng, _cfg, _symbols = base.build(tmp_path)
    eng.state["decision_latency"] = {"median": 3.5, "n": 40}
    eng._signals = lambda now, symbols=None: {}
    eng._ensure_quotes = lambda now, sigs: sigs
    eng.on_minute(base.at("10:00"))
    assert eng.shadow is not None
    assert getattr(eng.shadow, "latency_s", None) == pytest.approx(3.5)
    assert getattr(eng.shadow, "quote_at", None) == eng.market.quote_at
    assert getattr(eng.shadow, "quote_path", None) == eng.market.quote_path
