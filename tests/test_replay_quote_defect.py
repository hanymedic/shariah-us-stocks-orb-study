"""§7's quote-defect exit class, and the two things the report needs from every trade record.

§7: a defective quote is missing, crossed, stale beyond 5 s, or wider than 0.30%. A's stop and target
are legs at the broker and need no quote; B's candle exits wait for a usable quote for at most three
completed candles or until 15:50 and then sell at market as quote_defect; the daily stop and the
15:50 flatten never wait. Each quote_defect exit is its own class in the report.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as E         # noqa: E402
from monday.replay import quote_source as QS  # noqa: E402
from monday.replay import report as RPT       # noqa: E402


def _runner_pos(entry=100.0):
    """A B position whose first half has left and whose second half is a runner."""
    return {"symbol": "AAA", "entry": entry, "fill_price": entry, "shares": 50.0,
            "entry_slip": 0.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None,
            "hwm": entry, "entry_minute": 10, "entry_bar": 10, "risk_ps": 0.65, "risk": 32.5,
            "meta": {}, "b": {"h1": 50.0, "h2": 50.0, "h1_open": False, "h2_open": True,
                              "runner_stop": entry, "wait": None}}


def _bar(close=99.9, i=20, o=100.6, h=100.8, l=100.2):
    """A candle below EMA9 and VWAP whose low stays above the runner's stop at the entry."""
    return {"i": i, "o": o, "h": h, "l": l, "c": close, "v": 1000}


def test_a_candle_exit_with_a_stale_quote_waits_three_candles_then_sells_as_quote_defect():
    pos = _runner_pos()
    ctx = {"bid": None, "quote_defect": "stale", "policy": "stop_first",
           "ema9": 100.5, "vwap": 100.2, "halted": False}
    # candle 1 and 2: the engine waits and records nothing
    assert B.b_exits_for_bar(_bar(i=20), pos, 20, ctx) == []
    assert B.b_exits_for_bar(_bar(i=21), pos, 21, ctx) == []
    outs = B.b_exits_for_bar(_bar(i=22), pos, 22, ctx)
    assert len(outs) == 1
    assert outs[0]["kind"] == "quote-defect"
    assert outs[0]["defect_of"] == "b_runner_ema9"
    assert outs[0]["defect_reason"] == "stale"
    assert outs[0]["waited_candles"] == 3
    assert outs[0]["shares"] == 50.0


def test_a_halted_minute_does_not_count_toward_the_three_candles():
    pos = _runner_pos()
    ctx = {"bid": None, "quote_defect": "missing", "policy": "stop_first",
           "ema9": 100.5, "vwap": 100.2, "halted": False}
    assert B.b_exits_for_bar(_bar(i=20), pos, 20, ctx) == []          # 1 of 3
    halted = dict(ctx, halted=True)
    assert B.b_exits_for_bar(_bar(i=21), pos, 21, halted) == []       # does not count
    assert pos["b"]["wait"]["candles"] == 1
    assert B.b_exits_for_bar(_bar(i=22), pos, 22, ctx) == []          # 2 of 3
    outs = B.b_exits_for_bar(_bar(i=23), pos, 23, ctx)                # 3 of 3: sells
    assert outs and outs[0]["kind"] == "quote-defect"


def test_a_usable_quote_sells_on_the_candle_that_says_to_leave_and_not_as_quote_defect():
    pos = _runner_pos()
    ctx = {"bid": 99.4, "quote_defect": None, "policy": "stop_first",
           "ema9": 100.5, "vwap": 100.2, "halted": False}
    outs = B.b_exits_for_bar(_bar(i=20), pos, 20, ctx)
    assert len(outs) == 1 and outs[0]["kind"] == "b_runner_ema9"
    assert outs[0]["price"] == pytest.approx(99.4)          # the bid, never the bar's close


def test_a_candle_above_ema9_and_vwap_is_no_exit_at_all():
    pos = _runner_pos()
    ctx = {"bid": 100.4, "quote_defect": None, "policy": "stop_first",
           "ema9": 99.9, "vwap": 99.5, "halted": False}
    assert B.b_exits_for_bar(_bar(close=100.4, o=100.2, h=100.6, l=100.1), pos, 20, ctx) == []


def test_the_runner_stop_at_its_entry_is_the_breakeven_class_not_a_ban():
    pos = _runner_pos()
    ctx = {"bid": 99.0, "quote_defect": None, "policy": "stop_first",
           "ema9": 99.5, "vwap": 99.5, "halted": False}
    outs = B.b_exits_for_bar(_bar(close=99.4, o=100.2, h=100.4, l=99.0), pos, 20, ctx)
    assert outs and outs[0]["kind"] == "breakeven runner"
    assert outs[0]["price"] == pytest.approx(99.0)          # min(bid, entry): never above the level


def test_the_daily_stop_and_the_flatten_never_wait_and_are_classed_quote_defect():
    kind, extra = E._engine_exit_kind("daily-stop", "stale", "close-no-bid")
    assert kind == "quote-defect" and extra["defect_of"] == "daily-stop"
    kind, extra = E._engine_exit_kind("time", "wide", "close-no-bid")
    assert kind == "quote-defect" and extra["defect_of"] == "time"
    kind, extra = E._engine_exit_kind("daily-stop", None, "bid")
    assert kind == "daily-stop" and extra == {}


def test_a_defective_quote_is_missing_crossed_stale_or_wide():
    from datetime import datetime
    at = datetime(2025, 1, 2, 9, 41)
    assert QS.defect(None, at) == "missing"
    assert QS.defect(QS.Quote("A", at, 0.0, 10.0, 10.0), at) == "missing"
    assert QS.defect(QS.Quote("A", at, 10.10, 10.00, 10.05), at) == "crossed"
    assert QS.defect(QS.Quote("A", datetime(2025, 1, 2, 9, 40, 50), 10.0, 10.01, 10.0), at) == "stale"
    # 0.31% wide is defective; 0.29% is not
    assert QS.defect(QS.Quote("A", at, 10.00, 10.031, 10.015), at) == "wide"
    assert QS.defect(QS.Quote("A", at, 10.00, 10.029, 10.015), at) is None


# ---------------------------------------------------------------- the report's exit classes
def _trade(kind, pnl=100.0, risk=100.0, breakeven=False, quote_defect=False, shares=100.0):
    t = {"book": "V0", "symbol": "AAA", "entry": 100.0, "exit": 101.0, "shares": shares,
         "stop": 99.35, "pnl": pnl, "risk": risk, "r": pnl / risk, "kind": kind,
         "offset_over_r": 0.03, "offset_cents": 2.0, "offset_bps": 2.0, "below_33_33": False,
         "breakeven": breakeven, "ambiguous": False, "gross": pnl + 5.0,
         "costs": {"commission": 1.0, "slippage": 4.0}}
    if quote_defect:
        t["quote_defect"] = True
    return t


def test_the_exit_classes_are_counted_against_a_known_fixture_not_merely_present():
    """Three targets, two stops, one breakeven runner, one daily stop, two quote-defect exits."""
    trades = ([_trade("target") for _ in range(3)] + [_trade("stop", pnl=-65.0) for _ in range(2)]
              + [_trade("breakeven runner", pnl=0.0, breakeven=True)]
              + [_trade("daily-stop", pnl=-900.0)]
              + [_trade("quote-defect", pnl=-50.0, quote_defect=True) for _ in range(2)])
    doc = RPT.build([_Res("2025-01-02", trades)], meta={"data_source": "sip"})
    ex = doc["books_summary"]["V0"]["exits"]
    assert ex["real target"]["n"] == 3
    assert ex["real stop"]["n"] == 2
    assert ex["breakeven runner"]["n"] == 1
    assert ex["daily stop"]["n"] == 1
    assert ex["quote defect"]["n"] == 2
    assert ex["B second-half exit"]["n"] == 0
    assert ex["15:50 time exit"]["n"] == 0
    # the result of the quote-defect line is its own, never merged into the averages
    assert ex["quote defect"]["pnl"] == pytest.approx(-100.0)
    assert ex["real stop"]["pnl"] == pytest.approx(-130.0)
    md = RPT.render(doc)
    assert "| V0 | quote defect | 2 |" in md


class _Res:
    def __init__(self, day, trades, entries=()):
        self.day = day
        self.trades = list(trades)
        self.entries = list(entries)
        self.ambiguous = 0
        self.decisions = []
        self.deployment = {}


def test_every_trade_carries_its_entry_the_rounded_stop_and_the_quantity():
    """Item 15f is computed from the log afterwards: it needs these three on every record."""
    from monday.replay import synth
    day = "2025-03-24"
    day_bars = synth.make_day(seed=5, symbols=1)
    history = synth.make_history(days=20, symbols=1)
    res = E.simulate_day(day, day_bars, history, qqq=day_bars["QQQ"],
                         tape=synth.tape_for(day_bars, day),
                         books=[B.BookSpec("V0"), B.B_ACCOUNT], fill_model="ask")
    assert res.trades, "the day must produce trades for this check to mean anything"
    for t in res.trades:
        assert t["entry"] > 0
        assert t["shares"] > 0
        assert t["stop"] > 0
        # the stop is a placeable price: the shared half-up rounding put it on a cent
        assert abs(round(t["stop"] * 100.0) - t["stop"] * 100.0) < 1e-6
        assert t["stop"] < t["entry"]


def test_a_stop_with_no_usable_quote_fills_at_the_level_and_a_gap_fills_at_the_open():
    """§7: a leg at the broker needs no quote. Never the bar's close, never a last valid bid."""
    pos = {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None,
           "hwm": 100.0}
    # the bar trades through the stop; the quote is defective, so the fill is the level
    bar = {"i": 20, "o": 100.2, "h": 100.3, "l": 99.0, "c": 99.1, "v": 1000}
    out = B.exit_for_bar(bar, pos, "stop_first", bid=None, quote_defect=True)
    assert out["kind"] == "stop" and out["price"] == pytest.approx(99.35)
    assert out["priced_without_quote"] is True
    # a gap through the level fills at the open, defective quote or not
    gap = {"i": 21, "o": 98.0, "h": 98.4, "l": 97.5, "c": 98.2, "v": 1000}
    out = B.exit_for_bar(gap, pos, "stop_first", bid=98.1, quote_defect=True)
    assert out["price"] == pytest.approx(98.0)
    # a usable bid below the level is the fill, and it is not marked as an assumption
    ok = {"i": 22, "o": 100.2, "h": 100.3, "l": 99.0, "c": 99.1, "v": 1000}
    out = B.exit_for_bar(ok, pos, "stop_first", bid=99.28, quote_defect=False)
    assert out["price"] == pytest.approx(99.28) and not out["priced_without_quote"]


def test_costs_are_charged_on_both_sides_of_every_execution():
    """§6: commission $0.005 a share and slippage 0.02% of notional, entry and exit."""
    acct = B.BookAccount(B.BookSpec("V0"))
    shares = 100
    acct.open("AAA", 100.0, shares, 99.35, 101.30, 10, meta={}, bar=10)
    entry_commission = B.COMMISSION_PER_SHARE * shares
    entry_slippage = 100.0 * shares * (B.SLIP_BPS / 1e4)
    # the entry paid the notional plus both cost lines, not just the notional
    assert acct.cash == pytest.approx(100000.0 - 100.0 * shares - entry_commission - entry_slippage)
    trade = acct.close("AAA", 101.0, 20, "target")
    assert trade["costs"]["commission"] == pytest.approx(2 * entry_commission)
    assert trade["costs"]["slippage"] == pytest.approx(
        entry_slippage + 101.0 * shares * (B.SLIP_BPS / 1e4))
    assert trade["gross"] == pytest.approx((101.0 - 100.0) * shares)
    assert trade["pnl"] == pytest.approx(trade["gross"] - trade["costs"]["commission"]
                                         - trade["costs"]["slippage"])
    # slippage is a cost line: it never moves the execution price
    assert trade["exit"] == pytest.approx(101.0) and trade["entry"] == pytest.approx(100.0)


def _run_with_last(last_value):
    """One day, with every tape row's `last` set to `last_value`."""
    from monday.replay import synth
    day = "2025-03-24"
    day_bars = synth.make_day(seed=5, symbols=2)
    hist = synth.make_history(days=20, symbols=2)
    tape = synth.tape_for(day_bars, day)
    for per in tape.values():
        for m, path in list(per.items()):
            per[m] = QS.RecordedPath([(e[0], e[1], e[2], last_value) for e in path.events], None)
    res = E.simulate_day(day, day_bars, hist, tape=tape, qqq=day_bars.get("QQQ"),
                         books=[B.BookSpec("V0"), B.B_ACCOUNT])
    return res


def test_no_decision_reads_the_tapes_last_trade_field():
    """CL-3: a stop triggers on a trade print, and a minute's high and low ARE its highest and lowest
    trade, so the triggers read the bar. The tape's `last` is carried for the record only.

    The proof: a tape with last = None and a tape with last = garbage produce identical results.
    """
    null = _run_with_last(None)
    junk = _run_with_last(99999.0)
    key = lambda t: (t["book"], t["symbol"], t["entry_minute"], t["exit_minute"], t["kind"],
                     round(t["pnl"], 6), t["shares"])
    assert [key(t) for t in null.trades] == [key(t) for t in junk.trades]
    assert [e["symbol"] for e in null.entries] == [e["symbol"] for e in junk.entries]
    assert null.decisions == junk.decisions
    assert null.entries or null.decisions
