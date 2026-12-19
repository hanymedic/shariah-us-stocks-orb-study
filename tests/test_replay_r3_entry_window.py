"""R3: the ten-second entry window starts when the decision is made, not at the candle close.

R3: the entry path passed `(i + 1) * 60.0` as the window start while the decision quote is read at
`(i + 1) * 60 + latency`. The order therefore rested against a path that begins two seconds before the
engine could have sent anything, so an ask that traded in those two seconds filled an order that did not
exist yet.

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


def _run(bars, history, tape=None, books=None, **kw):
    return R.simulate_day(DAY, bars, history, tape=tape or _tape(bars), qqq=bars["QQQ"],
                          books=books or [B.BookSpec("V0")], **kw)


def test_an_ask_only_below_the_limit_before_the_decision_does_not_fill():
    bars, history = _day()
    base = _run(bars, history)
    entry = [e for e in base.entries if e.get("filled")][0]
    i, minute = entry["i"], entry["minute"]
    tape = _tape(bars)
    tape[(SYM, DAY)][minute] = RecordedPath(sorted([
        (minute * 60.0 + 0.5, 99.97, 99.99, None),      # below any limit, but before the decision
        (minute * 60.0 + 2.0, 100.48, 100.50, None),    # the first quote the order could see
        (minute * 60.0 + 5.0, 100.58, 100.60, None),
    ]), None)
    res = _run(bars, history, tape=tape)
    filled = [e for e in res.entries if e.get("symbol") == SYM and e.get("i") == i and e.get("filled")]
    # EA-20: the order now meets the quote standing when the broker has it (the decision quote at
    # +2.0 s, ask 100.50, under its limit), so it fills - but never on the 99.99 that printed before
    # the decision existed
    assert filled, "the marketable order meets the standing ask on arrival"
    assert all(e["fill_price"] >= 100.50 - 1e-9 for e in filled), (
        "an order filled on an ask that traded before the decision was made")
    assert all(e["fill_how"] == "on_arrival" for e in filled)




def test_a_declared_latency_longer_than_the_minute_is_refused_not_clipped():
    """A latency above 60 s cannot be honoured: the window would end before the order was accepted.

    Clipping it to the end of the minute measured the entry against less time than the run declared, and
    said nothing. At the declared 2 s this never fires.
    """
    import pytest
    from monday.replay import books as B
    from monday.replay import engine as R

    bars, history = _day()
    with pytest.raises(ValueError) as e:
        R.simulate_day(DAY, bars, history, tape=_tape(bars), qqq=bars["QQQ"],
                       books=[B.BookSpec("V0")], latency_s=75.0)
    assert "latency" in str(e.value) and "capped" in str(e.value), str(e.value)
