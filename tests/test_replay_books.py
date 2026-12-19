"""The books' fill model: §6 limit rule, §8 exits, R, ambiguous minutes (items 14, 15e, 15f, 23)."""
import sys
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as R         # noqa: E402
from monday.replay import quote_source as Q   # noqa: E402
from monday.replay import synth               # noqa: E402

DAY = "2025-01-30"


# ---------------------------------------------------------------- §6 limit rule
def test_limit_above_33_33_is_two_bps_capped_at_three():
    lim = B.entry_limit(100.00)
    assert lim["limit"] == 100.02 and abs(lim["offset_bps"] - 2.0) < 1e-9
    lim = B.entry_limit(200.00)          # 2 bps = 4 c, 3 bps cap = 6 c
    assert lim["limit"] == 200.04
    lim = B.entry_limit(400.00)          # 2 bps = 8 c, cap 12 c
    assert lim["limit"] == 400.08


def test_below_33_33_the_one_cent_tick_wins_over_the_cap():
    for ask in (10.0, 20.0, 33.32):
        lim = B.entry_limit(ask)
        assert lim["limit"] == B.ceil_to_cent(ask + 0.01), ask
        assert lim["offset_cents"] == 1.0
        assert lim["below_33_33"] is True
    assert B.entry_limit(10.0)["offset_bps"] == pytest.approx(10.0)      # 1 c on $10 is 10 bps
    assert B.entry_limit(20.0)["offset_bps"] == pytest.approx(5.0)


def test_widened_offset_is_five_bps_capped_at_six():
    lim = B.entry_limit(100.00, widened=True)
    assert lim["limit"] == 100.05 and abs(lim["offset_bps"] - 5.0) < 1e-9
    assert B.entry_limit(200.00, widened=True)["limit"] == 200.10        # 5 bps, under the 6 bps cap
    # 5 bps is under the 6 bps cap at every price above the 1 c floor, so the cap only binds
    # through the cent rounding; 5 bps of 2000 is 1.00 exactly.
    assert B.entry_limit(2000.00, widened=True)["limit"] == 2001.00


def test_widened_offset_steps_in_whole_cents_below_33_33():
    assert B.entry_limit(20.0, widened=True)["offset_cents"] == 2.0
    assert B.entry_limit(10.0, widened=True)["limit"] == 10.02
    assert B.entry_limit(50.0, widened=True)["offset_cents"] == 3.0      # 5 bps = 2.5 c, rounded up


# ---------------------------------------------------------------- the resting limit
def _path(events):
    return Q.RecordedPath(events, None)


def test_a_resting_limit_fills_only_when_the_ask_comes_to_it():
    lim = B.entry_limit(100.00)["limit"]                       # 100.02
    # the decision saw 100.00; the ask then runs to 100.05 and never comes back to the limit
    ran = _path([(600.0, 99.98, 100.00, 100.00)] +
                [(600.0 + k * 5, 100.03, 100.05, 100.04) for k in range(1, 12)])
    rec = B.rest_against_path(ran, lim, 600.0, 10.0)
    assert rec["filled"] is False and rec["cancel_t"] == 610.0
    assert rec["ask_at_send"] == 100.05 and rec["high_ask"] == 100.05

    # the ask is still at the decision's price when the order arrives: it fills at that ask,
    # which is inside the limit, so the book pays 100.00 and not 100.02
    still = _path([(600.0, 99.98, 100.00, 100.00), (601.0, 99.98, 100.00, 100.00)])
    rec = B.rest_against_path(still, lim, 600.0, 10.0)
    assert rec["filled"] is True and rec["fill_price"] == 100.00 and rec["fill_t"] == 601.0

    dip = _path([(600.0, 99.98, 100.00, 100.00), (601.0, 100.03, 100.05, 100.04),
                 (604.0, 99.97, 100.01, 100.00), (607.0, 99.96, 100.02, 100.01)])
    rec = B.rest_against_path(dip, lim, 600.0, 10.0)
    assert rec["filled"] is True and rec["fill_price"] == 100.01 and rec["fill_t"] == 604.0


def test_the_order_never_outlives_its_own_minute():
    lim = B.entry_limit(100.00)["limit"]
    late = _path([(600.0, 99.9, 100.9, 100.5), (657.0, 99.0, 99.5, 99.5)])
    rec = B.rest_against_path(late, lim, 600.0, 10.0)
    assert rec["end_s"] == 610.0 and rec["filled"] is False      # 10 s, not the 57 s event
    late_in_minute = _path([(655.0, 99.9, 100.9, 100.5), (665.0, 99.0, 99.5, 99.5)])
    rec = B.rest_against_path(late_in_minute, lim, 655.0, 20.0)
    assert rec["end_s"] == 660.0 and rec["filled"] is False      # the minute ends it at 660


def test_a_cancel_records_whether_the_ask_returned_within_60_s():
    lim = B.entry_limit(100.00)["limit"]
    events = [(600.0, 99.9, 100.5, 100.4), (605.0, 99.9, 100.5, 100.4),
              (640.0, 99.9, 100.01, 100.2)]                     # came back at 40 s
    rec = B.rest_against_path(_path(events), lim, 600.0, 10.0)
    assert rec["filled"] is False
    assert rec["returned_within_60s"] is True
    assert rec["first_ask_after_cancel"] == 100.01

    away = [(600.0, 99.9, 100.5, 100.4), (605.0, 99.9, 100.5, 100.4),
            (700.0, 99.9, 100.6, 100.5)]
    rec = B.rest_against_path(_path(away), lim, 600.0, 10.0)
    assert rec["returned_within_60s"] is False


def test_widened_window_is_twenty_seconds_and_still_ends_with_the_minute():
    lim = B.entry_limit(100.00, widened=True)["limit"]           # 100.05
    events = [(600.0, 99.9, 100.10, 100.1), (618.0, 99.9, 100.04, 100.05)]
    assert B.rest_against_path(_path(events), lim, 600.0, 10.0)["filled"] is False
    assert B.rest_against_path(_path(events), lim, 600.0, 20.0)["filled"] is True
    events = [(650.0, 99.9, 100.10, 100.1), (661.0, 99.9, 100.04, 100.05)]
    rec = B.rest_against_path(_path(events), lim, 650.0, 20.0)
    assert rec["end_s"] == 660.0 and rec["filled"] is False


# ---------------------------------------------------------------- §8 exits
def _pos(entry=100.0, stop=99.35, target=101.30, floor=None, trail=None):
    return {"entry": entry, "stop": stop, "target": target, "floor": floor, "trail": trail,
            "hwm": entry, "risk_ps": entry - stop}


def _bar(o, h, l, c, i=20):
    return {"i": i, "o": o, "h": h, "l": l, "c": c, "v": 1000}


def test_the_target_needs_a_trade_a_cent_through_it():
    assert B.exit_for_bar(_bar(100.5, 101.30, 100.2, 101.1), _pos()) is None       # a touch
    out = B.exit_for_bar(_bar(100.5, 101.31, 100.2, 101.2), _pos())
    assert out["kind"] == "target" and out["price"] == 101.30


def test_the_stop_triggers_on_the_last_trade_and_fills_at_the_level():
    out = B.exit_for_bar(_bar(100.2, 100.4, 99.30, 99.40), _pos())
    assert out["kind"] == "stop" and out["price"] == 99.35
    gap = B.exit_for_bar(_bar(99.10, 99.20, 98.90, 99.00), _pos())                 # opens through
    assert gap["kind"] == "stop" and gap["price"] == 99.10


def test_same_minute_stop_and_target_is_stop_first_and_flagged():
    bar = _bar(100.4, 101.40, 99.20, 100.0)          # spans both
    official = B.exit_for_bar(bar, _pos(), policy="stop_first")
    assert official["kind"] == "stop" and official["ambiguous"] is True
    bound = B.exit_for_bar(bar, _pos(), policy="target_first")
    assert bound["kind"] == "target" and bound["ambiguous"] is True


def test_v6a_floor_arithmetic():
    pos = _pos(entry=100.0, stop=99.35, target=None, trail="V6a")
    B.update_trail(pos, _bar(101.0, 101.20, 100.9, 101.1))          # below +1.30%: no floor yet
    assert pos["floor"] is None
    B.update_trail(pos, _bar(101.4, 101.60, 101.3, 101.5))          # prints 101.30
    assert pos["floor"] == pytest.approx(101.30)
    B.update_trail(pos, _bar(102.0, 102.50, 101.9, 102.4))          # HWM 102.50
    assert pos["floor"] == pytest.approx(100.0 + 0.60 * (102.50 - 100.0))
    B.update_trail(pos, _bar(101.0, 101.1, 100.9, 101.0))           # never moves down
    assert pos["floor"] == pytest.approx(101.50)


def test_v6b_first_floor_is_at_plus_0_65_percent():
    pos = _pos(entry=100.0, stop=99.35, target=None, trail="V6b")
    B.update_trail(pos, _bar(100.6, 100.70, 100.5, 100.6))
    assert pos["floor"] == pytest.approx(100.65)
    B.update_trail(pos, _bar(101.5, 101.90, 101.4, 101.8))
    assert pos["floor"] == pytest.approx(max(100.65, 100.0 + 0.6 * 1.90))


# ---------------------------------------------------------------- R, dollars, risk
def test_r_is_the_result_divided_by_the_risk_entered_with():
    acct = B.BookAccount(B.BookSpec("V0"))
    acct.open("AAA", 100.0, 100, 99.35, 101.30, 10, meta={})
    trade = acct.close("AAA", 101.30, 20, "target")
    # the risk is what was actually put at risk: the entry paid, slippage included, minus the stop
    entry_paid = 100.0                                   # slippage is a cost line, not a price change
    assert trade["entry"] == pytest.approx(entry_paid)
    assert trade["risk"] == pytest.approx((entry_paid - 99.35) * 100)
    # before costs: the round 2.0 R only held before entry slippage existed
    assert trade["gross"] / trade["risk"] < 1.30 / 0.65
    slip = 100.0 * 100 * 0.0002 + 101.30 * 100 * 0.0002
    net = (101.30 - entry_paid) * 100 - 2 * 0.005 * 100 - slip
    assert trade["pnl"] == pytest.approx(net)                    # commission both ways,
    assert trade["r"] == pytest.approx(net / ((entry_paid - 99.35) * 100))   # slippage both ways
    assert trade["r"] < 2.0


def test_v2_risks_more_dollars_than_v0_and_r_leaves_only_the_stop():
    v0 = B.BookAccount(B.BookSpec("V0"))
    v2 = B.BookAccount(B.BookSpec("V2", stop_mode="atr"))
    for acct, atr, k in ((v0, None, None), (v2, 1.0, 1.3)):        # 1.3 x 1.00 = 1.30 wide stop
        stop = B.stop_for(acct.spec, 100.0, atr=atr, k=k)
        shares = acct.size(100.0, {"X": 100.0})
        acct.open("X", 100.0, shares, stop, 101.30, 10, meta={})
    t0, t2 = v0.trades, v2.trades
    risk0 = v0.positions["X"]["risk"]
    risk2 = v2.positions["X"]["risk"]
    assert risk2 > risk0 * 1.5                                      # V2 risks more dollars
    tr0 = v0.close("X", 101.30, 20, "target")
    tr2 = v2.close("X", 101.30, 20, "target")
    assert tr2["pnl"] == pytest.approx(tr0["pnl"])                  # same size, same % move
    assert tr2["r"] < tr0["r"]                                      # the wider stop shows in R
    # the old assertion was 1.30/0.65 exactly, which was only true before entry slippage existed:
    # the entry now pays 2 bps, so gross over risk is below the round 2.0 and R is below that again
    assert tr0["gross"] / tr0["risk"] < 1.30 / 0.65
    assert tr0["r"] < tr0["gross"] / tr0["risk"]                    # costs are charged, so R is net


# ---------------------------------------------------------------- the books are whole accounts
def test_each_book_runs_its_own_slots_cooldown_and_stop_ban():
    spec = B.BookSpec("V0")
    a, b = B.BookAccount(spec), B.BookAccount(spec)
    a.open("AAA", 100.0, 100, 99.35, 101.30, 10, meta={})
    a.close("AAA", 99.35, 12, "stop")
    assert "AAA" in a.banned and a.cooldown_until["AAA"] == 42
    assert a.can_enter("AAA", 20, {"AAA": 100.0})[0] is False
    assert b.can_enter("AAA", 20, {"AAA": 100.0})[0] is True        # untouched by a's stop


def test_a_book_holds_two_slots_and_a_working_buy_counts():
    acct = B.BookAccount(B.BookSpec("V0"))
    acct.open("AAA", 100.0, 100, 99.35, 101.30, 10, meta={})
    assert acct.can_enter("BBB", 11, {"AAA": 100.0, "BBB": 100.0})[0] is True
    acct.open("BBB", 100.0, 100, 99.35, 101.30, 11, meta={})
    assert acct.can_enter("CCC", 12, {"AAA": 100.0, "BBB": 100.0, "CCC": 100.0})[0] is False


# ---------------------------------------------------------------- the whole day, end to end
@pytest.fixture(scope="module")
def session():
    day_bars = synth.make_day(seed=3, symbols=4)
    history = synth.make_history(days=20, symbols=4)
    tape = synth.tape_for(day_bars, DAY)
    return day_bars, history, tape


def test_a_book_enters_on_the_limit_never_the_ask(session):
    day_bars, history, tape = session
    res = R.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert res.entries, "the synthetic session must produce entries, or the test proves nothing"
    for e in res.entries:
        assert e["limit"] > e["ask"], e                     # the limit is above the decision ask
        if e["filled"]:
            assert e["fill_price"] <= e["limit"] + 1e-9     # never pays more than the limit
        else:
            assert e["returned_within_60s"] is not None
    filled = [e for e in res.entries if e["filled"]]
    assert filled and any(e["fill_price"] < e["limit"] for e in filled)
    assert res.trades


def test_buying_the_ask_would_flatter_every_trade(session):
    """The measured size of the difference item 23 exists to remove."""
    day_bars, history, tape = session
    res = R.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    filled = [e for e in res.entries if e["filled"]]
    assert filled
    worse = sum((e["ask"] - e["limit"]) * t["shares"]
                for e, t in zip(filled, [t for t in res.trades if t["book"] == "V0"]))
    assert worse < 0, "a fill at the ask is a better price than a fill at the limit"
    assert abs(worse) > 0


def test_no_tape_means_no_entry_and_that_is_a_refusal_not_a_fill():
    day_bars = synth.make_day(seed=3, symbols=4)
    history = synth.make_history(days=20, symbols=4)
    res = R.simulate_day(DAY, day_bars, history, tape={}, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert res.synthetic_path is False
    assert not res.trades
    assert any(d["kind"] == "entry_refused" for d in res.decisions)


def test_every_entry_records_its_offset_in_cents_bps_and_r(session):
    day_bars, history, tape = session
    res = R.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0"), B.BookSpec("V5", widened=True)])
    for t in res.trades:
        assert t["offset_cents"] and t["offset_bps"] is not None
        assert 0 < t["offset_over_r"] < 1
    v5 = [t for t in res.trades if t["book"] == "V5"]
    v0 = [t for t in res.trades if t["book"] == "V0"]
    assert v5 and v0
    assert sum(t["offset_cents"] for t in v5) > sum(t["offset_cents"] for t in v0)


# ---------------------------------------------------------------- the per-book daily stop (§8)
def test_the_daily_stop_is_two_percent_below_the_sessions_opening_equity():
    acct = B.BookAccount(B.BookSpec("V0"), start=100000.0)
    assert acct.daily_stop == pytest.approx(98000.0)
    acct.halted = True
    ok, why = acct.can_enter("AAA", 20, {"AAA": 50.0})
    assert ok is False and why == "halted"


def test_a_book_that_hits_its_daily_stop_liquidates_and_stops_entering(monkeypatch):
    """§8: 2% below the session's opening equity, liquidate at the first valid bid, no more entries.

    The arithmetic is the account test above; this drives the engine's branch, with the threshold
    narrowed so a single losing trade crosses it deterministically.
    """
    from monday.replay import engine as E
    from monday.replay import synth
    real_init = B.BookAccount.__init__

    def init(self, spec, start=100000.0, **kw):
        kw["daily_stop_pct"] = 0.001
        real_init(self, spec, start=start, **kw)

    monkeypatch.setattr(B.BookAccount, "__init__", init)
    day_bars = synth.make_day(seed=11, symbols=2)
    # EA-25: the daily stop now runs after the broker legs and before the entries, as live.
    # The drop has to stay above the 49.88 stop leg, or the legs close the book before the daily
    # stop is read; the old 40.0 drop only reached the daily stop because the replay tested it on
    # positions it had opened in the same minute, before they had traded.
    for sym in ("SYM00", "SYM01"):
        px = 50.0
        for b in day_bars[sym]:
            if b["i"] < 30:
                o = px
                px = px * 1.0002
            else:
                o, px = px, 49.95
            b["o"], b["c"], b["h"], b["l"] = o, px, max(o, px), min(o, px)
            b["v"] = 40000 if 20 <= b["i"] < 24 else 2000
    for b in day_bars["QQQ"]:
        b["o"] = b["c"] = b["h"] = b["l"] = 400.0
    history = synth.make_history(days=20, symbols=2)
    res = E.simulate_day("2025-10-02", day_bars, history, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert any(d["kind"] == "daily_stop" for d in res.decisions), "the engine never halted a book"
    first = min(d["i"] for d in res.decisions if d["kind"] == "daily_stop")
    later = [d for d in res.decisions if d["kind"] == "entry_filled" and d["i"] > first]
    assert not later, "the book kept entering after its daily stop"


# ---------------------------------------------------------------- §6's last-trade field
def test_the_window_record_says_the_last_trade_is_not_available_rather_than_null():
    """the owner's decision, 2026-12-12: the tape carries no last trade, the field is audit-only, and it
    is written as an explicit sentence so a reader cannot mistake a tape property for a missing
    measurement."""
    lim = B.entry_limit(100.00)["limit"]
    no_last = _path([(605.0, 100.0, 100.02, None), (610.0, 100.0, 100.01, None)])
    rec = B.rest_against_path(no_last, lim, 600.0, 10.0)
    assert rec["last_trade_at_send"] == B.LAST_TRADE_UNAVAILABLE == "not available in replay"
    assert rec["last_trade_at_end"] == "not available in replay"
    # a tape that does carry the field keeps the number: the sentence marks a tape property only
    with_last = _path([(605.0, 100.0, 100.02, 100.005), (610.0, 100.0, 100.01, 100.01)])
    rec = B.rest_against_path(with_last, lim, 600.0, 10.0)
    assert rec["last_trade_at_send"] == 100.005 and rec["last_trade_at_end"] == 100.01
    # no quote in the window at all: still the sentence, never None
    rec = B.rest_against_path(_path([]), lim, 600.0, 10.0)
    assert rec["last_trade_at_send"] == "not available in replay"
    assert rec["last_trade_at_end"] == "not available in replay"


def test_the_sixty_second_window_is_read_across_the_minute_boundary():
    """§9 measures 60 s from the cancel, which is 10 s into the next minute and reaches into the one
    after it. Handing rest_against_path a single minute made the window the rest of that minute."""
    lim, start = 100.02, 660.0                      # rests 660..670 in minute 11 (660-720)
    one = _path([(662.0, 100.0, 100.10, None), (668.0, 100.0, 100.12, None)])
    rec = B.rest_against_path(one, lim, start, 10.0)
    assert rec["returned_within_60s"] is False and rec["first_ask_after_cancel"] is None
    span = _path([(662.0, 100.0, 100.10, None), (668.0, 100.0, 100.12, None),
                  (725.0, 100.0, 100.01, None)])
    rec = B.rest_against_path(span, lim, start, 10.0)
    assert rec["returned_within_60s"] is True and rec["first_ask_after_cancel"] == 100.01


def _entry_day():
    """A day whose signal passes all seven conditions, with the decision ask 2 dollars above the fill."""
    from monday.replay import synth
    # a steady rise so the close clears the opening range from the entry window on, and a decision
    # ask two dollars above the inside ask so the two anchoring rules give different stops
    day_bars = synth.make_day(seed=4, symbols=1, minutes=60, trend=0.0004, spike=3.0)
    history = synth.make_history(days=20, symbols=1)
    return day_bars, history


def _entry_tape(day_bars, day, sym="SYM00"):
    from monday.replay.quote_source import RecordedPath
    tape = {}
    for b in day_bars[sym]:
        i = b["i"]
        ask = b["c"] + 2.0
        fill = b["c"] - 0.02
        tape.setdefault((sym, day), {})[i] = RecordedPath(sorted([
            (i * 60.0 + 59.0, ask - 0.02, ask, None),
            (i * 60.0 + 3.0, fill - 0.02, fill, None)]), None)
    for b in day_bars["QQQ"]:
        tape.setdefault(("QQQ", day), {})[b["i"]] = RecordedPath(
            [(b["i"] * 60.0 + 55.0, b["c"] - 0.01, b["c"], None)], None)
    return tape


def test_the_engine_takes_the_stop_and_target_from_the_fill_not_the_decision_ask():
    """The wiring, not the arithmetic: simulate_day must hand the FILL to stop_for and target_for."""
    day = "2025-02-02"
    day_bars, history = _entry_day()
    tape = _entry_tape(day_bars, day)
    # EA-20: the order meets the quote standing when the broker has it. The fixture's cheap ask
    # prints 1 s after the decision, so a 1.5 s arrival meets it there and the fill is far from the
    # decision ask, which is what this wiring test needs
    res = R.simulate_day(day, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")], arrival_s=1.5)
    assert res.trades, "the fixture must fill a trade or this proves nothing"
    entry = [e for e in res.entries if e["book"] == "V0" and e["filled"]][0]
    t = res.trades[0]
    fill, ask = entry["fill_price"], entry["ask"]
    assert ask - fill > 1.0, (ask, fill)
    assert t["stop"] == pytest.approx(B.stop_for(B.BOOKS[0], B.paid_price(fill)), abs=1e-9)
    assert abs(B.stop_for(B.BOOKS[0], ask) - t["stop"]) >= 0.01


def test_a_crossed_decision_quote_refuses_the_entry_and_names_the_reason():
    day = "2025-02-02"
    day_bars, history = _entry_day()
    from monday.replay.quote_source import RecordedPath
    tape = {}
    for b in day_bars["SYM00"]:
        i = b["i"]
        ask = b["c"] + 2.0
        # the decision quote is crossed: the bid sits above the ask
        tape.setdefault(("SYM00", day), {})[i] = RecordedPath(sorted([
            (i * 60.0 + 55.0, ask + 0.05, ask, None),
            (i * 60.0 + 3.0, b["c"] - 0.04, b["c"] - 0.02, None)]), None)
    for b in day_bars["QQQ"]:
        tape.setdefault(("QQQ", day), {})[b["i"]] = RecordedPath(
            [(b["i"] * 60.0 + 55.0, b["c"] - 0.01, b["c"], None)], None)
    res = R.simulate_day(day, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert not res.trades
    reasons = [d.get("reason") for d in res.decisions if d["kind"] == "entry_refused"]
    assert "CrossedQuote" in reasons, reasons


def test_a_stale_decision_quote_refuses_the_entry_and_names_the_reason():
    day = "2025-02-02"
    day_bars, history = _entry_day()
    from monday.replay.quote_source import RecordedPath
    tape = {}
    for b in day_bars["SYM00"]:
        i = b["i"]
        ask = b["c"] + 2.0
        # the minute's last quote is 35 s before the boundary: stale by the decision instant
        tape.setdefault(("SYM00", day), {})[i] = RecordedPath(
            [(i * 60.0 + 25.0, ask - 0.02, ask, None)], None)
    for b in day_bars["QQQ"]:
        tape.setdefault(("QQQ", day), {})[b["i"]] = RecordedPath(
            [(b["i"] * 60.0 + 55.0, b["c"] - 0.01, b["c"], None)], None)
    res = R.simulate_day(day, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    assert not res.trades
    reasons = [d.get("reason") for d in res.decisions if d["kind"] == "entry_refused"]
    assert "StaleQuote" in reasons, reasons


def test_the_decision_quote_is_the_last_one_at_or_before_the_close_plus_the_latency():
    """§5's decision reads one quote: the last at or before the candle close plus the declared 2 s.

    Built from the tape alone, with a gap in the fill minute, so it exercises the lookup rather than
    the constant: the quote three seconds before the boundary is the one used, and a quote after the
    decision instant is not.
    """
    from datetime import datetime, timedelta as td
    from monday.replay import quote_source as QS
    day_open = datetime(2025, 2, 2, 9, 30)
    i = 20                                   # the decision is at minute 21's boundary plus 2 s
    at = day_open + td(seconds=(i + 1) * 60.0 + 2.0)
    tape = {("AAA", "2025-02-02"): {
        i: QS.RecordedPath([(i * 60.0 + 40.0, 99.0, 99.50, None),
                            (i * 60.0 + 59.0, 99.5, 100.00, None)], day_open),
        # minute i+1 is a gap on purpose: the lookup must fall back to the minute before
    }}
    src = QS.TapeQuoteSource(tape, "2025-02-02", day_open)
    q = src.snapshot("AAA", at)
    assert q.ask == pytest.approx(100.00)            # the +59 quote, age 3 s
    assert q.spread_pct == pytest.approx((100.00 - 99.5) / 99.75 * 100.0)
    # a quote AFTER the decision instant is not the decision's quote
    tape[("AAA", "2025-02-02")][i + 1] = QS.RecordedPath(
        [(i * 60.0 + 63.0, 50.0, 50.50, None)], day_open)
    src = QS.TapeQuoteSource(tape, "2025-02-02", day_open)
    assert src.snapshot("AAA", at).ask == pytest.approx(100.00)
    # and once it is in force it is the quote that answers
    assert src.snapshot("AAA", day_open + td(seconds=i * 60.0 + 65.0)).ask == pytest.approx(50.50)


def test_every_level_exit_names_how_its_fill_was_priced():
    """The report counts these: open (a gap through the level), bid, level (no usable quote)."""
    from monday.replay import books as BK
    pos = {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None,
           "hwm": 100.0, "shares": 100, "entry_minute": 10, "entry_bar": 10, "risk_ps": 0.65}
    gap = {"i": 11, "o": 98.10, "h": 98.20, "l": 97.90, "c": 98.0}
    out = BK.exit_for_bar(gap, dict(pos), "stop_first", bid=98.15)
    assert out["kind"] == "stop" and out["price"] == 98.10 and out["fill_source"] == "open"
    intrabar = {"i": 11, "o": 99.90, "h": 100.0, "l": 99.20, "c": 99.30}
    out = BK.exit_for_bar(intrabar, dict(pos), "stop_first", bid=99.30)
    assert out["price"] == 99.30 and out["fill_source"] == "bid"
    out = BK.exit_for_bar(intrabar, dict(pos), "stop_first", bid=None)
    assert out["price"] == 99.35 and out["fill_source"] == "level"
    above = {"i": 11, "o": 102.40, "h": 102.60, "l": 102.30, "c": 102.50}
    out = BK.exit_for_bar(above, dict(pos), "stop_first", bid=102.45)
    # EA-23: a gap above the target fills at the target (SPEC v07 §7), and the source says it gapped
    assert out["kind"] == "target" and out["price"] == pos["target"] and \
        out["fill_source"] == "target_gap"
    at = {"i": 11, "o": 101.00, "h": 101.35, "l": 100.90, "c": 101.30}
    out = BK.exit_for_bar(at, dict(pos), "stop_first", bid=101.30)
    assert out["kind"] == "target" and out["price"] == 101.30 and out["fill_source"] == "target"
