"""The shadow book as delivered, unchanged, driven through the engine's wiring.

shadow.py is the reference implementation from the agent that built it. These tests pin the five
things his definition requires: all seven conditions and their values, the slot test, both virtual
legs, the constraints, and that nothing is ever ordered for a shadow name.
"""
import json
import pytest
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import shadow as shadowbook                          # noqa: E402

EST = fakes.EST
CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30,
       "max_spread_pct": 0.30, "commission_per_share": 0.005, "slippage_pct": 0.02,
       "start_capital": 100000.0}


@pytest.fixture(autouse=True)
def _the_quotes_carry_a_timestamp(monkeypatch):
    """A live snapshot carries `quote_ts`, and these fixtures are about exits, not freshness.

    `signals.quote_check` now refuses a quote whose timestamp is missing or unreadable instead of
    reading it as live. The dicts below are hand-built and carried none, which was the same silence
    the gate used to accept; stamping them here keeps the freshness test honest everywhere else.
    """
    real = shadowbook._valid_mark

    def stamped(px, cfg, now=None):
        px = dict(px or {})
        if now is not None and not px.get("quote_ts"):
            px["quote_ts"] = now.isoformat()
        return real(px, cfg, now)
    monkeypatch.setattr(shadowbook, "_valid_mark", stamped)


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


def book(prices, ranks=None):
    log = Log()
    def snap(snapshot):
        sym = (snapshot or {}).get("symbol")
        return {"ask": prices[sym][1], "bid": prices[sym][0], "last": prices[sym][0], "quote_ts": ""}
    b = shadowbook.ShadowBook({"AAA": 1, "BBB": 120, "CCC": 150} if ranks is None else ranks, CFG, log, snap, stamp)
    b.equity = 100000.0
    return b, log


def sig(sym, rel=2.0):
    return {"symbol": sym, "ready": True, "cond": {"c1": True, "c2": True, "c3": True, "c4": True,
                                                   "c5": True, "c6": True, "c7": True},
            "orh": 100.2, "bar_t": "10:00", "bar_o": 100.3, "bar_c": 100.5, "bar_v": 3000,
            "vol_base": 1000.0, "vol_ratio": 3.0, "vwap": 100.1, "ema9": 100.2,
            "stock_gain": 2.0, "qqq_gain": 0.2, "spread_pct": 0.02, "ask": 100.5, "bid": 100.48,
            "rel_strength": rel}


def test_a_signal_that_wins_the_slot_is_recorded_with_all_seven_and_both_legs():
    b, log = book({"BBB": (100.48, 100.5)})
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    out = b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}}, real_candidates=[("AAA", 1.0)],
                  taken=[("AAA", 1.0)], slots_free_before=1, force_flat=False)
    rec = out[0]
    assert rec["rank"] == 120 and all(rec["conditions"].values())
    assert rec["would_win_slot"] is True and rec["slot_state"] == "free"
    assert rec["reconstructed"] is False
    entry = [r for n, r in log.rows if r.get("kind") == "shadow_entry"][0]
    assert entry["entry"] == 100.5 and entry["leg_b"]["qty_first"] == 99
    assert entry["leg_b"]["qty_second"] == 100


def test_a_stronger_real_signal_takes_the_slot_and_nothing_opens():
    b, log = book({"BBB": (100.48, 100.5)})
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    out = b.cycle(at("10:00"), st, {"BBB": sig("BBB", rel=1.0)}, {"BBB": {"symbol": "BBB"}}, real_candidates=[("AAA", 3.0)],
                  taken=[("AAA", 3.0)], slots_free_before=0, force_flat=False)
    assert out[0]["would_win_slot"] is False and out[0]["slot_state"] == "full"
    assert not [r for n, r in log.rows if r.get("kind") == "shadow_entry"]


def test_both_legs_close_under_a_and_b_rules():
    prices = {"BBB": (100.48, 100.5)}
    b, log = book(prices)
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    prices["BBB"] = (101.9, 101.95)                     # past the target: A out, B first half out
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}}, {"BBB": {"symbol": "BBB", "bid": 101.9, "ask": 101.95, "last": 101.9}}, False)
    trade = st["shadow_book"][0]
    assert trade["leg_b"]["at_target"] is True and trade["leg_b"]["second_stop"] == 100.5
    prices["BBB"] = (100.4, 100.45)                     # below the entry stop: the runner is out
    b.track(at("10:02"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}}, {"BBB": {"symbol": "BBB", "bid": 100.4, "ask": 100.45, "last": 100.4}}, False)
    closed = st["shadow_book_closed"][0]
    assert [x["rule"] for x in closed["a"]["exits"]] == ["target"]
    assert [x["rule"] for x in closed["b"]["exits"]] == ["target_first_half", "breakeven"]
    assert closed["a"]["pnl_before_costs"] > closed["b"]["pnl_before_costs"]


def test_the_real_books_constraints_block_a_shadow_entry():
    b, log = book({"CCC": (100.48, 100.5)})
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": ["CCC"]}
    out = b.cycle(at("10:00"), st, {"CCC": sig("CCC")}, {"CCC": {"symbol": "CCC"}}, real_candidates=[], taken=[],
                  slots_free_before=2, force_flat=False)
    assert out[0]["blocked"].startswith("no entry after a real stop")
    assert not [r for n, r in log.rows if r.get("kind") == "shadow_entry"]


def test_no_ranks_writes_one_inactive_event_and_records_nothing():
    b, log = book({"BBB": (100.48, 100.5)}, ranks={})
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    assert b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {}, [], [], 2, False) == []
    assert [r["event"] for n, r in log.rows] == ["shadow_book_inactive"]


def test_a_crossed_quote_is_refused_with_the_engines_own_reason():
    """bid above ask is not a negative spread: the shadow must not exit on it (the AVGO defect)."""
    prices = {"BBB": (100.48, 100.5)}
    b, log = book(prices)
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    assert st["shadow_book"], "the shadow position must be open first"
    # a crossed quote that would otherwise read as past the target
    prices["BBB"] = (101.95, 101.90)
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB", "bid": 101.95, "ask": 101.90, "last": 101.92}}, False)
    trade = st["shadow_book"][0]
    assert trade["leg_a"]["open"] is True and trade["leg_b"]["open"] is True, "no exit on a crossed quote"
    refused = [r for _n, r in log.rows if r.get("kind") == "shadow_leg_refused"]
    assert refused and refused[0]["reason"] == "crossed_quote"
    assert refused[0]["bid"] == 101.95 and refused[0]["ask"] == 101.90
    exits = [r for _n, r in log.rows if r.get("kind") == "shadow_leg_exit"]
    assert exits == [], "nothing was booked at a bid above the ask"


def book_with(q):
    """A shadow book whose snapshot carries bid, ask and last separately."""
    log = Log()

    def snap(snapshot):
        sym = (snapshot or {}).get("symbol")
        return {"ask": q[sym]["ask"], "bid": q[sym]["bid"], "last": q[sym]["last"], "quote_ts": ""}

    b = shadowbook.ShadowBook({"AAA": 1, "BBB": 120, "CCC": 150}, CFG, log, snap, stamp)
    b.equity = 100000.0
    return b, log


def shadow_entered(q):
    b, log = book_with(q)
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    return b, log, st


def test_a_wide_bid_does_not_stop_a_shadow_trade_out():
    """The stop triggers on the last trade, as the book's declared model says: a bid under the stop
    with the trade above it is a quote, not a stop."""
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    assert trade["leg_a"]["stop"] == pytest.approx(99.85)
    q["BBB"] = {"bid": 99.30, "ask": 99.32, "last": 100.40}
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}}, {"BBB": {"symbol": "BBB"}}, False)
    assert trade["leg_a"]["open"] is True and trade["leg_b"]["open"] is True
    q["BBB"] = {"bid": 99.30, "ask": 99.32, "last": 99.30}
    b.track(at("10:02"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}}, {"BBB": {"symbol": "BBB"}}, False)
    assert trade["leg_a"]["open"] is False, "a trade through the stop does exit"
    assert [x["rule"] for x in trade["leg_a"]["exits"]] == ["stop"]


def test_a_tick_under_ema9_is_not_a_candle_closing_under_it_in_the_shadow_book():
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    q["BBB"] = {"bid": 101.90, "ask": 101.95, "last": 101.90}       # the target: the runner is born
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 101.9, "bar_age_sec": 5}},
            {"BBB": {"symbol": "BBB"}}, False)
    trade = st["shadow_book"][0]
    assert trade["leg_b"]["at_target"] is True and trade["leg_b"]["second_stop"] == pytest.approx(100.5)
    # the tick is under EMA9 and the candle closed above it: no exit
    q["BBB"] = {"bid": 100.55, "ask": 100.57, "last": 100.55}
    b.track(at("10:02"), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 100.65, "bar_age_sec": 5}},
            {"BBB": {"symbol": "BBB"}}, False)
    assert trade["leg_b"]["open"] is True
    # the candle closes under it: the runner exits
    b.track(at("10:03"), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 100.40, "bar_age_sec": 5}},
            {"BBB": {"symbol": "BBB"}}, False)
    assert [x["rule"] for x in trade["leg_b"]["exits"]][-1] == "below_ema9"
