"""M2-C1: a decision that cannot be priced marks itself, and not the trade before it, as blank.

SPEC §11.11: "1% of the trades that touch an empty minute". check_day keeps, for each decision, the
set of minutes that decision needs, and counts the decision in `trades_blank` when that set meets a
minute that came back empty. The helper that records a requirement was re-bound inside the loop with
the previous decision's set as its default argument, so a later decision whose ask minute could not be
obtained wrote ITS minutes into the EARLIER trade's set as well: the earlier trade, whose own minutes
were all on the tape, was counted as touching a blank minute, and the same blank was counted twice.

Hand check (one symbol, two decisions, one book):
    decision at i=20: fills; its minutes are 20, 21 (entry) and 25, 26 (exit, close). All on the tape.
    decision at i=40: no quote at the decision instant (minute 41) nor in the minute before (40),
                      and both are noted empty after three attempts -> pending_blank.
    trades       = 2   (the filled one, and the blank decision, which §11.11 counts against the ceiling)
    trades_blank = 1   (only the decision at 40 touches a blank minute)
    trades_share = 1 / 2 = 0.5
The defect gave trades_blank = 2 and trades_share = 1.0.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as books_mod      # noqa: E402
from monday.replay import tape_coverage as TC     # noqa: E402

SYM = "AAA"


def _quote(m, sec, ask):
    return [m * 60.0 + sec, round(ask - 0.01, 2), ask, ask]


def _day(monkeypatch):
    # two qualifying decisions, chosen by hand rather than by the conditions
    monkeypatch.setattr(TC, "entry_requirement",
                        lambda *a, **k: {SYM: {20: TC.DECISION, 21: TC.FILL,
                                               40: TC.DECISION, 41: TC.FILL}})
    # the exit walk is not what this test is about: the filled trade exits at 25, read again at 26
    monkeypatch.setattr(TC, "exit_reads",
                        lambda bars, i, price, spec, flat_i, atr=None, k=None:
                        {25: TC.exit_role(spec.name), 26: TC.close_role(spec.name)})
    bars = [{"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 100} for i in range(60)]
    # every minute the first decision needs holds a quote at 10.00, so it fills on arrival
    tape = {SYM: {str(m): [_quote(m, 1.0, 10.00), _quote(m, 30.0, 10.00)]
                  for m in (20, 21, 22, 23, 25, 26)}}
    empty = {SYM: {40: {"attempts": TC.RETRY_AFTER, "reason": TC.REASON_NO_ROWS},
                   41: {"attempts": TC.RETRY_AFTER, "reason": TC.REASON_NO_ROWS}}}
    book = books_mod.all_books()[0]
    return TC.check_day("2024-03-04", {SYM: bars}, {}, None, tape, flat_i=50, books=[book],
                        latency_s=2.0, empty=empty, arrivals=(0.5,))


def test_the_blank_decision_is_one_trade_touching_a_blank_minute(monkeypatch):
    r = _day(monkeypatch)
    assert r["pending_blank"] == 1, r
    assert r["trades"] == 2, r
    assert r["trades_blank"] == 1, (
        "the decision at 40 wrote its blank minutes into the trade at 20, which touches none: %r" % r)


def test_the_blank_minutes_are_counted_once(monkeypatch):
    r = _day(monkeypatch)
    blank = sorted((b["symbol"], b["minute"]) for b in r["blank"])
    assert blank == [(SYM, 40), (SYM, 41)], blank
