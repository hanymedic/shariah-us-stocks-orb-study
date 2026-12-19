"""EA-24: B's candle exits are priced at the moment the engine can send them.

A runner exit on EMA9 or VWAP is decided on the COMPLETED candle, so the earliest the engine can
sell is the candle's close plus the declared decision latency (§4, §7). The replay read the bid from
half a second into the same minute - a price from before the candle that triggered the exit had
even closed - and the quote defect that decides the three-candle wait came from the same early
moment. Stops and targets are broker legs and keep their own trigger-time quote.
"""
import os
import sys
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as BK  # noqa: E402


def _runner_pos():
    return {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None,
            "hwm": 100.0, "shares": 10,
            "b": {"h1": 5, "h2": 5, "h1_open": False, "h2_open": True, "runner_stop": 100.0}}


BAR = {"i": 40, "o": 101.20, "h": 101.25, "l": 100.50, "c": 100.55}


def test_the_runner_sells_at_the_quote_after_the_candle_closed_not_at_the_minute_start():
    ctx = {"bid": 101.29, "quote_defect": None, "ema9": 101.0, "vwap": 100.0,
           "policy": "stop_first", "candle_bid": 100.54, "candle_defect": None}
    outs = BK.b_exits_for_bar(BAR, _runner_pos(), 40, ctx)
    assert len(outs) == 1 and outs[0]["kind"] == "b_runner_ema9"
    assert outs[0]["price"] == 100.54, "the exit is sent after the candle closed, at that bid"


def test_the_three_candle_wait_reads_the_quote_at_the_send_moment():
    # the start-of-minute quote is fine, the one at the send moment is not: the engine waits
    ctx = {"bid": 101.29, "quote_defect": None, "ema9": 101.0, "vwap": 100.0,
           "policy": "stop_first", "candle_bid": None, "candle_defect": "stale"}
    pos = _runner_pos()
    outs = BK.b_exits_for_bar(BAR, pos, 40, ctx)
    assert outs == [] and pos["b"]["wait"]["defect_reason"] == "stale"


def _day():
    from monday.replay import synth
    day = "2025-11-28"

    def minute(i, o, c, vol):
        return {"i": i, "t": "%sT%02d:%02d:00-05:00" % (day, 9 + (30 + i) // 60, (30 + i) % 60),
                "o": o, "h": max(o, c) + 0.05, "l": min(o, c) - 0.05, "c": c, "v": vol, "vw": c}

    bars, qqq = [], []
    for i in range(210):
        if i < 165:
            bars.append(minute(i, 100.0, 100.0, 2000))
        elif i == 165:
            bars.append(minute(i, 100.4, 101.0, 5000))
        elif i < 170:
            bars.append(minute(i, 101.3, 101.4, 2000))
        elif i == 170:
            bars.append(minute(i, 101.6, 102.6, 3000))      # half one's target fills here, above the entry
        elif i < 186:
            bars.append(minute(i, 103.0, 103.0, 2000))
        elif i == 186:
            bars.append(minute(i, 103.0, 102.6, 2000))      # closes under EMA9, above the entry
        else:
            bars.append(minute(i, 102.6, 102.6, 2000))
        qqq.append(minute(i, 400.0, 400.0, 90000))
    day_bars = {"SYM00": bars, "QQQ": qqq}
    return day, day_bars, synth.make_history(days=20, symbols=1), synth.tape_for(day_bars, day)


def test_the_engine_prices_a_runner_exit_at_the_candle_close_plus_the_latency(monkeypatch):
    from monday.replay import engine as E
    from monday.replay import quote_source as QS
    day, bars, hist, tape = _day()
    asked = []
    real = QS.snapshot

    def spy(source, sym, at):
        q = real(source, sym, at)
        asked.append((sym, at, q))
        return q

    monkeypatch.setattr(E.qs, "snapshot", spy)
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[BK.B_ACCOUNT], fill_model="ask")
    runner = [t for t in res.trades if str(t.get("kind", "")).startswith("b_runner")]
    assert runner, "the fixture must produce a runner candle exit: %r" % [t.get("kind") for t in res.trades]
    i = 186
    send_s = (9 * 3600 + 30 * 60) + (i + 1) * 60 + 2
    at_send = [(a, q) for s_, a, q in asked
               if s_ == "SYM00" and a.hour * 3600 + a.minute * 60 + a.second == send_s]
    assert at_send, "no quote was read at the candle close plus the latency for the exit at bar %d" % i
    q = at_send[-1][1]
    assert runner[0]["exit"] == round(float(q.bid), 4) or abs(runner[0]["exit"] - float(q.bid)) < 1e-6
