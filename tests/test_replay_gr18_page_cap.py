"""GR-18: a quote request that hits its page cap is a failed window, never an empty one.

The reviewer's finding (13 Dec 2026): `tape_fetcher.py` stopped at 40 pages with a token still
present and returned as if the window were answered, so `_note_empty` recorded the minutes past
the cap as "asked and came back empty". Rows arrive oldest first, so the minutes lost are the later
ones - the exit minutes of a long hold on the busiest names.

Part two, from the box rather than the reviewer: the notes the old fetcher already wrote for capped
windows are in the tape, and a corrected gate would read them as feed-empty and never ask again. So
the note now carries WHY a minute is empty, and a pre-fix note with no reason is distrusted: its
minutes go back on the pull list.

These tests fail at dbb8900 and pass after the fix.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B              # noqa: E402
from monday.replay import synth                   # noqa: E402
from monday.replay import tape_coverage as TC     # noqa: E402
from monday.replay import tape_fetcher as TF      # noqa: E402

DAY = "2025-02-02"
I = 10


def _tape(minute_11, decision_minute=True):
    per = {11: minute_11}
    if decision_minute:
        per[10] = [[655.0, 99.99, 100.00, None]]
    return {"AAA": per}


def _gate(monkeypatch, tape, books, latency_s=2.0, empty=None):
    day_bars = {"AAA": synth.walk(minutes=390, start=50.0, trend=0.0005, seed=3),
                "QQQ": synth.walk(minutes=390, start=400.0, trend=0.0001, seed=9)}
    monkeypatch.setattr(TC, "entry_requirement",
                        lambda *a, **k: {"AAA": {I: TC.DECISION, I + 1: TC.FILL}})
    return TC.check_day(DAY, day_bars, {}, day_bars["QQQ"], tape, flat_i=300, books=books,
                        latency_s=latency_s, empty=empty)


class _Paged:
    """A quote source that serves `pages` pages and always holds another token."""

    def __init__(self, pages=41, rows=False):
        self.pages, self.rows, self.calls = pages, rows, 0

    def _once(self, params, attempt=0):
        self.calls += 1
        got = {"AAA": [{"t": "2025-02-02T14:40:01Z", "bp": 1.0, "ap": 1.1}]} if self.rows else {}
        return {"quotes": got, "next_page_token": "tok-%d" % self.calls}


def _store(tmp_path):
    """One session with spiking names, 20 prior sessions behind it, and one of its names."""
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    names = ["2025-01-%02d" % d for d in range(1, 21)] + [DAY]
    json.dump(names, open(os.path.join(root, "days.json"), "w"))
    for n, d in enumerate(names):
        json.dump(synth.make_day(seed=n + 1, symbols=2, spike=2.2 if d == DAY else 1.0),
                  open(os.path.join(root, "bars", "%s.json" % d), "w"))
    sym = sorted(s for s in synth.make_day(seed=1, symbols=2) if s != "QQQ")[0]
    return root, sym


def test_a_quote_request_that_hits_the_page_cap_is_a_failure_not_an_answer():
    src = TF.AlpacaQuotes("k", "s", log=lambda *a: None)
    src._once = _Paged(pages=41)._once
    with pytest.raises(TF.PageCapReached):
        src.quotes(["AAA"], "2025-02-02T14:40:00Z", "2025-02-02T14:41:00Z", max_pages=40)


def test_a_complete_quote_read_is_not_a_failure():
    src = TF.AlpacaQuotes("k", "s", log=lambda *a: None)
    calls = {"n": 0}

    def once(params, attempt=0):
        calls["n"] += 1
        return {"quotes": {"AAA": []}, "next_page_token": None}

    src._once = once
    assert src.quotes(["AAA"], "2025-02-02T14:40:00Z", "2025-02-02T14:41:00Z") == {"AAA": []}
    assert calls["n"] == 1


def test_a_capped_window_is_in_failed_symbols_and_not_in_the_empty_note(tmp_path):
    """The reviewer's test: a source that serves 41 pages."""
    store, sym = _store(tmp_path)
    out = str(tmp_path / "out")
    src = TF.AlpacaQuotes("k", "s", log=lambda *a: None)
    src._once = _Paged(pages=41)._once
    state = {}
    res = TF.fetch_day(DAY, store, src, out, state, log=lambda *a: None,
                       pull={sym: {10, 11}})
    assert res["refused"] == 1, res
    assert sym not in (state.get(DAY) or {}).get("done", []), "a capped window was marked done"
    note = json.load(open(os.path.join(out, "tape-empty", "%s.json" % DAY)))
    assert sym not in (note.get("empty") or {}), (
        "a window that stopped at the page cap was written as feed-empty: %s" % (note,))
    assert note["failed"][sym]["10"]["reason"] == TF.REASON_CAPPED


def test_a_capped_window_is_asked_again_and_logged(tmp_path):
    store, sym = _store(tmp_path)
    out = str(tmp_path / "out")
    src = TF.AlpacaQuotes("k", "s", log=lambda *a: None)
    src._once = _Paged(pages=41)._once
    lines = []
    TF.fetch_day(DAY, store, src, out, {}, log=lines.append, pull={sym: {10}})
    assert any("cap" in line.lower() for line in lines), lines


def test_the_empty_note_carries_why_a_minute_is_empty(tmp_path):
    """A real empty answer is `no_rows`; the note says so, so it cannot be read as a cap."""
    store, sym = _store(tmp_path)

    class Nothing:
        def quotes(self, symbols, start_iso, end_iso, **_kw):
            return {}

    out = str(tmp_path / "out")
    TF.fetch_day(DAY, store, Nothing(), out, {}, log=lambda *a: None, pull={sym: {10}})
    note = json.load(open(os.path.join(out, "tape-empty", "%s.json" % DAY)))
    assert note["version"] == TF.EMPTY_NOTE_VERSION
    assert note["empty"][sym]["10"]["reason"] == TF.REASON_NO_ROWS
    assert note["empty"][sym]["10"]["attempts"] == 1


def test_a_pre_fix_empty_note_is_distrusted_and_its_minute_is_asked_again(monkeypatch):
    """The tape we have was written by the buggy path, so a note with no reason cannot be trusted.

    A pre-fix note recorded the minutes past a page cap as "asked and came back empty". Reading it
    as an empty answer would leave the hole in the gate's blind spot forever, so a reason-less note
    is a gap: the minute is named in the pull list and pulled again.
    """
    tape = _tape([[660.5, 99.99, 100.10, None],
                  [662.0, 99.99, 100.00, None],
                  [665.0, 99.99, 100.04, None]], decision_minute=False)
    legacy = {"AAA": {str(I): 3}}                     # the old shape: attempts and nothing else
    result = _gate(monkeypatch, tape, [B.BookSpec("V0")], empty=TC.load_empty_from(legacy))
    gaps = [row["minute"] for row in result["gaps"]]
    assert I in gaps, (
        "a minute the pre-fix note called empty was treated as answered: gaps %s, blank %s"
        % (gaps, [row["minute"] for row in result["blank"]]))
    assert not [row for row in result["blank"] if row["minute"] == I]


def test_a_reasoned_empty_note_is_still_recorded_apart_from_never_pulled(monkeypatch):
    tape = _tape([[660.5, 99.99, 100.10, None],
                  [662.0, 99.99, 100.00, None],
                  [665.0, 99.99, 100.04, None]], decision_minute=False)
    note = {"version": TF.EMPTY_NOTE_VERSION,
            "empty": {"AAA": {str(I): {"attempts": 3, "reason": TF.REASON_NO_ROWS}}},
            "failed": {}}
    result = _gate(monkeypatch, tape, [B.BookSpec("V0")], empty=TC.load_empty_from(note))
    assert [row["minute"] for row in result["blank"]] == [I]
    assert not [row for row in result["gaps"] if row["minute"] == I]


def test_a_capped_note_is_never_counted_as_empty(monkeypatch):
    tape = _tape([[660.5, 99.99, 100.10, None],
                  [662.0, 99.99, 100.00, None],
                  [665.0, 99.99, 100.04, None]], decision_minute=False)
    note = {"version": TF.EMPTY_NOTE_VERSION, "empty": {},
            "failed": {"AAA": {str(I): {"attempts": 2, "reason": TF.REASON_CAPPED}}}}
    result = _gate(monkeypatch, tape, [B.BookSpec("V0")], empty=TC.load_empty_from(note))
    assert I in [row["minute"] for row in result["gaps"]]
    assert not result["blank"]
