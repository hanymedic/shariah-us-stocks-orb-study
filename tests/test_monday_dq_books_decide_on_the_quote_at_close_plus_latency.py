"""DQ: the live virtual books decide on the §4.4 decision quote, not on the cycle's snapshot.

SPEC v10 §4.4: the decision quote is the last quote at or before the decision time, which is the
candle's close plus the latency from that close to the order being sent (a declared 2 s until it is
measured, §10); the 5 s quote-age guard (§5) applies to that quote. §8.2: the virtual books' decision
is that quote and their order arrives 500 ms after it is sent, "live and replay alike" - the replay
reads the quote at close + latency and starts the order there (`monday/replay/engine.py`,
`entry_window_start_s`, `rest_against_path`).

The live books read `market.snapshot(sym)` at the cycle instant instead, priced the limit from that
ask and started the order at the cycle instant + 500 ms. A cycle runs about a second after the minute
and later still once the accounts have sent their orders, so the books decided on whatever quote stood
when the cycle reached them: a different ask, a different limit and a different window from the
replay's, and none of the §4.4 guards (no quote at the decision time, a stale decision quote, a
decision ask at or under the opening range) were asked of the quote that priced the order.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import books, marketdata                              # noqa: E402

EST = timezone(timedelta(hours=-5))
CFG = {"start_capital": 100000.0, "position_pct": 20.0, "max_positions": 2, "max_invested_pct": 40.0,
       "cash_guard_pct": 98.0, "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "flat_by": "15:50",
       "cooldown_minutes": 30, "entry_window_sec": 10, "max_quote_age_sec": 5, "max_spread_pct": 0.3,
       "decision_latency_declared_sec": 2.0,
       "entry_limit_floor_cents": 1, "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3}
V0 = {"stop": "pct", "target": True}


def at(hhmm, sec=0.0):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST) + timedelta(seconds=sec)


def sig(orh=99.0):
    # the 10:00 candle: it opened at 10:00:00 and closed at 10:01:00; the decision is 10:01:02
    return {"symbol": "AAA", "ready": True, "rel_strength": 1.0, "atr14": None, "rank": 1,
            "bar_ts": at("10:00").isoformat(), "bar_t": "10:00", "orh": orh}


def market(quotes):
    """quotes: [(seconds after 10:01:00, ask)], each with a one-cent spread, all on the stream."""
    m = marketdata.ReplayMarket(["AAA"])
    for sec, ask in quotes:
        m.on_quote("AAA", round(ask - 0.01, 2), ask, at("10:01", sec))
    m.last_trade["AAA"] = (100.45, at("10:01"))             # a traded name: a print to mark it on
    return m


def book():
    rows = []
    return books.VirtualBook("V0", dict(V0), CFG, lambda f, r: rows.append(r)), rows


# the quote standing at the decision moment (10:01:02) is 100.50; by the time the cycle reaches the
# books (10:01:05) the ask has run to 101.00
RUN = [(0.5, 100.00), (1.9, 100.50), (4.0, 101.00)]


def test_the_order_is_priced_from_the_quote_at_close_plus_latency_and_arrives_500ms_later():
    b, rows = book()
    m = market(RUN)
    b.on_minute(at("10:01", 5.0), [sig()], m)
    o = b.pending.get("AAA")
    assert o is not None, [r for r in rows]
    assert o["ask"] == pytest.approx(100.50), (
        "the order was priced from the cycle's snapshot ask %s, not the §4.4 decision quote 100.50"
        % o["ask"])
    assert o["limit"] == pytest.approx(100.53)
    assert marketdata.parse_iso(o["sent"]) == at("10:01", 2.0), "sent at the decision moment"
    assert marketdata.parse_iso(o["arrival"]) == at("10:01", 2.5), "arrives 500 ms after it is sent"
    b.on_minute(at("10:02", 5.0), [], m)
    p = b.positions["AAA"]
    assert p["entry"] == pytest.approx(100.50) and p["fill_how"] == "on_arrival"


def test_a_decision_ask_at_or_under_the_opening_range_is_refused():
    b, rows = book()
    b.on_minute(at("10:01", 5.0), [sig(orh=100.60)], market(RUN))
    assert "AAA" not in b.pending, (
        "the decision ask (100.50) is under the opening range (100.60); the snapshot's 101.00 is not "
        "the quote the decision stands on")
    assert b.rejections.get("decision_ask_below_opening_range") == 1


def test_a_decision_quote_older_than_five_seconds_is_refused():
    b, _ = book()
    m = market([(-12.0, 100.00), (4.0, 101.00)])            # 10:00:48, then nothing until 10:01:04
    b.on_minute(at("10:01", 5.0), [sig()], m)
    assert "AAA" not in b.pending, "a 14 s old decision quote passed the 5 s guard"
    assert b.rejections.get("quote_stale") == 1


def test_no_quote_at_or_before_the_decision_moment_is_the_no_quote_guard():
    b, rows = book()
    m = market([(4.0, 101.00)])                             # the first quote comes after the decision
    b.on_minute(at("10:01", 5.0), [sig()], m)
    assert "AAA" not in b.pending, "an entry with no quote at the decision moment was priced"
    assert b.rejections.get("no_quote") == 1
    refused = [r for r in rows if r.get("kind") == "book_entry_refused"]
    assert refused and refused[0]["reason"] == "no_quote"


def test_a_cycle_that_runs_before_the_decision_moment_settles_on_the_decision_quote():
    """The cycle runs at 10:01:01, a second before the decision moment: the quote standing at
    10:01:02 does not exist yet. The order is held on the quote known then, and the next cycle, when
    the series covers 10:01:02, prices it from the decision quote itself."""
    b, rows = book()
    m = market([(0.5, 100.00)])
    b.on_minute(at("10:01", 1.0), [sig()], m)
    assert "AAA" in b.pending
    m.on_quote("AAA", 100.39, 100.40, at("10:01", 1.8))   # arrives after the cycle, before 10:01:02
    b.on_minute(at("10:02", 1.0), [], m)
    p = b.positions.get("AAA")
    assert p is not None, rows
    assert p["ask"] == pytest.approx(100.40) and p["limit"] == pytest.approx(100.43), (
        "the order kept the provisional 100.00 ask instead of the decision quote 100.40")
    assert p["entry"] == pytest.approx(100.40)
    assert [r for r in rows if r.get("kind") == "book_decision_quote_revised"]


def test_the_engine_hands_the_books_its_decision_latency(tmp_path):
    """The books' decision moment uses the same measured-or-declared latency as the accounts'."""
    if os.path.join(ROOT, "tests") not in sys.path:
        sys.path.insert(0, os.path.join(ROOT, "tests"))
    import test_monday_engine as base
    eng, _cfg, _symbols = base.build(tmp_path)
    eng.state["decision_latency"] = {"median": 3.5, "n": 40}
    eng._signals = lambda now, symbols=None: {}
    eng._ensure_quotes = lambda now, sigs: sigs
    eng.on_minute(base.at("10:00"))
    assert eng.decision_latency()[0] == pytest.approx(3.5)
    assert getattr(eng.books, "latency_s", None) == pytest.approx(3.5), (
        "the books were not given the engine's decision latency")
