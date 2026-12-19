"""The five defects the independent review found in bbb69d9, each as a test that fails on that code.

Order follows the review: the tape minute, the split-adjusted c5 baseline, the short-symbol
truncation, the shard merge, then the flatten and stop fills.
"""
import json
import os

import pytest

from monday.replay import books as B
from monday.replay import cli, corporate, engine as E, signals as sig


def _bars(minutes=390, px=50.0, vol=2000, step=0.0005):
    out, p = [], px
    for i in range(minutes):
        o = p
        p = p * (1 + step)
        out.append({"i": i, "o": o, "h": max(o, p), "l": min(o, p), "c": p, "v": vol})
    return out


def _store(tmp_path, days, symbols=("AAA", "BBB"), minutes=390, qqq=True):
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"), exist_ok=True)
    for n, day in enumerate(days):
        row = {s: _bars(minutes=minutes, px=50.0 + 5 * k)
               for k, s in enumerate(symbols)}
        if qqq:
            row["QQQ"] = _bars(minutes=minutes, px=400.0, step=0.0001, vol=90000)
        json.dump(row, open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(list(days), open(os.path.join(root, "days.json"), "w"))
    return root


# ---------------------------------------------------------------- 2. the tape minute
@pytest.mark.skip(reason="retired: the fetcher no longer plans anything; which minutes to fetch is the coverage gate's requirement (tests/test_replay_tape_coverage.py), so a test of the fetcher's own plan would pin a second copy of the rules")
def test_the_tape_records_the_minute_the_order_rests_in_not_the_bar_own_minute(tmp_path):
    """The decision is at the close of bar i and the order rests in minute i+1.

    The fetcher must therefore record quotes for minute i+1 of a qualifying bar i, which is the
    minute the engine reads with source.path(sym, i + 1). Recording bar i's own minute makes almost
    every entry unfilled, silently.
    """
    from monday.replay import tape_fetcher as TF
    days = ["2025-04-0%d" % d for d in range(1, 6)]
    root = _store(tmp_path, days, symbols=("AAA",))
    store = cli.Store(root)
    day = days[-1]
    bars = store.bars(day)["AAA"]
    qqq = store.bars(day)["QQQ"]
    hist = {d: store.bars(d)["AAA"] for d in days[:-1]}
    # the wiring is what is under test, so the qualifying set is fixed rather than fought for
    TF_QUAL = TF.qualifying_minutes
    TF.qualifying_minutes = lambda *a, **k: [10]
    qualifying = [10]
    asked = []

    class Source:
        def quotes(self, symbols, start_iso, end_iso, limit=10000, max_pages=40):
            asked.append((start_iso, end_iso))
            return {}

    try:
        TF.fetch_day(day, root, Source(), str(tmp_path / "out"), {}, log=lambda *a: None)
    finally:
        TF.qualifying_minutes = TF_QUAL
    from datetime import datetime
    first = qualifying[0]
    want = datetime.fromisoformat(TF._iso(day, first + 1))
    covered = [datetime.fromisoformat(a) <= want < datetime.fromisoformat(b) for a, b in asked]
    assert any(covered), (
        "the fetcher asked for %s but the order for bar %d rests in minute %d (%s)"
        % (asked, first, first + 1, want.isoformat()))
    # and the tape keeps that minute, not only the bar's own (test_replay_tape pins the same thing
    # through a real fetch; here the plan is what is under test)
    tape = {}
    TF._add(tape, day, "AAA", {"t": TF._iso(day, first + 1), "bp": 1.0, "ap": 1.1},
            {first, first + 1})
    assert str(first + 1) in tape["AAA"]


# ---------------------------------------------------------------- 3. the c5 baseline
def test_the_history_handed_to_the_replay_is_split_adjusted(tmp_path):
    """Condition 5's 20-session baseline must read the same adjusted bars the gate serves."""
    days = ["2025-05-%02d" % d for d in range(1, 4)]
    root = _store(tmp_path, days, symbols=("AAA",))
    corporate.write(os.path.join(root, "splits.json"),
                    {"AAA": [{"ex_date": days[1], "ratio": 10.0}]})
    splits = corporate.require(root, days)
    store = cli.Store(root)
    _day_bars, history, _rank, _atr, _k, _cal = cli.per_day_inputs(store, days[2], splits)
    raw = store.bars(days[0])["AAA"][0]["v"]
    adj = history["AAA"][0][1][0]["v"]
    assert adj == pytest.approx(raw * 10.0), (
        "history for a pre-split session is raw (%s) where the gate serves %s: condition 5 would "
        "pass on manufactured volume" % (adj, raw * 10.0))


# ---------------------------------------------------------------- 4. a short symbol
def test_one_short_symbol_does_not_truncate_the_whole_day(tmp_path):
    """A name with 30 bars used to stop the session for every book at bar 30."""
    days = ["2025-06-%02d" % d for d in range(1, 26)]
    root = _store(tmp_path, days, symbols=("AAA", "SHORT"))
    store = cli.Store(root)
    day = days[-1]
    day_bars = store.bars(day)
    # AAA spikes at minute 100, well past the short name's last bar: it must still be seen there
    for b in day_bars["AAA"][100:102]:
        b["v"] = b["v"] * 20
    day_bars["SHORT"] = day_bars["SHORT"][:30]
    _db, history, rank, atr, k, _cal = cli.per_day_inputs(store, day, None)
    res = E.simulate_day(day, day_bars, history, qqq=day_bars.get("QQQ"),
                         tradable=rank["tradable"], relvol_base=rank["relvol_baseline"],
                         atr=atr, k=k)
    late = [d for d in res.decisions if d["i"] > 60]
    assert late, "the day stopped before bar 60 because one name had 30 bars"


# ---------------------------------------------------------------- 1. the shard merge
def test_merge_runs_and_keeps_the_meta_it_was_given(tmp_path):
    out = str(tmp_path / "out")
    os.makedirs(out)
    for i in range(2):
        day = "2025-07-0%d" % (i + 1)
        doc = {"results": [{"day": day, "ambiguous": 0, "synthetic_path": True,
                            "trades": [], "entries": [], "decisions": []}],
               "bound": [{"day": day, "ambiguous": 0, "synthetic_path": True,
                          "trades": [], "entries": [], "decisions": []}]}
        json.dump(doc, open(os.path.join(out, "shard-%d.json" % i), "w"))
    meta = {"data_source": "sip", "splits": "applied",
            "atr_calibration": {"k": 1.5, "n": 13},
            "ranking_coverage": {"2025": {"sessions": 2, "removed_name_sessions": 3}},
            "first_tradable_day": "2025-07-01"}
    doc, md = cli.merge(out, 2, meta)                     # NameError on bbb69d9
    assert doc["meta"]["atr_calibration"]["k"] == 1.5
    assert doc["meta"]["ranking_coverage"]["2025"]["removed_name_sessions"] == 3
    assert doc["meta"]["first_tradable_day"] == "2025-07-01"
    assert doc["meta"]["splits"] == "applied"
    assert os.path.exists(os.path.join(out, "index.json"))


# ---------------------------------------------------------------- 5. the flatten and the fills
def test_the_flat_by_bar_is_the_one_that_closes_at_1550():
    from monday.replay import candidates as C
    assert C.hhmm(sig.FLAT_I) == "15:50", "FLAT_I closes at %s" % C.hhmm(sig.FLAT_I)


def test_a_stop_fills_at_the_bid_when_a_bid_is_recorded():
    pos = {"entry": 100.0, "stop": 99.0, "target": 102.0, "floor": None, "trail": None}
    bar = {"i": 10, "o": 100.5, "h": 100.6, "l": 98.5, "c": 98.8}
    out = B.exit_for_bar(bar, pos, bid=98.55)
    assert out["kind"] == "stop"
    assert out["price"] == pytest.approx(98.55), (
        "a stop filled at %s with a bid of 98.55: the trigger level flatters every stopped trade"
        % out["price"])


# ---------------------------------------------------------------- 6. the exit minutes
def _tradeable_day(spike=(60, 66)):
    def bars(px=50.0, minutes=390, step=0.0012, spike_mult=1):
        out, p = [], px
        for i in range(minutes):
            o = p
            p = p * (1 + step)
            v = 2000 * (spike_mult if spike[0] <= i < spike[1] else 1)
            out.append({"i": i, "o": o, "h": max(o, p), "l": min(o, p), "c": p, "v": v})
        return out
    day = bars(spike_mult=25)
    qqq = bars(px=400.0, step=0.0001)
    hist = [("2025-01-%02d" % d, bars(step=0.0004)) for d in range(1, 21)]
    return day, qqq, hist


@pytest.mark.skip(reason="retired: the fetcher no longer plans anything; which minutes to fetch is the coverage gate's requirement (tests/test_replay_tape_coverage.py), so a test of the fetcher's own plan would pin a second copy of the rules")
def test_the_fetcher_plans_the_exit_minutes_from_bars_alone():
    from monday.replay import tape_fetcher as TF
    day, qqq, hist = _tradeable_day()
    q = TF.qualifying_minutes("AAA", day, {"AAA": hist}, qqq)
    ex = TF.exit_minutes("AAA", day, {"AAA": hist}, qqq)
    assert q, "the fixture must qualify, or this test proves nothing"
    assert ex, "a trade that leaves needs a quote minute"
    # an exit at bar j is asked for at minute j + 1, the instant that bar closes
    assert all(isinstance(m, int) and m > min(q) for m in ex)


@pytest.mark.skip(reason="retired: the fetcher no longer plans anything; which minutes to fetch is the coverage gate's requirement (tests/test_replay_tape_coverage.py), so a test of the fetcher's own plan would pin a second copy of the rules")
def test_an_exit_minute_is_requested_and_not_only_the_entry_ones(tmp_path):
    from monday.replay import tape_fetcher as TF
    days = ["2025-04-0%d" % d for d in range(1, 6)]
    root = _store(tmp_path, days, symbols=("AAA",))
    day = days[-1]
    asked = []

    class Source:
        def quotes(self, symbols, start_iso, end_iso, limit=10000, max_pages=40):
            asked.append((start_iso, end_iso))
            return {}

    real_q, real_x = TF.qualifying_minutes, TF.exit_minutes
    TF.qualifying_minutes = lambda *a, **k: [10]
    TF.exit_minutes = lambda *a, **k: [200]
    try:
        TF.fetch_day(day, root, Source(), str(tmp_path / "out2"), {}, log=lambda *a: None)
    finally:
        TF.qualifying_minutes, TF.exit_minutes = real_q, real_x
    from datetime import datetime
    want = datetime.fromisoformat(TF._iso(day, 200))
    assert any(datetime.fromisoformat(a) <= want < datetime.fromisoformat(b) for a, b in asked), (
        "the exit minute 200 was never requested: %s" % (asked,))


@pytest.mark.skip(reason="retired: the fetcher no longer plans anything; which minutes to fetch is the coverage gate's requirement (tests/test_replay_tape_coverage.py), so a test of the fetcher's own plan would pin a second copy of the rules")
def test_the_flatten_minute_is_planned_when_a_trade_is_still_open():
    """A trade that neither stops nor targets must still get the flatten minute's bid."""
    from monday.replay import tape_fetcher as TF
    from monday.replay import books as B
    minutes = 390
    day = []
    for i in range(minutes):
        if i < 60:
            px = 50.0 * (1 + 0.0012) ** i
        else:
            px = 50.0 * (1 + 0.0012) ** 60          # perfectly flat after the entry: no trigger
        v = 2000 * (25 if 60 <= i < 66 else 1)
        # slightly green and very tight: c > o so the candle condition holds, but the range is far
        # inside the stop and the target, so nothing triggers and the flatten is the only exit
        day.append({"i": i, "o": px * 0.9999, "h": px * 1.0002, "l": px * 0.9998, "c": px, "v": v})
    qqq = [{"i": i, "o": 400.0, "h": 400.0, "l": 400.0, "c": 400.0, "v": 90000}
           for i in range(minutes)]
    hist = [("2025-01-%02d" % d,
             [{"i": i, "o": 50.0, "h": 50.0, "l": 50.0, "c": 50.0, "v": 2000}
              for i in range(minutes)]) for d in range(1, 21)]
    ex = TF.exit_minutes("AAA", day, {"AAA": hist}, qqq, spec=B.BookSpec("V0"))
    assert sig.FLAT_I + 1 in ex, "an open trade needs the flatten minute's bid, got %s" % (ex,)


def test_the_engine_reads_the_bid_for_an_exit_when_the_tape_has_one():
    from monday.replay import engine as E
    from monday.replay import quote_source as QS

    class Source:
        def snapshot(self, symbol, at):
            # a real quote carries its exchange timestamp: the 5 s guard and §7's defective-quote
            # test are both measured on it, so a quote without one is not a quote
            return QS.Quote(symbol, at, 98.55, 98.60, 98.57)

    px, src = E._exit_price(Source(), "AAA", 10, 99.0, __import__("datetime").datetime(2025, 1, 2, 9, 30))
    assert px == pytest.approx(98.55) and src == "bid"


def test_the_engine_counts_the_exits_that_had_no_bid():
    from monday.replay import engine as E

    class Source:
        def snapshot(self, symbol, at):
            raise RuntimeError("no quote")

    px, src = E._exit_price(Source(), "AAA", 10, 99.0, __import__("datetime").datetime(2025, 1, 2, 9, 30))
    assert px == 99.0 and src == "close-no-bid"


# ---------------------------------------------------------------- 1. bars by their own minute
def test_a_missing_minute_does_not_shift_the_series_or_end_the_name():
    from monday.replay import bars as bars_mod
    raw = [{"i": i, "o": 10.0, "h": 10.1 + i * 0.01, "l": 9.9, "c": 10.0 + i * 0.01, "v": 100}
           for i in range(20) if i != 10]                  # minute 10 is missing for this name
    day = bars_mod.minute_index(bars_mod.normalise(raw), 20)
    assert day[10] is None and day[11]["c"] == 10.11
    series = sig.Series(day)
    assert series.at(11)["vwap"] is not None and series.at(11)["ema9"] is not None
    # asked at the minute the name has no bar in: absent, not a shifted read
    checks = sig.bar_checks(day, 10, series, 100.0, None)
    assert not any(checks.values())
    ok, _c, why = sig.evaluate("AAA", day, 10, series, {}, None, None, bar_only=True)
    assert ok is False and why == "no_bar"


def test_the_engine_reads_a_name_by_its_own_minute_through_a_gap():
    """A name with a hole at minute 5 must not be read as if minute 6 were minute 5."""
    days = ["2025-08-%02d" % d for d in range(1, 26)]
    root = _store(tmp_path if False else None) if False else None   # placeholder, real store below
    import tempfile
    tmp = tempfile.mkdtemp()
    root = _store(__import__("pathlib").Path(tmp), days, symbols=("AAA",))
    store = cli.Store(root)
    day = days[-1]
    day_bars = store.bars(day)
    day_bars["AAA"] = [b for b in day_bars["AAA"] if b["i"] != 5]     # one missing minute
    for b in day_bars["AAA"][100:102]:
        b["v"] = b["v"] * 20
    _db, history, rank, atr, k, _cal = cli.per_day_inputs(store, day, None)
    res = E.simulate_day(day, day_bars, history, qqq=day_bars.get("QQQ"),
                         tradable=rank["tradable"], relvol_base=rank["relvol_baseline"],
                         atr=atr, k=k)
    assert res is not None
    late = [d for d in res.decisions if d["i"] > 60]
    assert late, "the missing minute ended the name's day"


# ---------------------------------------------------------------- 3. levels from the decision ask
def test_the_stop_and_target_are_computed_from_the_price_paid():
    """the owner's decisions, 2026-12-12: levels from the execution price, and slippage as a cost line.

    The execution price is the fill itself: a limit order cannot fill above its limit, so the 0.02%
    is charged as its own cost line and never folded into the price the levels are measured from.
    """
    fill = 100.37
    assert B.paid_price(fill) == pytest.approx(fill)
    stop = B.stop_for(B.BookSpec("V0"), fill)
    target = B.target_for(B.BookSpec("V0"), fill)
    assert stop == pytest.approx(99.72)          # 100.37 * 0.9935 = 99.7176 -> 99.72
    assert target == pytest.approx(101.67)       # 100.37 * 1.013  = 101.6748 -> 101.67
    # and the slippage is a separate line, 0.02% of the notional
    assert B.slip_cost(fill, 100) == pytest.approx(fill * 100 * 0.0002)


def test_the_rounding_is_half_up_not_bankers():
    """round(0.125, 2) is 0.12 in Python; a level must not land a cent from the live engine's."""
    assert B.half_up_cent(0.125) == 0.13
    assert B.half_up_cent(1.005) == 1.01
    assert B.half_up_cent(99.715) == 99.72
    assert round(0.125, 2) == 0.12            # the defect, kept visible


def test_levels_are_always_placeable_prices():
    for px in (127.4354, 12.3456, 0.9871):
        assert round(B.stop_for(B.BookSpec("V0"), px), 2) == B.stop_for(B.BookSpec("V0"), px)
        assert round(B.target_for(B.BookSpec("V0"), px), 2) == B.target_for(B.BookSpec("V0"), px)


# ---------------------------------------------------------------- 6. the baseline needs 20 sessions
def test_condition_five_needs_the_twenty_sessions_the_spec_asks_for():
    bars = _bars(minutes=390, vol=2000)
    short_hist = {"AAA": [("2025-01-%02d" % d, bars) for d in range(1, 20)]}      # 19 sessions
    full_hist = {"AAA": [("2025-01-%02d" % d, bars) for d in range(1, 21)]}       # 20
    assert sig.volume_baseline(short_hist, "AAA", 100) is None
    assert sig.volume_baseline(full_hist, "AAA", 100) == pytest.approx(2000.0)


def test_the_stop_triggers_on_the_trade_and_fills_at_the_bid():
    """SPEC §8: trigger when the last trade is at or below the stop, execute at the bid.

    These are two different prices and the pair must not be collapsed in either direction: a stop
    that triggers on the bid fires early, and a stop that fills at the trigger flatters the loss.
    """
    pos = {"entry": 100.0, "stop": 99.0, "target": 102.0, "floor": None, "trail": None}
    # the bid never reaches the stop, but a trade printed through it: the stop triggers
    bar = {"i": 5, "o": 100.0, "h": 100.2, "l": 98.4, "c": 98.9}
    out = B.exit_for_bar(bar, pos, bid=99.2)
    assert out["kind"] == "stop"
    # the bid is above the level: a stop triggered by a trade at 99.0 cannot fill at 99.2, so the
    # level is the fill. Below the level, the bid is.
    assert out["price"] == pytest.approx(99.0)
    assert B.exit_for_bar(bar, pos, bid=98.85)["price"] == pytest.approx(98.85)
    # and a bid below the stop with no trade through it does not trigger at all
    quiet = {"i": 6, "o": 99.5, "h": 99.6, "l": 99.05, "c": 99.4}
    assert B.exit_for_bar(quiet, pos, bid=98.9) is None


def test_the_target_needs_a_trade_a_cent_through_it_and_a_touch_does_not_fill():
    pos = {"entry": 100.0, "stop": 99.0, "target": 101.30, "floor": None, "trail": None}
    touch = {"i": 7, "o": 101.0, "h": 101.30, "l": 100.9, "c": 101.2}
    assert B.exit_for_bar(touch, pos, bid=101.29) is None
    through = {"i": 8, "o": 101.2, "h": 101.31, "l": 101.1, "c": 101.3}
    assert B.exit_for_bar(through, pos, bid=101.30)["kind"] == "target"


# ---------------------------------------------------------------- the nine rules of 2026-12-12
def test_the_decision_quote_is_the_close_plus_the_declared_latency():
    """the owner: the candle arrives seconds later, so the decision is the close plus a latency."""
    from monday.replay import engine as E
    assert E.DECISION_LATENCY_S == 2.0
    day_bars = synth_day()
    seen = []

    class Source:
        def path(self, symbol, minute):
            return None

        def snapshot(self, symbol, at):
            seen.append(at)
            raise RuntimeError("no quote")

    R = E.simulate_day("2025-09-02", day_bars, {}, tape={}, qqq=day_bars.get("QQQ"),
                       books=[B.BookSpec("V0")], latency_s=2.0)
    assert getattr(R, "latency_s", None) == 2.0


def synth_day(minutes=390):
    from monday.replay import synth
    return synth.make_day(seed=3, symbols=2)


def test_the_opening_range_is_only_the_first_five_candles():
    """A name that lists at 09:45 has no opening range, so condition 1 fails and it does not trade."""
    late = [None] * 15 + [{"i": i, "o": 5.0, "h": 5.1, "l": 4.9, "c": 5.0, "v": 1000}
                          for i in range(15, 30)]
    assert sig.Series(late).orh is None
    ok, checks, why = sig.evaluate("LATE", late, 20, sig.Series(late), {}, None, None, bar_only=True)
    assert ok is False and checks["c1"] is False


def test_a_runner_stopped_at_its_entry_is_breakeven_and_is_not_banned():
    acct = B.BookAccount(B.BookSpec("V3", exits="hold"))
    acct.open("AAA", 100.0, 100, 99.35, None, 11, meta={}, bar=10)
    trade = acct.close("AAA", 100.0, 20, "stop")
    assert trade["breakeven"] is True
    assert "AAA" not in acct.banned                      # no ban for a breakeven runner
    assert acct.cooldown_until["AAA"] == 20 + B.COOLDOWN_MIN
    # a real stop still bans
    acct.open("BBB", 100.0, 100, 99.35, None, 30, meta={}, bar=29)
    real = acct.close("BBB", 99.35, 40, "stop")
    assert real["breakeven"] is False and "BBB" in acct.banned


def test_conditions_two_three_and_six_are_on_the_completed_candle_close():
    day = _bars(minutes=30, vol=2000)
    series = sig.Series(day)
    checks = sig.bar_checks(day, 10, series, 2000.0, _bars(minutes=30, px=100.0, step=0.0))
    assert checks["c2"] is True and checks["c3"] is True      # close above vwap and ema on a rise
    assert checks["c6"] is True                               # the stock outran QQQ on the close


def test_a_stop_that_gaps_through_fills_at_the_minute_bar_open():
    """The gap fill is the minute bar's open, not the session's open: the replay has the minute bar."""
    pos = {"entry": 100.0, "stop": 99.0, "target": 102.0, "floor": None, "trail": None}
    bar = {"i": 12, "o": 97.50, "h": 97.80, "l": 97.10, "c": 97.40}     # opened below the stop
    out = B.exit_for_bar(bar, pos, bid=97.45)
    assert out["kind"] == "stop"
    assert out["price"] == pytest.approx(97.50), "the fill is the minute open, not the stop or the bid"


def test_the_target_is_a_limit_sell_and_fills_at_the_target_not_the_bid():
    """the owner, 2026-12-12: a limit sell at the target fills at its limit or better, never at the bid.

    The stop becomes a market order and fills at the bid; the target does not. The asymmetry is the
    point and this test pins both halves so neither is "fixed" back to symmetry.
    """
    pos = {"entry": 100.0, "stop": 99.0, "target": 101.30, "floor": None, "trail": None}
    through = {"i": 9, "o": 101.10, "h": 101.45, "l": 101.05, "c": 101.40}
    out = B.exit_for_bar(through, pos, bid=101.05)      # the bid is far below the target
    assert out["kind"] == "target"
    assert out["price"] == pytest.approx(101.30), "the target filled at the bid instead of the level"
    # EA-23: SPEC v07 §7 and §8, "fills **at the target**", also on a gap above it
    gap = {"i": 10, "o": 102.00, "h": 102.20, "l": 101.90, "c": 102.10}
    assert B.exit_for_bar(gap, pos, bid=101.95)["price"] == pytest.approx(101.30)
    # and the stop on the same bar shape still sells at the bid
    stop_pos = {"entry": 100.0, "stop": 99.0, "target": None, "floor": None, "trail": None}
    down = {"i": 11, "o": 99.4, "h": 99.5, "l": 98.7, "c": 98.9}
    assert B.exit_for_bar(down, stop_pos, bid=98.75)["price"] == pytest.approx(98.75)


def test_a_shard_carries_the_runs_own_meta_so_the_merged_report_has_it(tmp_path):
    """The shard file's meta is what merge() reads.

    It used to be the caller's bare dict, so a five-shard run merged into a report with
    sessions_run 0 (closing the §9 gate), no data_gap count, no ATR calibration and no missed book,
    and nothing in the report looked wrong.
    """
    from monday.replay import cli, synth
    root = tmp_path / "store"
    (root / "bars").mkdir(parents=True)
    days = ["2025-02-03", "2025-02-04", "2025-02-05"]
    for n, d in enumerate(days):
        json.dump(synth.make_day(seed=n + 1, symbols=3), open(root / "bars" / ("%s.json" % d), "w"))
    json.dump(days, open(root / "days.json", "w"))
    out = str(tmp_path / "out")
    assert cli.main(["--store", str(root), "--out", out, "--shard", "0/1", "--no-holdout"]) == 0
    shard = json.load(open(os.path.join(out, "shard-0.json")))
    assert shard["meta"]["sessions_run"] == 3
    assert "data_gap" in shard["meta"]
    assert cli.main(["--out", out, "--merge", "1"]) == 0
    merged = json.load(open(os.path.join(out, "report.json")))
    assert merged["meta"]["sessions_run"] == 3
    md = open(os.path.join(out, "report.md")).read()
    assert "The replay ran 3 session(s)" in md
    assert "## Splits applied" in md
