"""R1: an exit is not taken on the signal bar, before the order exists.

The day loop decides an entry at the close of bar `i` and fills it in minute `i + 1`, storing
`entry_minute = i + 1` and `entry_bar = i`. The exits loop then ran in the same iteration, on bar
`i`, guarded by `pos["entry_bar"] > i` - which is `i > i`, false - so the signal candle was
evaluated as if the position had existed while it traded. A wide signal bar therefore booked a stop
the position never had.

The fixture is the one the books' wiring tests use: a steady rise that clears the opening range, and
a recorded ask path whose ask is two dollars above the bar so the fill and the decision ask differ.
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


def _day():
    bars = synth.make_day(seed=4, symbols=1, minutes=60, trend=0.0004, spike=3.0)
    return bars, synth.make_history(days=20, symbols=1)


def _tape(bars, day=DAY, sym="SYM00"):
    tape = {}
    for b in bars[sym]:
        i = b["i"]
        ask = b["c"] + 2.0
        fill = b["c"] - 0.02
        tape.setdefault((sym, day), {})[i] = RecordedPath(sorted([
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


def _entry_and_stop(bars, history):
    """The fixture's first filled entry, and the stop its fill price implies."""
    res = _run(bars, history)
    entry = [e for e in res.entries if e.get("filled")][0]
    stop = B.stop_for(B.BOOKS[0], B.paid_price(entry["fill_price"]))
    return entry, stop


def test_the_fixture_fills_one_entry_and_that_entry_survives_to_its_target():
    """Guard: without this the R1 test could pass because nothing ever filled."""
    bars, history = _day()
    res = _run(bars, history)
    filled = [e for e in res.entries if e.get("filled")]
    assert len(filled) == 1, filled
    assert res.trades and res.trades[0]["kind"] == "target"


def test_an_exit_is_not_taken_on_the_signal_bar():
    """A signal bar whose low is under the stop must not stop a position that did not exist yet.

    The bar the entry was decided on traded before the order was sent. Its low is moved below the
    fill's stop, and every bar from the fill minute on is kept above it, so a stop can only come
    from the signal bar itself - which is the defect.
    """
    bars, history = _day()
    entry, stop = _entry_and_stop(bars, history)
    i = entry["i"]                       # the signal bar; the fill is in minute i + 1

    bars["SYM00"][i]["l"] = round(stop - 0.10, 4)          # a wide signal bar, below the stop
    for b in bars["SYM00"][i + 1:]:
        b["l"] = round(max(b["l"], stop + 0.05), 4)        # and nothing after the fill reaches it

    res = _run(bars, history)
    exits = [t for t in res.trades if t["symbol"] == "SYM00"]
    assert exits, "the entry must still fill, or this proves nothing"
    early = [t for t in exits if t["exit_i"] <= i]
    assert not early, (
        "an exit was booked on or before the signal bar %d, before the order existed: %r"
        % (i, [(t["exit_i"], t["kind"]) for t in early]))
    for t in exits:
        assert t["exit_i"] >= entry["minute"], t
