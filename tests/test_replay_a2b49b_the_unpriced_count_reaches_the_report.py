"""A2B-49b: the unpriced-exit count reaches the report and the index, not just the result object.

A2B-49 stopped pricing an exit at the session open and counted it in `res.unresolved_exits` instead - and
nothing read the count, so "counted and reported" was not true: the figure died inside one run's result
object. Refusing to invent a price is only honest if a reader can see how many exits the tape could not pay
for, so the report carries the total, the per-day map and the share of exits, and the index carries the same
block beside its coverage figures.

The results here are real ones from the replay harness, with the counter set on the day's result - the
arithmetic under test is the report's, and a hand-built trade dict would test the fixture instead.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday.replay import books as B, engine as E, index, report
from test_replay_13_5_audit import _short_day_with_an_open_position


def _day_result(day, unresolved):
    d, bars, hist, tape = _short_day_with_an_open_position(day=day)
    res = E.simulate_day(d, bars, hist, tape=tape, qqq=bars.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask")
    res.unresolved_exits = unresolved
    return res


def test_the_report_carries_the_unpriced_exits_per_day_and_as_a_total():
    res = _day_result("2025-11-28", 2)
    doc = report.build([res], meta={})
    got = doc["unresolved_exits"]
    assert got["total"] == 2, got
    assert got["by_day"] == {"2025-11-28": 2}, got["by_day"]
    booked = len(res.trades)
    assert got["share_of_exits_pct"] == pytest.approx(2 / (booked + 2) * 100.0), (
        got["share_of_exits_pct"], booked)


def test_the_index_carries_the_unpriced_exits():
    res = _day_result("2025-11-28", 3)
    doc = index.build([res], meta={"data_source": "sip"}, start_equity=100000.0)
    assert doc["unresolved_exits"]["total"] == 3, doc.get("unresolved_exits")
    assert doc["unresolved_exits"]["by_day"] == {"2025-11-28": 3}


def test_a_run_with_none_carries_zero_and_no_share():
    res = _day_result("2025-11-28", 0)
    doc = report.build([res], meta={})
    assert doc["unresolved_exits"]["total"] == 0
    assert doc["unresolved_exits"]["by_day"] == {}
    assert doc["unresolved_exits"]["share_of_exits_pct"] == 0.0


def test_the_page_prints_the_unpriced_line():
    """A2B-49b's reader, on the rendered page: the count in the doc is worth nothing if nothing prints it."""
    res = _day_result("2025-11-28", 2)
    doc = report.build([res], meta={})
    text = report.render(doc)
    assert "could not be priced" in text, (
        "the page carries no line for the %d unpriced exit(s) in the doc" % (doc["unresolved_exits"]["total"],))
    assert "2" in text.split("could not be priced")[0][-40:], (
        "the line does not carry the count: %r" % (text.split("could not be priced")[0][-60:],))


def test_the_page_says_nothing_when_nothing_was_unpriced():
    res = _day_result("2025-11-28", 0)
    assert "could not be priced" not in report.render(report.build([res], meta={}))


def test_an_exit_priced_from_an_earlier_bar_is_counted_apart_from_an_unpriced_one(monkeypatch):
    """The other half of the question, driven through the exit's price source.

    The flatten minute has no bar for the held symbol, and the quote source is made to answer as it does for
    a name with no recorded tape - nothing for that minute. The exit then takes the last bar before it, which
    is a price the tape could not pay AT the exit's minute, and it is counted in
    `priced_from_earlier_minute`, not in `unresolved_exits`.
    """
    from monday.replay import engine as E

    day, bars, hist, tape = _short_day_with_an_open_position()
    holed = {s: (b[:199] + [None] + b[200:]) if s == "SYM00" else b[:] for s, b in bars.items()}
    real = E._quote_at

    def no_quote_at_the_flatten(source, sym, i, day_open, trigger=False):
        if sym == "SYM00" and i >= 199:
            return None, "missing"
        return real(source, sym, i, day_open, trigger=trigger)
    monkeypatch.setattr(E, "_quote_at", no_quote_at_the_flatten)
    res = E.simulate_day(day, holed, hist, tape=tape, qqq=holed.get("QQQ"),
                         books=[B.BookSpec("V0")], fill_model="ask", session_end_i=209)
    assert getattr(res, "priced_from_earlier_minute", 0) >= 1, (
        "the exit was priced from an earlier bar and nothing counted it")
    assert getattr(res, "unresolved_exits", 0) == 0, "it was priced, so it is not an unpriced exit"
    doc = report.build([res], meta={})
    assert doc["priced_from_earlier_minute"]["total"] >= 1
    assert doc["unresolved_exits"]["total"] == 0
    text = report.render(doc)
    assert "EARLIER minute" in text and "could not be priced at all" not in text
