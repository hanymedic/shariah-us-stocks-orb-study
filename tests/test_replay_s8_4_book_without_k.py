"""SPEC v09 §8.4: a book with `stop: "atr"` and no multiplier takes no entries.

"It logs `book_parameter_missing` and returns before the entry loop until the calibration produces
k. A null multiplier never means 1.0." Live (monday/books.py on_minute) refuses exactly so. The
replay's `stop_for` fell back to the 0.65% stop when k was missing, and the ATR book entered on it:
V2 and V4 traded as V0 and V3 under their own names, with nothing in the record to say so.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B  # noqa: E402
from monday.replay import engine as E  # noqa: E402


def _bars():
    from monday.replay import synth
    day_bars = synth.make_day(seed=11, symbols=2)
    for sym in ("SYM00", "SYM01"):
        px = 50.0
        for b in day_bars[sym]:
            o = px
            px = px * 1.0002
            b["o"], b["c"], b["h"], b["l"] = o, px, max(o, px), min(o, px)
            b["v"] = 40000 if 20 <= b["i"] < 24 else 2000
    for b in day_bars["QQQ"]:
        b["o"] = b["c"] = b["h"] = b["l"] = 400.0
    return day_bars, synth.make_history(days=20, symbols=2)


def _run(k):
    day_bars, history = _bars()
    return E.simulate_day("2025-10-02", day_bars, history, qqq=day_bars["QQQ"], k=k,
                          books=[B.BookSpec("V0"), B.BookSpec("V2", stop_mode="atr")])


def test_an_atr_book_without_k_takes_no_entries_and_says_so_once():
    res = _run(k=None)
    # the control: the same signals reach V0, so the day had entries to take
    assert [e for e in res.entries if e["book"] == "V0" and e["filled"]]
    assert not [e for e in res.entries if e["book"] == "V2"], (
        "V2 has no k and still tried entries: a missing multiplier became the 0.65% stop")
    assert not res.trades_for("V2")
    assert not [d for d in res.decisions if d.get("book") == "V2" and d["kind"] == "entry_filled"]
    missing = [d for d in res.decisions if d["kind"] == "book_parameter_missing"]
    assert [d["book"] for d in missing] == ["V2"], missing          # once per book per day
    assert missing[0]["parameter"] == "atr_mult"


def test_with_k_the_atr_book_enters():
    res = _run(k=1.0)
    assert [e for e in res.entries if e["book"] == "V2" and e["filled"]]
    assert not [d for d in res.decisions if d["kind"] == "book_parameter_missing"]


def test_parameter_missing_names_only_an_atr_book_without_k():
    assert B.parameter_missing(B.BookSpec("V2", stop_mode="atr"), None) == "atr_mult"
    assert B.parameter_missing(B.BookSpec("V2", stop_mode="atr"), 0) == "atr_mult"
    assert B.parameter_missing(B.BookSpec("V2", stop_mode="atr"), 1.3) is None
    assert B.parameter_missing(B.BookSpec("V0"), None) is None
