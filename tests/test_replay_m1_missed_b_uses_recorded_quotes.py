"""M1: the missed book follows account B with the recorded quotes, as the main replay does.

§9.1: a missed position follows A's and B's exits. §8.2: the execution model is the same for every
book, priced from the recorded quote path. missed.track_b used to walk B's path with every quote
marked missing, so each runner candle exit hit §7.12's quote-defect wait and sold three candles late
at the close, even on a day whose tape held a good quote at the exit. A missed B row must leave where
the replayed B would have left.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import books as BK                               # noqa: E402
from monday.replay import engine as E                               # noqa: E402
from monday.replay import missed as M                               # noqa: E402
from test_replay_ea24_candle_exit_quote import _day                 # noqa: E402

ENTRY_MINUTE = 166
SEND = ENTRY_MINUTE * 60 + 2.0


def _miss_both_halves(events):
    # the ask sits over the limit for both halves' windows, then comes back after the cancel
    events.append((SEND + 0.2, 101.46, 101.50, 101.50))
    for n, e in enumerate(events):
        if SEND < e[0] <= SEND + 12.0:
            events[n] = (e[0], 101.46, 101.50, 101.50)


def _missed_rows():
    day, bars, hist, tape = _day()
    path = tape[("SYM00", day)][ENTRY_MINUTE]
    _miss_both_halves(path.events)
    path.events.sort(key=lambda e: e[0])
    res = E.simulate_day(day, bars, hist, tape=tape, qqq=bars.get("QQQ"), books=[BK.B_ACCOUNT])
    e = [x for x in res.entries if x["book"] == "B"][0]
    assert e["filled"] is False and e["second_half"]["filled"] is False, e
    assert e["first_ask_after_cancel"] is not None
    rows, _filled = M.aggregate([res], {day: bars})
    return rows


def test_a_missed_b_runner_leaves_on_the_candle_with_a_good_quote_not_three_candles_later():
    rows = _missed_rows()
    assert len(rows) == 1, rows
    kinds = rows[0]["b_exit"].split("/")
    assert "quote-defect" not in kinds, (
        "the tape holds a usable quote at the runner's exit, yet the missed row waited three "
        "candles as if it had none: %s" % rows[0]["b_exit"])
    assert kinds[0] == "target" and kinds[-1] == "b_runner_ema9", rows[0]["b_exit"]


def test_track_b_with_a_good_quote_sells_on_the_candle_that_says_to_leave():
    bars = [{"i": i, "o": 100.0, "h": 100.05, "l": 99.95, "c": 100.0, "v": 1000} for i in range(30)]
    bars[5] = {"i": 5, "o": 100.5, "h": 101.5, "l": 100.5, "c": 101.4, "v": 1000}    # target
    for i in range(6, 30):
        bars[i] = {"i": i, "o": 101.4, "h": 101.45, "l": 101.35, "c": 101.4, "v": 1000}
    for i in range(12, 16):                                                         # closes low
        bars[i] = {"i": i, "o": 101.4, "h": 101.4, "l": 100.5, "c": 100.6, "v": 1000}

    def quotes(i):
        c = bars[i]["c"]
        return {"bid": c - 0.01, "quote_defect": None, "candle_bid": c - 0.01,
                "candle_defect": None, "stop_path": [], "halted": False}

    ret, kind, _amb = M.track_b(100.0, bars, 1, quotes=quotes)
    assert kind.split("/")[-1].startswith("b_runner_"), kind
    # without quotes the same path still meets §7.12's missing-quote wait
    _r, kind_none, _a = M.track_b(100.0, bars, 1)
    assert kind_none.split("/")[-1] == "quote-defect", kind_none
