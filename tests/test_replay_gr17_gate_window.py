"""GR-17: the coverage gate must start the resting window where the engine does.

The reviewer's finding (13 Dec 2026): `tape_coverage.py:174-197` started the fill window at the
candle close, while the engine since R3 starts it at the close plus the declared decision latency.
So the gate required exit minutes for trades the run cancels, and cancel minutes for trades the run
fills, and "zero not pulled" was measured against the wrong requirement.

These tests fail at dbb8900 and pass after the fix.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B              # noqa: E402
from monday.replay import synth                   # noqa: E402
from monday.replay import tape_coverage as TC     # noqa: E402

DAY = "2025-02-02"
# bar 10 is the signal bar; the order rests in minute 11, and the decision is at 11*60 + 2 s
I = 10


def _day_bars():
    return {"AAA": synth.walk(minutes=390, start=50.0, trend=0.0005, seed=3),
            "QQQ": synth.walk(minutes=390, start=400.0, trend=0.0001, seed=9)}


def _tape(minute_11, decision_minute=True):
    """The given path in the resting minute, and optionally a quote in bar 10's own minute."""
    per = {11: minute_11}
    if decision_minute:
        per[10] = [[655.0, 99.99, 100.00, None]]
    return {"AAA": per}


def _gate(monkeypatch, tape, books, latency_s=2.0, empty=None):
    """check_day with the entry requirement fixed, so the window and the roles are what is tested."""
    day_bars = _day_bars()
    monkeypatch.setattr(TC, "entry_requirement",
                        lambda *a, **k: {"AAA": {I: TC.DECISION, I + 1: TC.FILL}})
    # EA-20: one arrival delay, the headline, so the window and the roles of one run are tested; the
    # union over the sensitivity runs has its own test
    from monday.replay import engine as R
    return TC.check_day(DAY, day_bars, {}, day_bars["QQQ"], tape, flat_i=300, books=books,
                        latency_s=latency_s, empty=empty, arrivals=(R.ORDER_ARRIVAL_S,))


def _roles(result):
    return [(row["minute"], row["role"]) for row in result["rows"]]


def test_the_gate_starts_the_fill_window_where_the_engine_starts_it():
    """The reviewer's test: an ask that touches the limit only between the close and close + 2 s.

    The engine's order reaches the book at the close plus the declared latency (R3), so that ask
    cannot fill it. A gate that starts at the close fills the trade and then requires its exit
    minutes instead of the cancel minutes the run will read.
    """
    tape = _tape([[660.5, 99.99, 100.01, None],       # inside the two seconds after the close
                  [662.0, 99.99, 100.00, None],       # the decision quote
                  [665.0, 99.99, 100.10, None]])      # after it: away from the limit
    assert TC.fill_record(tape, "AAA", I, 2.0)["filled"] is False, (
        "the gate filled on an ask that traded before the engine could have sent the order")
    # and the fixture really does touch the limit before the latency: at zero it fills
    assert TC.fill_record(tape, "AAA", I, 0.0)["filled"] is True


def test_the_gate_requires_the_cancel_minutes_the_run_reads(monkeypatch):
    # EA-20: the ask runs past the limit 0.2 s after the decision, before the order reaches the
    # broker, so the order rests and is cancelled
    tape = _tape([[660.5, 99.99, 100.01, None],
                  [662.0, 99.99, 100.00, None],
                  [662.2, 99.99, 100.10, None],
                  [665.0, 99.99, 100.10, None]])
    result = _gate(monkeypatch, tape, [B.BookSpec("V0")])
    roles = dict(_roles(result))
    assert roles.get(I + 2) == TC.CANCEL and roles.get(I + 3) == TC.CANCEL, (
        "the gate required %s; the run cancels this entry and reads minutes %d and %d"
        % (sorted(roles.items()), I + 2, I + 3))
    assert not [row for row in result["rows"]
                if row["role"] not in (TC.DECISION, TC.FILL, TC.CANCEL)]


def test_a_widened_fill_keeps_the_standard_books_cancel_minutes(monkeypatch):
    """V5's widened offset can fill where the standard one does not; both outcomes are required.

    The old gate returned the first fill it found, so a widened-only fill dropped the standard
    books' cancel minutes and the run then priced nothing for them.
    """
    tape = _tape([[660.5, 99.99, 100.10, None],
                  [662.0, 99.99, 100.00, None],
                  [662.2, 99.99, 100.04, None],       # EA-20: before the order arrives
                  [665.0, 99.99, 100.04, None]])      # between the standard and widened limits
    result = _gate(monkeypatch, tape, [B.BookSpec("V0"), B.BookSpec("V5", widened=True)])
    roles = _roles(result)
    assert (I + 2, TC.CANCEL) in roles and (I + 3, TC.CANCEL) in roles, (
        "the standard book does not fill here, so its cancel window is required: %s" % (roles,))
    seen = [role for row in result["rows"] for role in row["roles"]]
    assert any(role.startswith("exit.V5") for role in seen), (
        "V5 fills on the widened offset, so its exit minutes are required: %s" % (roles,))
    assert not any(role.startswith("exit.V0") for role in seen)


def test_a_minute_two_roles_read_keeps_both_roles(monkeypatch):
    """A minute can be a cancel minute and a book's close read at once; the row must say so."""
    tape = _tape([[660.5, 99.99, 100.10, None],
                  [662.0, 99.99, 100.00, None],
                  [662.2, 99.99, 100.04, None],       # EA-20: before the order arrives
                  [665.0, 99.99, 100.04, None]])
    result = _gate(monkeypatch, tape, [B.BookSpec("V0"), B.BookSpec("V5", widened=True)])
    shared = [row for row in result["rows"] if row["minute"] == I + 2]
    assert shared, result["rows"]
    assert set(shared[0]["roles"]) >= {TC.CANCEL, TC.close_role("V5")}, shared[0]
