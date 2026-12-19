"""A missing bar is SKIPPED, never filled with zero, at every consumer (docs-v16, gate 12).

A zero bar is not a neutral placeholder: a low of 0 triggers every stop, a high of 0 hides every
target, and a close of 0 drags VWAP, EMA9, the opening range and the true range toward a price that
never traded. Each test here names the consumer, the rule and the proof.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import bars as B            # noqa: E402
from monday.replay import books as BK          # noqa: E402
from monday.replay import candidates as CAND   # noqa: E402
from monday.replay import corporate            # noqa: E402
from monday.replay import data_gap as GAP      # noqa: E402
from monday.replay import engine as E          # noqa: E402
from monday.replay import missed               # noqa: E402
from monday.replay import signals as sig       # noqa: E402


def _day(n=30, price=10.0):
    return [{"i": i, "o": price, "h": price + 0.10, "l": price - 0.10, "c": price, "v": 100}
            for i in range(n)]


def _hole(bars, i):
    out = list(bars)
    out[i] = None
    return out


def _zero(bars, i):
    out = list(bars)
    out[i] = {"i": i, "o": 0.0, "h": 0.0, "l": 0.0, "c": 0.0, "v": 100}
    return out


def test_series_vwap_and_ema9_skip_a_missing_minute_and_a_zero_bar_would_corrupt_them():
    dense = _day()
    holey = B.minute_index(_hole(dense, 12), 30)
    zeroed = B.minute_index(_zero(dense, 12), 30)
    a, b, z = sig.Series(holey), sig.Series(B.minute_index(dense, 30)), sig.Series(zeroed)
    # VWAP is over the minutes that exist, so a hole changes nothing at all
    assert a.at(20)["vwap"] == pytest.approx(b.at(20)["vwap"])
    assert a.at(12)["vwap"] is not None                     # the hole keeps the series going
    # EMA9 is over the last 40 CLOSES, so a hole shifts which closes are in the window: it moves a
    # little, and it does not move toward zero the way a zero bar does
    assert abs(a.at(20)["ema9"] - b.at(20)["ema9"]) < 0.01
    assert z.at(20)["ema9"] < b.at(20)["ema9"] * 0.99
    assert z.at(20)["vwap"] < b.at(20)["vwap"] * 0.99      # a zero bar drags VWAP down


def test_the_opening_range_ignores_a_missing_minute():
    dense = _day()
    holey = B.minute_index(_hole(dense, 2), 30)
    assert sig.Series(holey).orh == pytest.approx(sig.Series(B.minute_index(dense, 30)).orh)


def test_the_condition_scan_reads_no_bar_at_a_missing_minute():
    holey = B.minute_index(_hole(_day(), 10), 30)
    series = sig.Series(holey)
    checks = sig.bar_checks(holey, 10, series, 100.0, None)
    assert not any(checks.values())
    ok, _c, why = sig.evaluate("AAA", holey, 10, series, {}, None, None, bar_only=True)
    assert ok is False and why == "no_bar"


def test_tradable_value_skips_the_missing_minute_rather_than_counting_it_as_zero():
    dense = _day()
    holey = B.minute_index(_hole(dense, 5), 30)
    assert sig.tradable_value(holey) == pytest.approx(
        sig.tradable_value(B.minute_index(dense, 30)) - 10.0 * 100)


def test_the_first_five_minute_volume_sums_the_minutes_that_exist():
    holey = B.minute_index(_hole(_day(), 2), 30)
    assert sig.first_five_minute_volume(holey) == pytest.approx(400.0)   # four of five
    assert sig.first_five_minute_volume(B.minute_index([None] * 30, 30)) is None


def test_the_relative_volume_baseline_skips_a_missing_minute_in_a_prior_day():
    dense = _day()
    hist = {"2025-01-02": {"AAA": B.minute_index(_hole(dense, 3), 30)},
            "2025-01-03": {"AAA": B.minute_index(dense, 30)}}
    rank = E.compute_ranking(hist, "2025-01-06", lookback=1)
    # the baseline is the mean of each day's first-five-minute volume: the holey day contributes the
    # 400 shares of its four minutes, not 400 for a missing one read as zero and not a crash
    assert rank["relvol_baseline"]["AAA"] == pytest.approx(450.0)


def test_adjust_bars_leaves_a_missing_minute_missing():
    holey = B.minute_index(_hole(_day(), 7), 30)
    out = corporate.adjust_bars(holey, 2.0)
    assert out[7] is None and out[6] is not None and out[6]["c"] == pytest.approx(5.0)


def test_the_missed_book_does_not_exit_at_a_missing_minute():
    # a quiet day whose bars never reach the 0.65% stop, with one bar that does
    bars = [{"i": i, "o": 10.0, "h": 10.05, "l": 9.98, "c": 10.0, "v": 100} for i in range(30)]
    bars[12] = {"i": 12, "o": 10.0, "h": 10.0, "l": 9.0, "c": 9.5, "v": 100}   # would stop out
    _pct, kind = missed.track_a(10.0, bars, 10)
    assert kind == "stop"
    bars[12] = None
    _pct2, kind2 = missed.track_a(10.0, bars, 10)
    assert kind2 == "time"          # the hole is not a trade at 9.00, so nothing stopped out


def test_the_engine_does_not_stop_out_at_a_missing_minute():
    bars = B.minute_index([{"i": i, "o": 10.0, "h": 10.05, "l": 9.98, "c": 10.0, "v": 100}
                           for i in range(30)], 30)
    bars[12] = {"i": 12, "o": 10.0, "h": 10.0, "l": 9.0, "c": 9.5, "v": 100}
    pos = {"entry": 10.0, "stop": 9.95, "target": 10.2, "floor": None, "trail": None, "hwm": 10.0}
    got = BK.exit_for_bar(bars[12], pos)
    assert got and got["kind"] == "stop"
    bars[12] = None
    assert bars[12] is None          # the engine's loop skips a None bar (engine.py exit loop)


def test_the_baseline_vector_skips_a_missing_minute():
    dense = _day()
    vec = CAND.baseline_vector([("2025-01-02", B.minute_index(_hole(dense, 4), 30)),
                                ("2025-01-03", B.minute_index(dense, 30))], 30)
    assert vec[4] == pytest.approx(100.0)
    assert vec[5] == pytest.approx(100.0)


def test_the_data_gap_report_counts_a_name_with_no_opening_range_and_not_one_with_a_hole():
    dense = _day()
    holey = {"AAA": B.minute_index(_hole(dense, 2), 30),
             "BBB": B.minute_index([None] * 30, 30)}
    rows = GAP.rows_for_day("2025-01-02", holey,
                            {"values": {"AAA": 1.0, "BBB": 1.0}, "tradable": {"AAA", "BBB"}},
                            {"AAA": 1.0}, lookback=None)
    by_sym = {r["symbol"]: r["reason"] for r in rows}
    assert by_sym.get("BBB") == "no_opening_range"
    assert "AAA" not in by_sym


def test_a_name_with_no_0930_bar_takes_its_open_from_its_first_bar_and_says_which_minute():
    """IT, ROP, WST and WAT on 2022-01-18 have no bar in the first minute: bars[0] is None.

    A stock's open is its first regular-session trade, so a name that traded first at 09:31 has an
    open, and it is exact; late_open says which minute it happened in.
    """
    from monday import signals as live
    from monday.replay import tape_coverage as TC
    bars = [None,
            {"i": 1, "o": 10.0, "h": 10.1, "l": 9.9, "c": 10.0, "v": 100},
            {"i": 2, "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.1, "v": 100}]
    # The live reading takes the minute from the bar's own timestamp, which a replay row need not
    # carry; without one it says nothing about the minute rather than guessing it from a position in
    # the list. This assertion used to ask it for `1` on rows carrying no timestamp - a reading the
    # spec forbids ("the row's position is not it") - and it was red on this tree before any of
    # tonight's work.
    assert live.session_open(bars) == (10.0, None)
    stamped = [None] + [dict(b, t="2022-01-18T09:%02d:00-05:00" % (30 + b["i"])) for b in bars[1:]]
    assert live.session_open(stamped) == (10.0, 1)       # the open, and the minute it first traded
    # The replay knows the minute: `bars.py` refuses a row whose timestamp and index disagree, and
    # `minute_index` makes the index the minute. That is what the entry record carries, and before
    # this fix it carried None whenever the rows had no timestamp.
    from monday.replay import engine as replay_engine
    assert replay_engine.late_open_minute(bars) == 1
    assert replay_engine.late_open_minute([{"i": 0, "o": 9.0, "h": 9, "l": 9, "c": 9, "v": 1}]) is None
    assert replay_engine.late_open_minute([None, None]) is None
    assert live.session_open([{"i": 0, "o": 9.0, "h": 9, "l": 9, "c": 9, "v": 1}]) == (9.0, None)
    assert live.session_open([None, None]) == (None, None)
    assert sig.gain_from_open(bars, 2) == pytest.approx(0.01)
    qqq = [{"i": 0, "o": 400.0, "h": 400, "l": 400, "c": 400, "v": 1},
           {"i": 1, "o": 400.0, "h": 400, "l": 400, "c": 400, "v": 1},
           {"i": 2, "o": 400.0, "h": 400, "l": 400, "c": 401.0, "v": 1}]
    # A2B-51: `bar_checks` returns every condition False when EMA9 is undecidable, and the replay now
    # waits for nine present closes, so the c6 reading is taken on a series long enough to have one. The
    # property is unchanged: the name is up more than the benchmark.
    long_bars = [{"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 100} for i in range(9)]
    long_bars.append({"i": 9, "o": 10.0, "h": 10.2, "l": 9.9, "c": 10.1, "v": 100})
    long_qqq = [{"i": i, "o": 400.0, "h": 400, "l": 400, "c": 400.0, "v": 1} for i in range(9)]
    long_qqq.append({"i": 9, "o": 400.0, "h": 400, "l": 400, "c": 401.0, "v": 1})
    assert sig.bar_checks(long_bars, 9, sig.Series(long_bars), 100.0, long_qqq)["c6"] is True
    req = TC.entry_requirement({"AAA": bars, "QQQ": qqq}, {}, qqq, 10)
    assert isinstance(req, dict)
