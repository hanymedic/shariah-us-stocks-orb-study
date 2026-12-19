"""M2-C3: the coverage gate requires the minutes of an entry that fills only in the 20 s window.

SPEC §9.3 and §11: the window the replay rests an order for is the run's declared
`execution.entry_window_sec`, 10 or 20. The gate decided whether an entry filled with a lifetime fixed
at 10 s (`rest_against_path(..., 10.0, ...)`). Under the 20 s lever an order that fills between 10 s
and 20 s is a trade in the run, but the gate counted it as cancelled: it required the cancel window
and not the trade's exit and close minutes, so a covered tape could still price that exit with no
quote. The gate already takes the union over the order-arrival delays so one tape serves every run;
it now takes the union over both windows the same way.

Hand check, decision at bar i = 10, declared latency 2 s, arrival 0.5 s:
    the decision instant is (10 + 1) * 60 + 2 = 662 s; the order reaches the book at 662.5 s
    the decision ask is 10.00 (quote at 661 s); the standard limit is ceil(10.00 + 0.003) = 10.01
    the ask is 10.50 at 662.2 s (so nothing fills on arrival) and 10.00 again at 676.0 s
    10 s window: ends at 672.5 s  -> cancelled
    20 s window: ends at 682.5 s  -> filled at 10.00 at 676.0 s (13.5 s after arrival)
So the exit minute 30 and its close read 31 must be required, beside the cancel minutes 12 and 13.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as books_mod      # noqa: E402
from monday.replay import tape_coverage as TC     # noqa: E402

SYM = "AAA"


def _q(t, ask):
    return [t, round(ask - 0.01, 2), ask, ask]


TAPE = {SYM: {"10": [_q(605.0, 10.00)],
              "11": [_q(661.0, 10.00), _q(662.2, 10.50), _q(676.0, 10.00)],
              "12": [_q(725.0, 10.00)], "13": [_q(785.0, 10.00)],
              "30": [_q(1805.0, 10.00)], "31": [_q(1865.0, 10.00)]}}


def test_the_twenty_second_window_fills_where_the_ten_second_one_cancels():
    ten = TC.fill_outcomes(TAPE, SYM, 10, latency_s=2.0, arrival_s=0.5, window_s=10.0)[0]
    twenty = TC.fill_outcomes(TAPE, SYM, 10, latency_s=2.0, arrival_s=0.5, window_s=20.0)[0]
    assert ten["limit"] == 10.01 and ten["filled"] is False, ten
    assert twenty["filled"] is True and twenty["fill_price"] == 10.00, twenty


def test_the_gate_requires_the_exit_of_a_trade_that_fills_only_at_twenty_seconds(monkeypatch):
    monkeypatch.setattr(TC, "entry_requirement",
                        lambda *a, **k: {SYM: {10: TC.DECISION, 11: TC.FILL}})
    monkeypatch.setattr(TC, "exit_reads",
                        lambda bars, i, price, spec, flat_i, atr=None, k=None:
                        {30: TC.exit_role(spec.name), 31: TC.close_role(spec.name)})
    bars = [{"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": 100} for i in range(60)]
    book = [b for b in books_mod.all_books() if not getattr(b, "widened", False)][0]
    r = TC.check_day("2024-03-04", {SYM: bars}, {}, None, TAPE, flat_i=50, books=[book],
                     latency_s=2.0, arrivals=(0.5,))
    required = {row["minute"] for row in r["rows"]}
    assert {30, 31} <= required, ("a trade the 20 s run makes has no exit requirement", required)
    assert {12, 13} <= required, required      # the 10 s run cancels it: its window is required too
    assert r["trades"] == 1, r
