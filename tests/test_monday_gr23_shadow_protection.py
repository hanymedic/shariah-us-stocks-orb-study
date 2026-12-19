"""GR-23: a shadow stop and the 15:50 flatten do not wait for a usable quote.

`track` called `_valid_mark` first and `continue`d when the quote was not usable, so every shadow
exit - the stop, B's breakeven stop and the 15:50 flatten included - waited for a clean quote. Ranks
101 to 190 are the wider names, so shadow stops were deferred exactly where spreads are wide, which
flatters the book whose only job is to measure those names fairly; and a trade whose quote stayed
wide never reached `_finish`, so it was still open past the close and its result was never booked.

The broker triggers a stop on a trade print and the bid is only the price of the sale. These tests
hold that: the stop, the breakeven stop and the flatten fire on the print whatever the quote is
doing, priced at the bid when the quote is usable and at the level otherwise, marked as a quote
defect. Only B's runner candle exits (EMA9, VWAP) wait, and only for the three-candle bound the
engine already puts on its own.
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


@pytest.fixture(autouse=True)
def _the_quotes_carry_a_timestamp(monkeypatch):
    """A live quote always carries its stream timestamp; a hand-built one has to be given it.

    `LiveMarket.snapshot` (`marketdata.py`) returns `quote_ts` from the trade's own `ts` on every
    quote it hands out, and the engine builds the shadow book's quotes through it. The staleness
    guard reads that field, so these fixtures - which build quote dicts by hand - stamp what
    production always supplies. Nothing is hidden by it: a quote with no timestamp cannot come out
    of `snapshot()`.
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


def sig(sym, rel=2.0):
    return {"symbol": sym, "ready": True, "cond": {"c1": True, "c2": True, "c3": True, "c4": True,
                                                   "c5": True, "c6": True, "c7": True},
            "orh": 100.2, "bar_t": "10:00", "bar_o": 100.3, "bar_c": 100.5, "bar_v": 3000,
            "vol_base": 1000.0, "vol_ratio": 3.0, "vwap": 100.1, "ema9": 100.2,
            "stock_gain": 2.0, "qqq_gain": 0.2, "spread_pct": 0.02, "ask": 100.5, "bid": 100.48,
            "rel_strength": rel}


def shadow_entered(q):
    """One open shadow trade on BBB, entered at the ask the same way the engine opens it."""
    log = Log()

    def snap(snapshot):
        sym = (snapshot or {}).get("symbol")
        return {"ask": q[sym]["ask"], "bid": q[sym]["bid"], "last": q[sym]["last"], "quote_ts": ""}

    b = shadowbook.ShadowBook({"AAA": 1, "BBB": 120, "CCC": 150}, CFG, log, snap, stamp)
    b.equity = 100000.0
    st = {"shadow_book": [], "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}},
            real_candidates=[], taken=[], slots_free_before=2, force_flat=False)
    assert st["shadow_book"], "the fixture did not open the shadow trade this test is about"
    return b, log, st


def exits(log):
    return [r for _n, r in log.rows if r.get("kind") == "shadow_leg_exit"]


def test_a_stop_through_a_half_percent_spread_closes_in_that_minute():
    """The register's test: last trade through the stop while the spread is 0.5%."""
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    stop = trade["leg_a"]["stop"]
    assert stop == pytest.approx(99.85)
    # 99.30 bid against 99.81 ask is a 0.51% spread: wider than the 0.30% the engine will trade on
    q["BBB"] = {"bid": 99.30, "ask": 99.81, "last": 99.30}
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, False)

    a = trade["leg_a"]
    assert a["open"] is False, "the stop waited for a usable quote and the position is still open"
    row = [x for x in exits(log) if x["leg"] == "a"]
    assert row and row[0]["rule"] == "stop"
    assert row[0]["t"] == stamp(at("10:01")), "the stop did not close in the minute it triggered"
    assert row[0]["quote_defect"] is True, "an exit priced without a usable quote is a quote defect"
    assert row[0]["quote_valid"] is False and row[0]["spread_pct"] == pytest.approx(0.512, abs=0.01)


def test_the_stop_sells_at_the_bid_when_the_quote_is_usable():
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    q["BBB"] = {"bid": 99.80, "ask": 99.82, "last": 99.80}      # 0.02%: usable
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, False)
    row = [x for x in exits(log) if x["leg"] == "a"][0]
    assert row["rule"] == "stop" and row["exit"] == pytest.approx(99.80), (
        "a usable quote means the sale is priced at the bid, not at the level")
    assert row["quote_defect"] is False


def test_the_1550_flatten_closes_a_position_whose_quote_stays_wide():
    """Before this, a wide quote held the trade open past the close and it was never booked."""
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    trade = st["shadow_book"][0]
    q["BBB"] = {"bid": 100.10, "ask": 100.62, "last": 100.40}   # 0.52% all through the close
    b.track(at("15:50"), st, {"BBB": {"vwap": 100.1, "ema9": 100.5}},
            {"BBB": {"symbol": "BBB"}}, True)
    assert trade["leg_a"]["open"] is False and trade["leg_b"]["open"] is False, (
        "the flatten left the shadow position open past the close")
    closed = [r for _n, r in log.rows if r.get("kind") == "shadow_trade_closed"]
    assert closed, "the trade never reached _finish, so it has no result"
    assert st["shadow_book"] == []


def test_the_ema9_exit_still_waits_for_a_usable_quote_and_for_its_bound():
    """Only the candle exits wait, and the bound is the engine's three candles."""
    q = {"BBB": {"bid": 100.48, "ask": 100.50, "last": 100.48}}
    b, log, st = shadow_entered(q)
    q["BBB"] = {"bid": 101.90, "ask": 101.95, "last": 101.90}   # the target: the runner is born
    b.track(at("10:01"), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 101.9, "bar_age_sec": 5}},
            {"BBB": {"symbol": "BBB"}}, False)
    trade = st["shadow_book"][0]
    assert trade["leg_b"]["at_target"] is True

    # a crossed quote with the candle closed under EMA9: the candle exit waits, and counts
    q["BBB"] = {"bid": 100.55, "ask": 100.50, "last": 100.55}
    for minute in ("10:02", "10:03"):
        b.track(at(minute), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 100.40,
                                         "bar_age_sec": 5}}, {"BBB": {"symbol": "BBB"}}, False)
    assert trade["leg_b"]["open"] is True, "the candle exit sold inside its bound"
    assert trade["quote_defect_candles"] == 2

    # the third candle: past the bound, it sells at market and the exit is classified
    b.track(at("10:04"), st, {"BBB": {"vwap": 100.1, "ema9": 100.6, "bar_c": 100.40,
                                      "bar_age_sec": 5}}, {"BBB": {"symbol": "BBB"}}, False)
    row = [x for x in exits(log) if x["leg"] == "b2"]
    assert row and row[-1]["rule"] == "below_ema9"
    assert row[-1]["quote_defect"] is True and row[-1]["exit"] == pytest.approx(100.55)
