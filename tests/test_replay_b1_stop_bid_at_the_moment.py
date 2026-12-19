"""B1: a triggered stop fills at the bid at the moment the market reached it, not at the level.

SPEC v09 §8.2: the stop "triggers when a trade <= stop; fills at the bid at that moment, at the level
when there is no quote, at the open on a gap". The tape holds no trade prints (§11.3), so the bar's
low says the stop traded and the minute's recorded quotes say when the market got there; §11.4 reads
an unknown order inside a minute toward the stop, and in the fill minute only after the fill.

The replay priced the stop with the bid at 0.5 s into the trigger minute. That bid is from before the
fall, so `min(bid, level)` came out at the level every time - the optimistic price. The minute built
here opens with a bid above the stop and then falls through it: the fill must be the first bid at or
under the stop, below the level.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402

DAY = "2025-10-02"
FALL_I = 30


def _day():
    from monday.replay import synth
    day_bars = synth.make_day(seed=11, symbols=1)
    px = 50.0
    for b in day_bars["SYM00"]:
        if b["i"] < FALL_I:
            o = px
            px = px * 1.0002
            b["o"], b["c"], b["h"], b["l"] = o, px, max(o, px), min(o, px)
        elif b["i"] == FALL_I:
            # opens above the stop, trades down through it, closes under it
            b["o"], b["h"], b["l"], b["c"] = px, px, 49.70, 49.79
        else:
            b["o"] = b["h"] = b["l"] = b["c"] = 49.79
        b["v"] = 40000 if 20 <= b["i"] < 24 else 2000
    for b in day_bars["QQQ"]:
        b["o"] = b["c"] = b["h"] = b["l"] = 400.0
    tape = synth.tape_for(day_bars, DAY)
    t0 = FALL_I * 60.0
    open_px = day_bars["SYM00"][FALL_I]["o"]
    # early in the minute the bid is still above the stop; later bids fall below it
    tape[("SYM00", DAY)][FALL_I] = synth._Path([
        (t0 + 0.2, round(open_px - 0.01, 2), round(open_px, 2), None),
        (t0 + 20.0, 49.80, 49.81, None),
        (t0 + 30.0, 49.72, 49.73, None),
        (t0 + 59.0, 49.78, 49.79, None),
    ])
    return day_bars, synth.make_history(days=20, symbols=1), tape


def test_the_stop_fills_at_the_first_bid_under_it_not_at_the_level():
    from monday.replay import engine as E
    day_bars, history, tape = _day()
    res = E.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    stops = [t for t in res.trades if t["kind"] == "stop"]
    assert len(stops) == 1, res.trades
    t = stops[0]
    assert t["exit_i"] == FALL_I
    level = t["stop"]
    # the fixture is the case: the minute opened above the stop and its early bid was above it
    assert day_bars["SYM00"][FALL_I]["o"] > level
    assert 49.80 < level, level
    assert t["exit"] == 49.80, (
        "the stop was booked at %r: the bid from before the fall put it at the level %r, which the "
        "market had already left when the stop traded" % (t["exit"], level))
    row = [d for d in res.decisions if d["kind"] == "exit" and d["symbol"] == "SYM00"][0]
    assert row["fill_source"] == "bid"


def test_with_no_recorded_quote_in_the_minute_the_stop_fills_at_its_level():
    from monday.replay import engine as E
    day_bars, history, tape = _day()
    tape[("SYM00", DAY)][FALL_I] = None
    del tape[("SYM00", DAY)][FALL_I]
    res = E.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                         books=[B.BookSpec("V0")])
    t = [t for t in res.trades if t["kind"] == "stop"][0]
    assert t["exit"] == t["stop"]


def test_the_rule_itself():
    bar = {"i": 5, "o": 50.30, "h": 50.30, "l": 49.70, "c": 49.79}
    path = [(300.2, 50.29, 50.30, None), (320.0, 49.80, 49.81, None), (330.0, 49.72, 49.73, None)]
    assert B.stop_fill(bar, 49.88, None, path) == (49.80, "bid")
    # a wide or crossed quote is not one a market sell met
    wide = [(310.0, 49.00, 49.90, None)] + path
    assert B.stop_fill(bar, 49.88, None, wide) == (49.80, "bid")
    assert B.stop_fill(bar, 49.88, None, []) == (49.88, "level")
    assert B.stop_fill(dict(bar, o=49.50), 49.88, None, path) == (49.50, "open")
