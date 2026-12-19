"""The paired ledger: one entry, two exit rules, the same minute series."""
import json
import os
import sys

from monday.chain import Chain
from monday.ledger import PairedLedger


def make(tmp_path):
    ch = Chain(str(tmp_path), ("paired.jsonl",))
    return ch, PairedLedger({"commission_per_share": 0.005}, ch, ch.append, None)


def test_both_paths_run_on_the_same_entry_and_the_difference_is_the_exit_rule(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 100.5, 100.6, 100.2, 100.1)
    led.observe("AAA", "10:02", 101.4, 101.5, 101.0, 100.9)      # A target; B first half target
    assert led.open["AAA-2026-12-14-100000-ET"]["b"]["second_stop"] == 100.0
    # the last trade is above the entry stop and the candle closed below EMA9: the candle decides
    done = led.observe("AAA", "10:03", 100.2, 100.3, 100.5, 100.4, close=100.1)
    assert len(done) == 1
    rec = done[0]
    # A: 100 shares from 100.0 to the target 101.30. B: 50 at the target, 50 at the bid 100.20
    assert rec["a"]["pnl"] == 130.0
    assert rec["b"]["pnl"] == 75.0
    assert rec["difference_b_minus_a"] == -55.0
    assert rec["minutes"] == 3 and len(rec["path"]) == 3
    assert [x["rule"] for x in rec["b"]["exits"]] == ["target", "close_below_ema9"]
    rows = [json.loads(x) for x in open(os.path.join(str(tmp_path), "paired.jsonl"))]
    assert rows[-1]["kind"] == "paired_result" and rows[-1]["trade_id"] == rec["trade_id"]


def test_the_runner_stops_at_the_entry_price_after_the_target(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 101.4, 101.5, 101.0, 100.9)
    done = led.observe("AAA", "10:02", 99.99, 100.0, 100.5, 100.4)
    assert done and done[0]["b"]["exits"][-1]["rule"] == "breakeven"
    assert done[0]["b"]["exits"][-1]["px"] == 99.99


def test_the_close_flattens_both_paths(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "15:49", 100.4, 100.4, 100.2, 100.1)
    done = led.observe("AAA", "15:50", 100.4, 100.4, 100.2, 100.1, force_flat=True)
    assert done and {x["rule"] for x in done[0]["a"]["exits"]} == {"time"}
    assert {x["rule"] for x in done[0]["b"]["exits"]} == {"time"}


def test_a_wide_bid_does_not_stop_a_ledger_trade_out(tmp_path):
    """The stop triggers on the last trade. A bid under the stop with the trade above it is a quote."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 99.30, 100.10, 100.2, 100.1)      # bid under the stop, trade above it
    assert led.open, "neither path may stop out on a bid alone"
    led.observe("AAA", "10:02", 99.20, 99.30, 100.2, 100.1)       # now a trade is through the stop
    rec = led.open.get("AAA-2026-12-14-100000-ET")
    assert rec is None, "the trade through the stop closes both paths"


# ---------------------------------------------------------------- the fill contract, both vocabularies
def test_a_gap_through_the_stop_fills_at_the_open_and_says_so(tmp_path):
    """§7 CL-15: "If the bar opens below the stop (a gap), it fills at the open." The prose label is
    the live ledger's; the report maps it to its group."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 98.15, 98.00, 98.1, 98.0,
                       bar_open=98.10, bar_low=97.90, bar_high=98.20, close=98.00)
    assert done, "a gap through the stop must close the trade"
    assert done[0]["a"]["exits"][0]["px"] == 98.10
    assert done[0]["a"]["exits"][0]["fill_source"] == "the bar's open (a gap through the level)"


def test_an_intrabar_stop_fills_at_the_bid_below_the_level(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 99.30, 99.30, 99.4, 99.3,
                       bar_open=99.90, bar_low=99.20, bar_high=100.00, close=99.30)
    assert done[0]["a"]["exits"][0]["px"] == 99.30
    assert done[0]["a"]["exits"][0]["fill_source"] == "the bid"


def test_a_stop_with_no_usable_quote_fills_at_the_level(tmp_path):
    """The bid is absent, so the leg fills at its own level: the third case of CL-15."""
    ch, led = make(tmp_path)
    rec = led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    px, src = led._fill("stop", rec, None, 99.90, None)
    assert px == 99.35 and src == "the level (no quote)"


def test_a_bid_through_the_stop_with_the_minutes_low_above_it_does_not_exit(tmp_path):
    """§7 CL-3 and §8: a bid on its own triggers nothing - the trigger is the minute's low."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 99.00, 99.70, 100.2, 100.1,
                bar_open=100.40, bar_low=99.60, bar_high=100.50, close=99.70)
    assert led.open["AAA-2026-12-14-100000-ET"]["a"]["exits"] == []


def test_a_low_through_the_stop_that_closes_back_above_it_exits_at_the_level(tmp_path):
    """Both halves now trigger on the minute's LOW, which is what §7 says and what the replay does.

    FIXED 13 December: A's half triggered on the low and B's runner on the closing print
    (`elif last and last <= rec["stop"]`), so a minute whose low went through the stop and closed
    back above it exited A and left B's runner open. The replay (monday/replay/books.py,
    b_exits_for_bar) already used the bar's low, so live and replay disagreed on this minute and
    every replay figure for B was measured on a rule the live ledger did not run. This test used to
    assert `rec["b"]["second_open"] is True`, recording the divergence rather than catching it.
    """
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    done = led.observe("AAA", "10:01", 100.20, 100.30, 100.4, 100.3,
                       bar_open=100.40, bar_low=99.00, bar_high=100.60, close=100.30)
    assert done, "both halves closed on the minute, so the trade is finished and returned"
    rec = done[0]
    assert rec["a"]["exits"] and rec["a"]["exits"][0]["rule"] == "stop"
    assert rec["a"]["exits"][0]["px"] == 99.35          # the level: the bid is above it
    # the runner exits on the same minute, at the level: the low went through it, the close did not.
    # Both of B's halves leave on the stop here (the first was still open because the minute's high
    # never reached the target), so the whole trade is finished.
    b_rules = [(x["half"], x["rule"], x["px"]) for x in rec["b"]["exits"]]
    assert b_rules == [("first", "stop", 99.35), ("second", "stop", 99.35)], b_rules[-1]
    assert rec.get("symbol") == "AAA", rec


def test_a_target_fills_at_its_own_price_and_says_so(tmp_path):
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "10:01", 101.40, 101.50, 101.0, 100.9,
                bar_open=101.00, bar_low=100.90, bar_high=101.60, close=101.50)
    ex = led.open["AAA-2026-12-14-100000-ET"]["a"]["exits"][0]
    assert ex["rule"] == "target" and ex["px"] == 101.30
    assert ex["fill_source"] == "the target price"


def test_a_time_exit_is_priced_at_the_bid_not_at_the_stop(tmp_path):
    """EA-46: both halves of one trade must be priced by the same rule at 15:50."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    led.observe("AAA", "15:49", 100.4, 100.4, 100.2, 100.1)
    done = led.observe("AAA", "15:50", 100.4, 100.4, 100.2, 100.1, force_flat=True)
    assert done, "the close did not flatten"
    rec = done[0]
    a_exit = rec["a"]["exits"][0]
    assert a_exit["rule"] == "time" and a_exit["px"] == 100.4, a_exit
    assert rec["a"]["pnl"] == 40.0, rec["a"]["pnl"]
    # B's halves, at the same bid, by the rule the file already used for B
    assert {x["px"] for x in rec["b"]["exits"]} == {100.4}, rec["b"]["exits"]
    assert rec["b"]["pnl"] == 40.0, rec["b"]["pnl"]


def test_a_target_triggers_on_the_bar_high_for_both_halves(tmp_path):
    """EA-47: A used the minute's high and B the last print, so one bar closed one half and not the other."""
    ch, led = make(tmp_path)
    led.register("AAA", 100.0, 100, 1, "2026-12-14 10:00:00 ET", 99.35, 101.3)
    # the bar traded a cent through the target and the last print came back below it
    led.observe("AAA", "10:01", 100.6, 100.6, 100.2, 100.1, bar_high=101.31, bar_low=100.5)
    rec = led.open["AAA-2026-12-14-100000-ET"]
    assert rec["a"]["exits"] and rec["a"]["exits"][0]["rule"] == "target", rec["a"]["exits"]
    assert [x["rule"] for x in rec["b"]["exits"]] == ["target"], rec["b"]["exits"]
    assert rec["b"]["exits"][0]["px"] == 101.3, rec["b"]["exits"]
