"""R2: the fill-minute rule is applied to the fill minute, not to the bar after it.

The day loop decided an entry at the close of bar `i` and filled it in minute `i + 1`. It then set
`on_entry_bar = (pos["entry_minute"] + 1 == i)`, which is true one bar LATE: on the second bar after
the fill the target was suppressed, so a genuine target on the first full bar was thrown away, while
on the fill minute itself both levels were tested against the whole bar - a high from before the fill
could book a target that was never available, and a low from before the fill booked a stop that was
not counted among the ambiguous minutes.

SPEC §7 (CL-11): an exit inside the fill minute is allowed, on prices after the moment of the fill
only; with only a candle, if it cannot be told whether the low came before or after the fill, the
minute counts as a stop and is counted among the ambiguous minutes. The tape is not used for this:
the conservative rule applies on every day, so the five-year figure does not depend on tape coverage.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as R         # noqa: E402
from monday.replay import synth               # noqa: E402
from monday.replay.quote_source import RecordedPath   # noqa: E402

DAY = "2025-02-02"
SYM = "SYM00"


def _day():
    bars = synth.make_day(seed=4, symbols=1, minutes=60, trend=0.0004, spike=3.0)
    return bars, synth.make_history(days=20, symbols=1)


def _tape(bars, day=DAY):
    tape = {}
    for b in bars[SYM]:
        i = b["i"]
        ask = b["c"] + 2.0
        fill = b["c"] - 0.02
        tape.setdefault((SYM, day), {})[i] = RecordedPath(sorted([
            (i * 60.0 + 59.0, ask - 0.02, ask, None),
            (i * 60.0 + 3.0, fill - 0.02, fill, None)]), None)
    for b in bars["QQQ"]:
        tape.setdefault(("QQQ", day), {})[b["i"]] = RecordedPath(
            [(b["i"] * 60.0 + 55.0, b["c"] - 0.01, b["c"], None)], None)
    return tape


def _run(bars, history, day=DAY):
    # EA-20: the fixture's fill ask prints 1 s after the decision; a 1.5 s arrival meets it there
    return R.simulate_day(day, bars, history, tape=_tape(bars, day), qqq=bars["QQQ"],
                          books=[B.BookSpec("V0")], arrival_s=1.5)


def _levels(bars, history):
    """The fixture's first filled entry, and the stop and target its fill price implies."""
    res = _run(bars, history)
    entry = [e for e in res.entries if e.get("filled")][0]
    paid = B.paid_price(entry["fill_price"])
    return entry, B.stop_for(B.BOOKS[0], paid), B.target_for(B.BOOKS[0], paid)


def test_the_fixture_fills_one_entry():
    bars, history = _day()
    res = _run(bars, history)
    assert len([e for e in res.entries if e.get("filled")]) == 1
    assert res.trades


def test_a_target_reached_on_the_first_full_bar_after_the_fill_is_taken():
    """The first full bar after the fill is where the target becomes reachable, and it is taken."""
    bars, history = _day()
    entry, stop, target = _levels(bars, history)
    fill_i = entry["minute"]                 # the bar that contains the fill
    first_full = fill_i + 1

    bars[SYM][fill_i]["h"] = round(stop + 0.05, 4)        # the fill bar does not reach the target
    bars[SYM][fill_i]["l"] = round(stop + 0.05, 4)
    bars[SYM][first_full]["h"] = round(target + 0.20, 4)  # the first full bar does
    for b in bars[SYM][first_full + 1:]:
        b["h"] = round(min(b["h"], target - 0.20), 4)
        b["l"] = round(max(b["l"], stop + 0.05), 4)

    res = _run(bars, history)
    kinds = [(t["exit_i"], t["kind"]) for t in res.trades if t["symbol"] == SYM]
    assert (first_full, "target") in kinds, (
        "the target on the first full bar after the fill (%d) was not taken: %r" % (first_full, kinds))


def test_a_high_on_the_fill_bar_books_no_target():
    """A high on the fill bar may have printed before the fill, so it cannot book a target."""
    bars, history = _day()
    entry, stop, target = _levels(bars, history)
    fill_i = entry["minute"]

    bars[SYM][fill_i]["h"] = round(target + 0.20, 4)      # above the target, but on the fill bar
    bars[SYM][fill_i]["l"] = round(stop + 0.05, 4)
    for b in bars[SYM][fill_i + 1:]:
        b["h"] = round(min(b["h"], target - 0.20), 4)
        b["l"] = round(max(b["l"], stop + 0.05), 4)

    res = _run(bars, history)
    early = [(t["exit_i"], t["kind"]) for t in res.trades
             if t["symbol"] == SYM and t["kind"] == "target" and t["exit_i"] <= fill_i]
    assert not early, "a high on the fill bar booked a target the position never had: %r" % (early,)


def test_a_low_on_the_fill_bar_books_a_stop_and_counts_it_ambiguous():
    """A stop on the fill bar is allowed, and it is counted among the ambiguous minutes (§7 CL-11)."""
    bars, history = _day()
    entry, stop, target = _levels(bars, history)
    fill_i = entry["minute"]

    bars[SYM][fill_i]["l"] = round(stop - 0.20, 4)        # under the stop, on the fill bar only
    bars[SYM][fill_i]["h"] = round(stop + 0.05, 4)
    for b in bars[SYM][fill_i + 1:]:
        b["l"] = round(max(b["l"], stop + 0.05), 4)
        b["h"] = round(min(b["h"], target - 0.20), 4)

    res = _run(bars, history)
    stops = [t for t in res.trades if t["symbol"] == SYM and t["kind"] == "stop"]
    assert stops, "a low under the stop on the fill bar must still stop the position"
    t = stops[0]
    assert t["exit_i"] == fill_i, (t["exit_i"], fill_i)
    assert t["ambiguous"] is True, "the fill minute cannot be resolved, so it counts as ambiguous"
    assert res.ambiguous >= 1
