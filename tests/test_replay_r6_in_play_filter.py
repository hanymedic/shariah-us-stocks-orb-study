"""R6: V1 and V4 never trade without their filter, and a day that cannot build it says so.


R6: `if i == 5 and in_play is None and relvol_base` only built the in-play set when bar 5 was there. A
day whose 09:35 bar is missing, or whose relative-volume base is empty, left `in_play` None, and the
filter line then let every name through: V1 and V4 silently became V0 for the day with nothing recording
it.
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


def test_an_empty_relative_volume_base_gives_v1_no_trades_and_a_data_gap_row():
    bars, history = _day()
    res = _run(bars, history, books=[B.BookSpec("V0"), B.BookSpec("V1")], relvol_base={})
    assert not [t for t in res.trades if t.get("book") == "V1"], "V1 traded without its filter"
    gaps = [r for r in res.decisions if r.get("kind") == "data_gap" and r.get("reason") == "no_in_play_set"]
    assert gaps, "the day traded V1 unfiltered and nothing recorded why"
