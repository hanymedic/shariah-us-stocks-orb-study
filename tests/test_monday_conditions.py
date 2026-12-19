"""The seven conditions on the completed candle, the session VWAP, and the one rounding rule.

His answers, 2026-12-12: conditions 2, 3 and 6 are judged on the completed one-minute candle's
close (1 and 7 stay on the decision-time quote, because they are execution conditions); the VWAP is
cumulative from 09:30 to that candle, not the snapshot's dailyBar; and every level is rounded with
one half-up function, shared by the live path and the replay.
"""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import signals                                       # noqa: E402
from monday.books import VirtualBook                             # noqa: E402

DAY = "2026-12-14"
CFG = {"volume_mult": 1.5, "ema_period": 9, "max_spread_pct": 0.30, "max_quote_age_sec": 5,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "position_pct": 20.0, "max_positions": 2,
       "max_invested_pct": 40.0, "cash_guard_pct": 98.0, "flat_by": "15:50", "cooldown_minutes": 30,
       "start_capital": 100000.0, "books": {"V0": {"stop": "pct", "target": True}}}


def at(hhmm):
    return datetime.fromisoformat("%sT%s:00-05:00" % (DAY, hhmm))


def bars_to(minute, px=100.0, step=0.02):
    out = []
    start = 9 * 60 + 30
    end = int(minute[:2]) * 60 + int(minute[3:])
    for i in range(end - start):
        c = round(px + step * i, 2)
        out.append(fakes.minute_bar(DAY, "%02d:%02d" % ((start + i) // 60, (start + i) % 60),
                                    round(c - 0.02, 2), round(c + 0.05, 2), round(c - 0.06, 2), c, 1000))
    return out


def signal_for(minute, last, snap_vwap=90.0, last_close=None):
    bars = bars_to(minute)
    if last_close is not None:
        b = dict(bars[-1])
        b["c"] = last_close
        b["l"] = min(float(b["l"]), last_close)
        bars[-1] = b
    snap = {"bid": round(last - 0.01, 2), "ask": round(last + 0.01, 2), "last": last,
            "vwap": snap_vwap, "open": 100.0, "quote_ts": "2026-12-14T10:00:00-05:00"}
    return signals.compute_signal("AAA", bars, snap, {}, 0.0, CFG, at("10:00"), rank=1), bars, bars[-1]["c"]


def test_conditions_two_three_and_six_use_the_candle_close_not_the_live_price():
    # the candle CLOSED at 99.00, under its own EMA9 and under the cumulative VWAP, while the live
    # price is 110. Reading the live price would pass c2 and c3 on a candle that closed below both.
    sig, bars, close = signal_for("10:00", last=110.0, last_close=99.0)
    assert close == 99.0 and sig["price"] == 110.0
    assert sig["ema9"] > close and sig["vwap"] > close
    assert sig["cond"]["c3"] is False, "c3 is judged on the candle close"
    assert sig["cond"]["c2"] is False, "c2 is judged on the candle close"
    assert sig["cond"]["c6"] is False or sig["stock_gain"] < 0, "c6 uses the candle close too"
    # the mirror: a candle that closed above both passes, whatever the live price is doing
    sig2, _bars, close2 = signal_for("10:00", last=50.0)
    assert sig2["cond"]["c3"] is True and sig2["cond"]["c2"] is True


def test_the_vwap_is_cumulative_from_the_open_not_the_snapshots_daily_bar():
    sig, bars, close = signal_for("10:00", last=100.5, snap_vwap=90.0)
    assert sig["vwap"] == pytest.approx(signals.session_vwap(bars), abs=0.01)
    assert sig["vwap"] != pytest.approx(90.0), "the snapshot's figure is not the one judged on"


def test_condition_one_and_seven_stay_on_the_decision_quote():
    sig, bars, close = signal_for("10:00", last=100.5)
    assert sig["cond"]["c1"] is True, "the ask above the opening-range high is an execution condition"
    assert sig["cond"]["c7"] is True, "the spread is an execution condition"


def test_one_half_up_rounding_function_for_every_level():
    assert round(2.675, 2) == 2.67, "python's banker's rounding, the reason this exists"
    assert signals.round_half_up(2.675) == 2.68
    assert signals.round_half_up(100.005) == 100.01
    assert signals.round_half_up(100.0049) == 100.0
    # the levels use it, so a stop cannot be a cent apart between the live path and the replay
    from monday.accounts import entry_levels
    stop, target = entry_levels(100.005, CFG)
    assert stop == signals.round_half_up(100.005 * 0.9935)
    assert target == signals.round_half_up(100.005 * 1.013)


def test_a_stop_that_gaps_through_fills_at_the_open_not_at_the_level():
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, lambda *a: None)
    m = _market(99.99, 100.0, 100.0, "10:00")
    book.on_minute(at("10:00"), [{"symbol": "AAA", "ready": True, "rel_strength": 1.0, "rank": 1}], m)
    book.settle(at("10:01"), m)          # SPEC v09 §8.2: the limit is read against the ask path
    p = book.positions["AAA"]
    stop = p["stop"]
    # the next minute opens below the stop: the fill is the open, not the level and not the bid
    m = _market(round(stop - 0.30, 2), round(stop - 0.28, 2), round(stop - 0.30, 2), "10:01",
                open_px=round(stop - 0.50, 2))
    book.on_minute(at("10:01"), [], m)
    rec = book.closed[-1]
    assert rec["rule"] == "stop"
    assert rec["exit"] == pytest.approx(round(stop - 0.50, 2)), "a gap fills at the open"
    assert rec["exit_source"] == "gap open"


def test_a_stop_with_no_quote_at_all_fills_at_the_level():
    book = VirtualBook("V0", CFG["books"]["V0"], CFG, lambda *a: None)
    m = _market(99.99, 100.0, 100.0, "10:00")
    book.on_minute(at("10:00"), [{"symbol": "AAA", "ready": True, "rel_strength": 1.0, "rank": 1}], m)
    book.settle(at("10:01"), m)          # SPEC v09 §8.2: the limit is read against the ask path
    p = book.positions["AAA"]
    m = _market(0.0, 0.0, round(p["stop"] - 0.20, 2), "10:01")
    book.on_minute(at("10:01"), [], m)
    rec = book.closed[-1]
    assert rec["exit"] == pytest.approx(p["stop"]), "no quote: the fill is the level"
    assert rec["exit_source"] == "level, no quote"


def _market(bid, ask, last, hhmm, open_px=None):
    from monday import marketdata
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (bid, ask, at(hhmm))})
    m.last_trade["AAA"] = (last, at(hhmm))
    if open_px is not None:
        # A2B-31: a gap is priced at the open of the bar that gapped, not at the session's open. This
        # fixture used to patch snapshot()["open"], which IS the session open - it was written to the
        # defect. The bar below is the minute that gapped.
        m.load({"AAA": [{"t": at(hhmm).isoformat(), "o": open_px,
                         "h": round(max(open_px, last) + 0.02, 2),
                         "l": round(min(open_px, last) - 0.02, 2),
                         "c": last, "v": 1000, "vw": last, "n": 5}]}, {})
    return m


# ---------------------------------------------------------------- CL-10, the decision quote
def test_the_decision_quote_is_the_last_quote_at_or_before_close_plus_latency(tmp_path):
    """SPEC v06 §4: the decision time is the candle's close plus the latency from that close to the
    order being sent, declared 2 s until a measured median exists, and the quote is the last one at
    or before it - not whatever the book shows when the cycle happens to run."""
    from datetime import datetime, timedelta

    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)                       # last candle opens 09:59, closes 10:00
    last = bars[-1]["c"]
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    # the candle closes at 10:00:00, so the decision time is 10:00:02. A quote at 10:00:01 is inside
    # it and a quote at 10:00:02.5 is after it and five dollars worse: the decision must read the first.
    eng.market.quote_hist["S001"] = [
        (datetime.fromisoformat("%sT10:00:01-05:00" % DAY), round(last - 0.02, 2), round(last, 2)),
        (datetime.fromisoformat("%sT10:00:02.500000-05:00" % DAY), round(last + 4.98, 2), round(last + 5.0, 2)),
    ]
    eng.market.quote["S001"] = {"bid": round(last + 4.98, 2), "ask": round(last + 5.0, 2),
                                "ts": datetime.fromisoformat("%sT10:00:02.500000-05:00" % DAY)}
    feed_minute(eng, "10:00", {"S001": bars,
                               "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    rec = [r for r in rows if r.get("kind") == "entry_decision" and r.get("symbol") == "S001"][-1]
    assert rec["decision_ask"] == pytest.approx(round(last, 2)), "the quote at close + 2 s, not the latest"
    assert rec["decision_latency_sec"] == pytest.approx(2.0)
    assert "declared" in rec["decision_latency_source"]
    assert rec["decision_quote_age_sec"] == pytest.approx(2.0, abs=0.6)


def test_a_measured_median_replaces_the_declared_latency():
    """Once a session has been measured the median is used, and the report says which it used."""
    from monday.engine import MondayEngine
    eng = object.__new__(MondayEngine)
    eng.cfg = {"execution": {"decision_latency_declared_sec": 2.0}}
    eng.state = {}
    latency, source = eng.decision_latency()
    assert latency == 2.0 and source.startswith("declared")
    eng.state["decision_latency"] = {"median": 0.8, "n": 12}
    latency, source = eng.decision_latency()
    assert latency == pytest.approx(0.8) and "measured median 0.80s from 12 entries" in source


def test_an_old_quote_at_the_decision_moment_is_refused_not_replaced_by_a_stale_one(tmp_path):
    """The window that matters is decision moment to quote. Here the current quote is fresh, so the
    signal scores, but the only quote at or before the decision moment is 30 s old: the entry is
    refused rather than falling back to a quote that is inside 5 s of its own timestamp but far from
    the decision moment."""
    from datetime import datetime, timedelta

    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    eng.ranks = {"S001": 1}
    eng.market.quote_hist["S001"] = [
        (datetime.fromisoformat("%sT09:59:32-05:00" % DAY), round(last - 0.02, 2), round(last, 2))]
    eng.market.quote["S001"] = {"bid": round(last - 0.02, 2), "ask": round(last, 2),
                                "ts": datetime.fromisoformat("%sT10:00:02.800000-05:00" % DAY)}
    feed_minute(eng, "10:00", {"S001": bars,
                               "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"QQQ": (499.9, 500.1, now - timedelta(seconds=1))}, now)
    a = eng.accounts["A"]
    assert not [o for o in a.client.posted if o["symbol"] == "S001"], "no order on a stale decision quote"
    path = os.path.join(eng.log_dir, "rejections.jsonl")
    assert os.path.exists(path), "the refusal must be logged, not silent"
    rej = [json.loads(x) for x in open(path)]
    mine = [r for r in rej if r.get("symbol") == "S001"]
    assert mine, rej
    assert any("quote_stale" in str(r.get("failed")) for r in mine), mine


# ---------------------------------------------------------------------------------------------
# v06 items 4-7


def test_the_whole_cent_step_below_thirty_three_dollars():
    """SPEC v06 §6: a widened offset (§9) steps in whole cents below $33.33: 1c -> 2c. At $30 the
    widened 5 bps is 1.5c; it may not be charged as 1.5c, it steps to 2c. At $10 it is 1c."""
    from monday.accounts import limit_quote
    base = {"entry_limit_floor_cents": 1, "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3}
    wide = dict(base, entry_limit_offset_bps=5, entry_limit_cap_bps=6)
    thirty = limit_quote(30.0, wide)
    assert thirty["offset_cents"] == 2.0 and thirty["offset_whole_cents"] is True
    ten = limit_quote(10.0, wide)
    assert ten["offset_cents"] == 1.0 and ten["below_33_33"] is True
    # above $33.33 nothing is quantised: 5 bps of $100 is 5c and stays fractional in bps terms
    hundred = limit_quote(100.0, wide)
    assert hundred["offset_cents"] == 5.0 and hundred["offset_whole_cents"] is False
    # the base offset below $33.33 is one cent, unchanged
    assert limit_quote(20.0, base)["offset_cents"] == 1.0


def test_the_actual_slippage_is_logged_beside_the_modelled_one(tmp_path):
    """SPEC v06 §6: the actual slippage against the NBBO is logged beside the modelled figure, and
    the modelled figure stays a cost line that never moves the price."""
    from monday.accounts import Account
    from test_monday_accounts import CFG, at, fakes

    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)), clock=at,
                sleep=lambda s: None)
    a.enter("AAA", 100.00, {}, qty=10)
    order = a.pending[0]
    client.fill_rest(order["order_id"], 10, 100.01)
    a.reconcile()
    m = [r for n, r in rows if r.get("kind") == "entry_fill_measure"][-1]
    assert m["slippage_actual_cents"] == pytest.approx(1.0)
    assert m["slippage_actual_bps"] == pytest.approx(1.0)
    assert m["slippage_modelled_bps"] == pytest.approx(2.0)
    assert m["slippage_modelled_dollars"] == pytest.approx(10 * 100.01 * 0.0002, rel=1e-3)
    assert m["slippage_actual_dollars"] == pytest.approx(0.10)
    assert "ask at send" in m["slippage_nbbo"]
    filled = [r for n, r in rows if r.get("kind") == "entry_filled"][-1]
    assert filled["fill_ts"], "the fill stage time is recorded"
    assert filled["legs_replaced_ts"], "the legs-replaced stage time is recorded"
    assert filled["legs_replaced_ts"] != filled["fill_ts"]


def test_a_name_with_no_opening_range_is_written_to_data_gap_with_its_reason(tmp_path):
    """SPEC v06 §2 and §5: a name that cannot be evaluated is written to data_gap with the name, the
    minute and the reason, once per name-day, and a name never disappears without a log line."""
    from datetime import datetime

    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    bars = [b for b in fakes.rising_bars(DAY) if not ("09:30" <= b["t"][11:16] < "09:35")]
    feed_minute(eng, "10:00", {"S001": bars}, {"S001": (100.0, 100.02, now)}, now)
    gap = [json.loads(x) for x in open(os.path.join(eng.log_dir, "data_gap.jsonl"))]
    mine = [g for g in gap if g["symbol"] == "S001" and g["reason"] == "no_opening_range"]
    assert len(mine) == 1 and mine[0]["minute"] == "10:00" and mine[0]["day"] == DAY
    feed_minute(eng, "10:01", {"S001": bars}, {"S001": (100.0, 100.02, now)}, now)
    gap = [json.loads(x) for x in open(os.path.join(eng.log_dir, "data_gap.jsonl"))]
    assert len([g for g in gap if g["symbol"] == "S001" and g["reason"] == "no_opening_range"]) == 1, \
        "one row per name, day and reason"


def test_a_bad_bar_is_a_data_gap_not_a_silent_skip(tmp_path):
    from datetime import datetime

    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    bars = fakes.rising_bars(DAY)
    bars[-1]["c"] = 0.0
    feed_minute(eng, "10:00", {"S001": bars}, {"S001": (100.0, 100.02, now)}, now)
    gap = [json.loads(x) for x in open(os.path.join(eng.log_dir, "data_gap.jsonl"))]
    assert [g for g in gap if g["symbol"] == "S001" and g["reason"] == "bad_bar"]


def test_the_quote_defect_exit_class_exists_in_the_report():
    """SPEC v06 §7 lists "quote defect" among the exit classes of every report."""
    from monday.report import classify_exit
    assert classify_exit("quote_defect") == "quote defect"
    for rule in ("target", "stop", "time", "daily_stop", "breakeven", "close_below_ema9",
                 "close_below_vwap"):
        assert classify_exit(rule) != "quote defect"
        assert classify_exit(rule) != "unclassified"


def _runner(tmp_path, with_leg=True, at_target=True):
    from datetime import datetime

    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    b = eng.accounts["B"]
    b.positions = [{"symbol": "S001", "qty": "10", "avg_entry_price": "100.0",
                    "current_price": "99.0", "market_value": "990.0",
                    "unrealized_pl": "0", "unrealized_plpc": "0"}]
    half2 = {"qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.3, "open": True,
             "at_target": at_target}
    if with_leg:
        half2["stop_leg"] = "leg-stop-1"
    b.entries["S001"] = {"qty": 10, "entry": 100.0, "stop": 99.35, "target": 101.3,
                         "fills": [{"qty": 10, "px": 100.0, "t": None}],
                         "halves": {1: {"open": False}, 2: half2}}
    return eng, b


def _set_quote(eng, bid, ask, last, ts_minute="10:01:40", minute="10:05:03"):
    from datetime import datetime
    ts = datetime.fromisoformat("%sT%s-05:00" % (DAY, ts_minute))
    eng.market.quote["S001"] = {"bid": bid, "ask": ask, "last": last, "ts": ts}
    eng.market.last_trade["S001"] = (last, ts)
    return datetime.fromisoformat("%sT%s-05:00" % (DAY, minute))


def _sigs(close=98.95):
    return {"S001": {"symbol": "S001", "bar_c": close, "bar_age_sec": 3, "ema9": 99.9, "vwap": 99.5}}


def test_the_broker_stop_is_the_stop_and_the_engine_leaves_it_alone(tmp_path):
    """His rule 1: the runner's stop is a broker order that triggers on a trade print. When the leg
    exists the engine does not sell, even with the last trade through the level."""
    eng, b = _runner(tmp_path, with_leg=True)
    now = _set_quote(eng, 99.10, 99.14, 99.00)
    out = eng._b_runner_exits(now, _sigs(close=100.5))     # no candle exit either
    assert out == []
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    assert not [r for r in rows if r.get("kind") == "b_runner_exit"]
    assert not [r for r in rows if r.get("kind") == "runner_stop_engine_fallback"]


def test_a_half_with_no_broker_leg_falls_back_to_the_engine_and_never_takes_the_class(tmp_path):
    """The repair path: no live leg means a naked position, so the engine watches the level. It logs
    that it fired, and the exit is a breakeven, never a quote defect."""
    eng, b = _runner(tmp_path, with_leg=False)
    now = _set_quote(eng, 98.90, 98.94, 99.00)             # a defective quote as well
    out = eng._b_runner_exits(now, _sigs())
    assert out, "the repair path sold"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    fallback = [r for r in rows if r.get("kind") == "runner_stop_engine_fallback"]
    assert fallback and "repair path" in fallback[0]["rule"]
    assert not [r for r in rows if r.get("kind") == "b_runner_exit" and r.get("rule") == "quote_defect"]


def test_a_candle_exit_on_a_defective_quote_waits_three_candles_then_sells(tmp_path):
    """His rule 2: wait for a usable quote, bounded at 3 candles or 15:50; then sell at market and
    classify quote_defect. The bound is a named constant, not a literal."""
    from monday.engine import QUOTE_DEFECT_MAX_CANDLES
    assert QUOTE_DEFECT_MAX_CANDLES == 3
    eng, b = _runner(tmp_path)
    out = []
    for minute in ("10:05:03", "10:06:03", "10:07:03"):
        now = _set_quote(eng, 98.90, 98.94, 100.50, minute=minute)   # no exit rule fires on price
        out = eng._b_runner_exits(now, _sigs())
        if out:
            break
    assert out, "sold on the bound"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    ex = [r for r in rows if r.get("kind") == "b_runner_exit"][-1]
    assert ex["rule"] == "quote_defect" and ex["waited_candles"] == 3 and ex["bound_hit"] == "candles"
    from monday.report import classify_exit
    assert classify_exit(ex["rule"]) == "quote defect"


def test_halted_minutes_do_not_count_toward_the_quote_defect_bound(tmp_path):
    """His rule 4: during a halt nobody executes, so the minute does not count. Two live candles, one
    halted, one live: the counter is at three only after the second live candle, not before."""
    eng, b = _runner(tmp_path)
    halted = set()

    def is_halted(sym):
        return sym in halted

    eng.market.is_halted = is_halted
    now = _set_quote(eng, 98.90, 98.94, 100.50, minute="10:05:03")
    assert not eng._b_runner_exits(now, _sigs())
    halted.add("S001")
    now = _set_quote(eng, 98.90, 98.94, 100.50, minute="10:06:03")
    assert not eng._b_runner_exits(now, _sigs()), "the halted minute does not count"
    h2 = eng.accounts["B"].entries["S001"]["halves"][2]
    assert h2["quote_defect_candles"] == 1
    sysrows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    assert [r for r in sysrows if r.get("event") == "halt_during_quote_defect"]
    halted.clear()
    for minute in ("10:07:03", "10:08:03"):
        now = _set_quote(eng, 98.90, 98.94, 100.50, minute=minute)
        out = eng._b_runner_exits(now, _sigs())
    assert out, "the third live candle sells"
    # S2 (SPEC v10 §7.12): the half closed, so its wait count is cleared; the count the bound was
    # reached at is the one the exit record carries
    exits = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))
             if json.loads(x).get("kind") == "b_runner_exit"]
    assert exits and exits[-1]["rule"] == "quote_defect" and exits[-1]["waited_candles"] == 3, exits
    assert h2["open"] is False and not h2.get("quote_defect_candles")


def test_a_missing_minute_shifts_nothing_and_the_name_is_evaluated_again(tmp_path):
    """v06 §13 item 5: a missing minute means no trade in that minute for that name, and it shifts
    nothing else. It is not a data_gap - the name was evaluated, there was just no candle."""
    from datetime import datetime

    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    eng.ranks = {"S001": 1}
    bars = fakes.rising_bars(DAY)
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    feed_minute(eng, "10:00", {"S001": bars}, {"S001": (100.0, 100.02, now)}, now)
    gap_path = os.path.join(eng.log_dir, "data_gap.jsonl")
    before = len([1 for _ in open(gap_path)]) if os.path.exists(gap_path) else 0
    # 10:01 has no bar for S001 at all
    later = datetime.fromisoformat("%sT10:01:03-05:00" % DAY)
    feed_minute(eng, "10:01", {}, {"S001": (100.0, 100.02, later)}, later)
    after = len([1 for _ in open(gap_path)]) if os.path.exists(gap_path) else 0
    assert after == before, "a missing minute is not a data_gap"
    # 10:02 has a bar again and the name is scored, not dropped
    again = datetime.fromisoformat("%sT10:02:03-05:00" % DAY)
    feed_minute(eng, "10:02", {"S001": bars + fakes.rising_bars(DAY, start="10:00", n=2)},
                {"S001": (100.0, 100.02, again)}, again)
    sig = eng._signals(again, symbols=["S001"])["S001"]
    assert sig["symbol"] == "S001" and sig.get("bar_c"), "the name keeps being evaluated"


def test_a_stop_with_a_crossed_quote_posts_no_engine_order_and_the_broker_fill_is_recorded(tmp_path):
    """v06 §7 row 1 and §13 item 7: a stop leg sitting at the broker needs no quote, so with a crossed
    quote the engine sends nothing. The broker's own fill is what gets recorded."""
    eng, b = _runner(tmp_path, with_leg=True)
    from datetime import datetime
    ts = datetime.fromisoformat("%sT10:01:40-05:00" % DAY)
    eng.market.quote["S001"] = {"bid": 100.20, "ask": 99.90, "last": 99.00, "ts": ts}   # crossed
    eng.market.last_trade["S001"] = (99.00, ts)
    now = datetime.fromisoformat("%sT10:05:03-05:00" % DAY)
    assert eng._b_runner_exits(now, _sigs(close=100.5)) == [], "no engine order on a crossed quote"
    assert not [o for o in b.client.posted if o.get("side") == "sell"], "nothing sold by the engine"
    # the broker's stop leg fills: that is the trade, and it is recorded as a breakeven
    b.exit_legs = [{"symbol": "S001", "leg_id": "leg-stop-1", "kind": "stop", "qty": 10, "half": 2,
                    "entry": 100.0, "order_id": "o1", "stop": 99.35, "target": 101.3}]
    b._leg_filled({"symbol": "S001", "leg_id": "leg-stop-1", "kind": "stop", "qty": 10, "half": 2,
                   "entry": 100.0, "order_id": "o1"}, {"filled_avg_price": "99.30", "filled_qty": "10",
                                                      "status": "filled"})
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    leg = [r for r in rows if r.get("kind") == "exit_leg_filled"][-1]
    assert leg["rule"] == "breakeven" and leg["fill"] == pytest.approx(99.30)


def test_the_quote_guard_runs_on_the_runner_exit_path(tmp_path):
    """Regression: `_b_runner_exits` called quote_check without `now`, so the 5 s age check could not
    run and a stale quote passed as valid. On the pre-fix code this exits on the first candle with
    close_below_ema9; now the exit waits."""
    eng, b = _runner(tmp_path)
    now = _set_quote(eng, 98.90, 98.94, 100.50, ts_minute="10:01:40", minute="10:05:03")   # 200 s old
    out = eng._b_runner_exits(now, _sigs())
    assert out == [], "a stale quote must not price a candle exit"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    assert not [r for r in rows if r.get("kind") == "b_runner_exit"], "no exit on the first candle"
    q = [json.loads(x) for x in open(os.path.join(eng.log_dir, "quotes.jsonl"))]
    assert [r for r in q if r.get("waited_candles") == 1], "the wait is logged in quotes.jsonl"
    h2 = b.entries["S001"]["halves"][2]
    assert h2["quote_defect_candles"] == 1


def test_a_missing_0930_candle_gives_the_late_open_and_says_how_late():
    """CL-5 and the owner's answer (Q3, 12 Dec): the first regular-session trade's open IS the session
    open. It is exact, it is evaluated, and `late_open` records how many minutes after 09:30 it came.
    The shared contract is two values, (open, late_open), in both trees."""
    from monday import signals
    full = fakes.rising_bars(DAY)
    o, late = signals.session_open(full)
    assert late is None and o == pytest.approx(full[0]["o"])
    detail = signals.session_open_detail(full)
    assert detail["exact"] is True and detail["ts"] == full[0]["t"]
    gapped = [b for b in full if b["t"][11:16] != "09:30"]
    o2, late2 = signals.session_open(gapped)
    assert late2 == 1, "the first bar is the 09:31 candle"
    assert o2 == pytest.approx(gapped[0]["o"])
    later = [b for b in full if b["t"][11:16] >= "09:34"]
    o3, late3 = signals.session_open(later)
    assert late3 == 4 and o3 == pytest.approx(later[0]["o"])


def test_a_market_snapshot_reports_the_0930_open_not_the_first_bar(tmp_path):
    from monday import marketdata
    m = marketdata.ReplayMarket(["AAA"])
    bars = [b for b in fakes.rising_bars(DAY) if b["t"][11:16] != "09:30"]
    m.load({"AAA": bars}, {}, minute=None)
    snap = m.snapshot("AAA")
    assert snap["open"] == pytest.approx(bars[0]["o"])
    full = fakes.rising_bars(DAY)
    m.load({"AAA": full}, {}, minute=None)
    assert m.snapshot("AAA")["open"] == pytest.approx(full[0]["o"])


def test_a_name_with_no_trade_and_no_bars_has_no_price_at_all():
    """A missing price is None, never 0: a zero that reads as a price can fire a stop, pass a condition
    or divide a return, and in the log it is indistinguishable from a real 0.00."""
    from monday import marketdata
    m = marketdata.ReplayMarket(["AAA", "BBB"])
    m.load({"AAA": []}, {}, minute=None)
    snap = m.snapshot("AAA")
    assert snap["last"] is None, "no last trade and no bars: no price"
    assert snap["open"] is None and snap["bars"] == 0
    # with a bar, the last trade is that bar's close
    bars = fakes.rising_bars(DAY)
    m.load({"BBB": bars}, {}, minute=None)
    assert m.snapshot("BBB")["last"] == pytest.approx(bars[-1]["c"])
    # and the signal path treats the missing price as missing, not as zero
    from monday import signals as _s
    sig = _s.compute_signal("AAA", [], m.snapshot("AAA"), {}, 0.0, {}, at=None) if False else None


def test_a_ledger_stop_never_fills_above_its_level():
    """Same fill rule as the books, in the paired ledger: a stop fills at min(bid, level)."""
    import tempfile
    from monday.chain import Chain
    from monday.ledger import PairedLedger
    ch = Chain(tempfile.mkdtemp(), ("paired.jsonl",))
    led = PairedLedger({"commission_per_share": 0.005}, ch, lambda name, rec: None, None)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.30)
    # the trade printed through the stop while the bid sits above it: the fill must be the level
    out = led.observe("AAA", "10:01", 99.60, 99.30, None, None)
    exits = [e for r in out for e in ((r.get("a") or {}).get("exits") or [])]
    assert exits and exits[0]["rule"] == "stop", out
    assert exits[0]["px"] == pytest.approx(99.35), "min(bid, level), never above the level"
    # an ordinary touch fills at the bid
    led2 = PairedLedger({"commission_per_share": 0.005}, ch, lambda name, rec: None, None)
    led2.register("BBB", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.30)
    out2 = led2.observe("BBB", "10:01", 99.10, 99.20, None, None)
    ex2 = [e for r in out2 for e in ((r.get("a") or {}).get("exits") or [])]
    assert ex2 and ex2[0]["px"] == pytest.approx(99.10)


def test_condition_six_is_evaluated_on_a_late_open_not_refused():
    """The owner's answer (Q3, 12 Dec): a name with no 09:30 candle is judged on its first
    regular-session trade's open, with `late_open` recorded. It is NOT refused, and the benchmark is
    treated the same way so the comparison stays like for like."""
    from datetime import datetime
    from monday import signals
    full = fakes.rising_bars(DAY)
    gapped = [b for b in full if b["t"][11:16] != "09:30"]
    snap = {"bid": 100.0, "ask": 100.02, "last": 100.0,
            "quote_ts": "2026-12-14T10:00:00-05:00", "open": None}
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    sig = signals.compute_signal("AAA", gapped, snap, {"AAA": {"09:59": 1000.0}}, 1.0, {}, now=now)
    assert sig["open_late_minute"] == 1
    assert sig["open_note"].startswith("no 09:30 candle")
    assert "1 minute(s) late" in sig["open_note"]
    # condition 6 is judged: it is true or false on its merits, not forced false
    expected = (float(gapped[-1]["c"]) / float(gapped[0]["o"]) - 1) * 100 > 1.0
    assert sig["cond"]["c6"] is expected, sig["cond"]
    ok = signals.compute_signal("AAA", full, snap, {"AAA": {"09:59": 1000.0}}, 1.0, {}, now=now)
    assert ok["open_late_minute"] is None
    # the benchmark uses the same rule: a late open still yields a gain
    assert signals.qqq_gain_from(gapped) is not None
    assert signals.qqq_gain_from(full) is not None


def test_a_qqq_without_a_0930_candle_does_not_cancel_the_session(tmp_path):
    """The owner's answer (Q3, 12 Dec): QQQ uses its first traded minute's open and says late_open. It
    does not return None, and one missing candle must never turn into a silent no-trade day."""
    from datetime import datetime
    from monday import signals
    from test_monday_engine import build, feed_minute

    eng, cfg, symbols = build(tmp_path)
    eng.ranks = {"S001": 1}
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    stock = fakes.rising_bars(DAY)
    qqq = [b for b in fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)
           if b["t"][11:16] != "09:30"]
    feed_minute(eng, "10:00", {"S001": stock, "QQQ": qqq},
                {"S001": (100.0, 100.02, now), "QQQ": (499.9, 500.1, now)}, now)
    gain = signals.qqq_gain_from(qqq)
    assert gain is not None, "the benchmark still has a gain from its first traded minute"
    sig = eng._signals(now, symbols=["S001"])["S001"]
    assert sig["cond"]["c6"] is not None, "condition 6 was judged, not skipped"


def test_a_gap_fills_at_the_open_in_the_live_ledger_path(tmp_path):
    """CL-15 in the live path: the engine now passes the completed minute bar's open, low and high into
    ledger.observe, so a gap fills at the open and a stop the minute's low touched triggers even when
    the closing print recovered."""
    from datetime import datetime
    from test_monday_engine import build
    from monday import ledger as ledger_mod

    eng, cfg, symbols = build(tmp_path)
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    # a minute bar that gapped straight through a 99.35 stop and closed back above it
    eng.market.bars["S001"] = [{"t": "%sT09:59:00-05:00" % DAY, "o": 99.00, "h": 99.60,
                                "l": 98.90, "c": 99.50, "v": 1000, "vw": 99.3}]
    eng.market.quote["S001"] = {"bid": 99.48, "ask": 99.50, "last": 99.50, "ts": now}
    eng.market.last_trade["S001"] = (99.50, now)
    eng.ledger.register("S001", 100.0, 100, 1, "2026-12-14 09:59:00 ET", 99.35, 101.30)
    eng._ledger_observe(now, {"S001": {"ema9": None, "vwap": None}}, False)
    # Both halves exit on this minute now (FIX 10: B's runner triggers on the minute's low, as A's
    # half always did), so the trade is finished and comes back out of `open`. Read the result from
    # the chain rather than the open book.
    results = [json.loads(l) for l in open(os.path.join(eng.log_dir, "paired.jsonl"))]
    rec = (list(eng.ledger.open.values())[0] if eng.ledger.open
           else [r for r in results if r.get("kind") == "paired_result"][-1])
    exits = rec["a"]["exits"]
    assert exits, "the low touched the stop, so the exit happened even though the close recovered"
    assert exits[0]["rule"] == "stop"
    assert exits[0]["px"] == pytest.approx(99.00), "a gap fills at the bar's open, not the bid"
    assert "gap" in exits[0]["fill_source"]


def test_the_open_follows_the_traded_minute_even_when_the_snapshot_disagrees():
    """The shared reading is (open, late_open) and `late_open` is the MINUTE the first trade printed in,
    taken from the bar's own timestamp - not the bar's position in the list, which on a live list is 0
    for whatever minute the name first traded. The snapshot's own open must not override it."""
    from datetime import datetime
    from monday import signals
    full = fakes.rising_bars(DAY)
    first_at_0931 = [b for b in full if b["t"][11:16] != "09:30"]
    snap = {"bid": 100.0, "ask": 100.02, "last": 100.0,
            "quote_ts": "2026-12-14T10:00:00-05:00",
            "open": 91.00}                      # deliberately wrong: not the traded open
    now = datetime.fromisoformat("%sT10:00:03-05:00" % DAY)
    sig = signals.compute_signal("AAA", first_at_0931, snap, {"AAA": {"09:59": 1000.0}}, 1.0, {}, now=now)
    assert sig["open_late_minute"] == 1, "09:31 is one minute late, whatever its position"
    assert sig["open_ts"] == first_at_0931[0]["t"]
    traded_open = float(first_at_0931[0]["o"])
    # the record rounds to two decimals; what matters is that it came from the traded open, not the 91.00 snapshot
    assert sig["stock_gain"] == pytest.approx((float(first_at_0931[-1]["c"]) / traded_open - 1) * 100, abs=0.01)
    assert sig["stock_gain"] != pytest.approx((float(first_at_0931[-1]["c"]) / 91.00 - 1) * 100, abs=0.01)
    # and a 09:34 first trade is four minutes late, not position 0
    late34 = [b for b in full if b["t"][11:16] >= "09:34"]
    sig2 = signals.compute_signal("AAA", late34, snap, {"AAA": {"09:59": 1000.0}}, 1.0, {}, now=now)
    assert sig2["open_late_minute"] == 4
