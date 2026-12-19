"""The trigger model, on both sides: a stop or target fires on a TRADE, and EMA9/VWAP on a CANDLE.

SPEC v04 §7: the entry stop triggers on a trade. §8: the stop triggers when the last trade is at or
below it and fills at the bid; the target fills only when a trade prints at least a cent above it.
The bid is the price of the market sale, never the trigger.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402
from monday.books import MissedBook, VirtualBook                 # noqa: E402
from monday.chain import Chain                                   # noqa: E402
from monday.ledger import PairedLedger                           # noqa: E402
from monday import shadow as shadowbook                          # noqa: E402

EST = fakes.EST
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "commission_per_share": 0.005, "slippage_pct": 0.02,
       "max_spread_pct": 0.30,
       "books": {"V0": {"stop": "pct", "target": True}}}


@pytest.fixture(autouse=True)
def _the_quotes_carry_a_timestamp(monkeypatch):
    """The dicts below are hand-built and carried no `quote_ts`.

    `signals.quote_check` now refuses a quote whose timestamp is missing or unreadable instead of
    reading it as live, which is right: `LiveMarket.snapshot` always fills `quote_ts` from the
    stream's own timestamp (`marketdata.py: "quote_ts": _iso(q["ts"]) if q.get("ts") else ""`), so
    the production shadow path supplies one. These fixtures build the quote by hand, so they stamp
    it here and say so rather than leaving the gate to read silence as a usable quote.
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


def market(bid, ask, last, hhmm="10:05"):
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (bid, ask, at(hhmm))})
    m.last_trade["AAA"] = (last, at(hhmm))
    return m


def missed_position():
    return {"symbol": "AAA", "qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.30,
            "decision_ask": 100.0, "a": {"open": True, "exits": []},
            "b": {"first_open": True, "second_open": True, "at_target": False,
                  "qty_first": 5, "qty_second": 5, "second_stop": 99.35, "exits": []}}


# ---------------------------------------------------------------- the missed book, stops
def test_the_missed_book_stops_on_the_last_trade_and_not_on_the_bid():
    mb = MissedBook(CFG, lambda *a: None)
    p = missed_position()
    mb._exit_a(p, 99.00, 100.20, "10:00", False)         # the bid is under the stop, the trade is not
    assert p["a"]["open"] is True, "a bid under the stop is a quote, not a stop"
    mb._exit_a(p, 99.00, 99.30, "10:01", False)          # now a trade is through the stop
    assert p["a"]["open"] is False and p["a"]["exits"][-1]["rule"] == "stop"
    assert p["a"]["exits"][-1]["px"] == pytest.approx(99.00), "the sale is at the bid"


def test_the_missed_book_runner_stops_on_the_last_trade_too():
    mb = MissedBook(CFG, lambda *a: None)
    p = missed_position()
    p["b"].update({"at_target": True, "second_stop": 100.0})
    mb._exit_b(p, 99.50, 100.40, {}, "10:00", False)     # bid under the entry stop, trade above it
    assert p["b"]["second_open"] is True
    mb._exit_b(p, 99.50, 100.00, {}, "10:01", False)
    assert p["b"]["second_open"] is False
    assert p["b"]["exits"][-1]["rule"] == "breakeven"


# ---------------------------------------------------------------- the missed book, targets
def test_the_missed_book_target_needs_a_trade_a_cent_through_it():
    mb = MissedBook(CFG, lambda *a: None)
    p = missed_position()
    mb._exit_a(p, 101.40, 101.30, "10:00", False)        # the bid is through, the trade is only at it
    assert p["a"]["open"] is True, "a touch does not fill a resting limit in the queue"
    mb._exit_a(p, 101.40, 101.31, "10:01", False)
    assert p["a"]["open"] is False and p["a"]["exits"][-1]["rule"] == "target"


def test_the_missed_book_ema9_is_judged_on_the_candle_not_on_the_tick():
    mb = MissedBook(CFG, lambda *a: None)
    p = missed_position()
    p["b"].update({"at_target": True, "second_stop": 100.0})
    sig = {"ema9": 100.6, "vwap": 100.1, "bar_c": 100.65, "bar_age_sec": 5}
    mb._exit_b(p, 100.55, 100.55, sig, "10:00", False)   # the tick is under EMA9, the candle is above
    assert p["b"]["second_open"] is True
    sig["bar_c"] = 100.40                                # the candle closes under it
    mb._exit_b(p, 100.55, 100.55, sig, "10:01", False)
    assert p["b"]["exits"][-1]["rule"] == "close_below_ema9"


# ---------------------------------------------------------------- V0-V6, the target
def entered_v0():
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, lambda *a: None)
    m = market(99.99, 100.0, 100.0, "10:00")
    book.on_minute(at("10:00"), [{"symbol": "AAA", "ready": True, "rel_strength": 1.0, "rank": 1}], m)
    book.settle(at("10:01"), m)          # SPEC v09 §8.2: the limit is read against the ask path
    assert "AAA" in book.positions
    p = book.positions["AAA"]
    return book, p


def test_v0_target_needs_a_trade_a_cent_through_it():
    book, p = entered_v0()
    book.on_minute(at("10:05"), [], market(101.30, 101.32, 101.30))
    assert "AAA" in book.positions, "a bid at the target is not a fill"
    book.on_minute(at("10:06"), [], market(101.31, 101.33, 101.31))
    assert "AAA" not in book.positions
    assert book.closed[-1]["rule"] == "target"
    assert book.closed[-1]["exit"] == pytest.approx(101.30), "a limit sell fills at its own price"


def test_v0_stop_fires_on_the_last_trade_not_on_the_bid():
    book, p = entered_v0()
    book.on_minute(at("10:05"), [], market(99.30, 99.32, 100.20))
    assert "AAA" in book.positions, "the stop needs a trade at or below it"
    book.on_minute(at("10:06"), [], market(99.30, 99.32, 99.30))
    assert "AAA" not in book.positions and book.closed[-1]["rule"] == "stop"
    assert book.closed[-1]["exit"] == pytest.approx(99.30)


# ---------------------------------------------------------------- the ledger and the shadow book
def test_the_ledger_target_needs_a_trade_a_cent_through_it(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    led = PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.30)
    led.observe("AAA", "10:01", 101.40, 101.30, 100.2, 100.1)     # bid through, trade only at the level
    rec = led.open["AAA-2026-12-14-100000-ET"]
    assert rec["a"]["open"] is True
    led.observe("AAA", "10:02", 101.40, 101.31, 100.2, 100.1)
    assert rec["a"]["exits"][-1]["rule"] == "target"


def test_the_shadow_book_target_needs_a_trade_a_cent_through_it():
    q = {"AAA": {"bid": 99.99, "ask": 100.0, "last": 100.0}}

    def snap(snapshot):
        sym = (snapshot or {}).get("symbol")
        return {"ask": q[sym]["ask"], "bid": q[sym]["bid"], "last": q[sym]["last"], "quote_ts": ""}

    rows = []
    b = shadowbook.ShadowBook({"AAA": 120}, CFG, lambda n, r: rows.append(r), snap,
                              lambda dt: dt.strftime("%Y-%m-%d %H:%M:%S ET"))
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    sig = {"symbol": "AAA", "ready": True, "cond": {c: True for c in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
           "orh": 99.0, "bar_t": "10:00", "bar_o": 99.5, "bar_c": 100.0, "bar_v": 3000, "vol_base": 1000.0,
           "vol_ratio": 3.0, "vwap": 99.5, "ema9": 99.6, "stock_gain": 2.0, "qqq_gain": 0.2,
           "spread_pct": 0.02, "ask": 100.0, "bid": 99.99, "rel_strength": 1.0}
    b.cycle(at("10:00"), st, {"AAA": sig}, {"AAA": {"symbol": "AAA"}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    trade = st["shadow_book"][0]
    target = trade["leg_a"]["target"]
    q["AAA"] = {"bid": round(target + 0.01, 2), "ask": round(target + 0.03, 2), "last": target}
    b.track(at("10:01"), st, {"AAA": {"vwap": 99.5, "ema9": 99.6, "bar_c": 100.0, "bar_age_sec": 5}},
            {"AAA": {"symbol": "AAA"}}, False)
    assert trade["leg_a"]["open"] is True, "a bid at the target is not a fill"
    q["AAA"] = {"bid": round(target + 0.01, 2), "ask": round(target + 0.03, 2), "last": round(target + 0.01, 2)}
    b.track(at("10:02"), st, {"AAA": {"vwap": 99.5, "ema9": 99.6, "bar_c": 100.0, "bar_age_sec": 5}},
            {"AAA": {"symbol": "AAA"}}, False)
    assert [x["rule"] for x in trade["leg_a"]["exits"]] == ["target"]


def test_v0_target_fills_at_its_own_price_not_at_the_bid():
    """A target is a resting limit sell: it fills at the target, not at the bid at that minute. The
    stop is the opposite, a market sell at the bid, and the asymmetry is deliberate."""
    book, p = entered_v0()
    target = p["target"]
    book.on_minute(at("10:06"), [], market(round(target + 0.01, 2), round(target + 0.03, 2),
                                           round(target + 0.01, 2)))
    rec = book.closed[-1]
    assert rec["rule"] == "target"
    assert rec["exit"] == pytest.approx(target), "the bid was a cent above; the fill is the target"
    assert rec["exit_source"] == "target level"


def test_the_ledger_target_fills_at_its_own_price(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    led = PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.30)
    led.observe("AAA", "10:02", 101.40, 101.31, 100.2, 100.1)
    rec = led.open["AAA-2026-12-14-100000-ET"]
    assert rec["a"]["exits"][-1]["rule"] == "target"
    assert rec["a"]["exits"][-1]["px"] == pytest.approx(101.30)
    assert rec["b"]["exits"][-1]["px"] == pytest.approx(101.30)


def test_the_shadow_book_target_fills_at_its_own_price():
    q = {"AAA": {"bid": 99.99, "ask": 100.0, "last": 100.0}}

    def snap(snapshot):
        sym = (snapshot or {}).get("symbol")
        return {"ask": q[sym]["ask"], "bid": q[sym]["bid"], "last": q[sym]["last"], "quote_ts": ""}

    rows = []
    b = shadowbook.ShadowBook({"AAA": 120}, CFG, lambda n, r: rows.append(r), snap,
                              lambda dt: dt.strftime("%Y-%m-%d %H:%M:%S ET"))
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    sig = {"symbol": "AAA", "ready": True, "cond": {c: True for c in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
           "orh": 99.0, "bar_t": "10:00", "bar_o": 99.5, "bar_c": 100.0, "bar_v": 3000, "vol_base": 1000.0,
           "vol_ratio": 3.0, "vwap": 99.5, "ema9": 99.6, "stock_gain": 2.0, "qqq_gain": 0.2,
           "spread_pct": 0.02, "ask": 100.0, "bid": 99.99, "rel_strength": 1.0}
    b.cycle(at("10:00"), st, {"AAA": sig}, {"AAA": {"symbol": "AAA"}}, real_candidates=[], taken=[],
            slots_free_before=2, force_flat=False)
    trade = st["shadow_book"][0]
    target = trade["leg_a"]["target"]
    q["AAA"] = {"bid": round(target + 0.02, 2), "ask": round(target + 0.04, 2), "last": round(target + 0.01, 2)}
    b.track(at("10:01"), st, {"AAA": {"vwap": 99.5, "ema9": 99.6, "bar_c": 100.0, "bar_age_sec": 5}},
            {"AAA": {"symbol": "AAA"}}, False)
    assert trade["leg_a"]["exits"][-1]["px"] == pytest.approx(target)


def test_the_missed_book_target_fills_at_its_own_price():
    mb = MissedBook(CFG, lambda *a: None)
    p = missed_position()
    mb._exit_a(p, 101.40, 101.31, "10:00", False)
    assert p["a"]["exits"][-1]["rule"] == "target"
    assert p["a"]["exits"][-1]["px"] == pytest.approx(101.30)


def test_the_returned_group_opens_at_the_first_ask_after_the_cancel_not_at_the_limit():
    """SPEC v06 §9: a cancelled entry opens the missed position at the FIRST ASK AFTER THE CANCEL, for
    both groups. The returned group is not priced at the limit: the cancel is evidence we did not get
    that fill, so pricing it there assumes the fill we are measuring the absence of."""
    mb = MissedBook(CFG, lambda *a: None)

    class _M:
        def snapshot(self, sym):
            return {"bid": 100.00, "ask": 100.02, "last": 100.01, "quote_ts": ""}

    rec = {"symbol": "AAA", "qty": 10, "order_id": "o1", "decision_ask": 100.0,
           "limit_price": 100.02, "stop": 99.35, "target": 101.30}
    mb.register(rec, at("10:00"), _M(), windows={"o1": {
        "mechanism": {"returned_to_limit": True, "ask_never_approached": False},
        "after_cancel_samples": [{"ask": 100.07, "last": 100.05, "bid": 100.04}]}})
    p = mb.positions["AAA"]
    assert p["group"] == "returned"
    assert p["entry"] == pytest.approx(100.07), "the first ask after the cancel, not the 100.02 limit"
    assert "first ask after the cancellation" in p["entry_rule"]
