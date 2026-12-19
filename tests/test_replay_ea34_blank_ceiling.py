"""EA-34: "empty after two retries" means three attempts, and the owner's ceiling is enforced.

On main, a minute was classed empty after its second attempt (one retry), and no ceiling on empty
minutes existed, so the gate passed whatever share of the tape was empty. The owner's answer 7:
1% of the run's trades or a ceiling on the minutes the gate requires, above which the run stops.
The minutes ceiling moved from 0.1% to 0.5% on 14 December 2026 (tape_coverage.BLANK_MINUTES_CEILING,
with the move recorded beside the constant); these tests are written against the constant, and the
over-ceiling case empties enough minutes to clear the ceiling that is in force.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_coverage as TC   # noqa: E402
from monday.replay import tape_fetcher as TF    # noqa: E402
from test_replay_tape_coverage import DAY, _fetch   # noqa: E402


def _empty_one(out, attempts):
    return _empty_many(out, 1, attempts)[0]


def _empty_many(out, n, attempts):
    """Take the first n minutes of one symbol off the tape and record each as an empty answer."""
    tape_path = os.path.join(out, "tape", "%s.json" % DAY)
    tape = json.load(open(tape_path))
    sym = sorted(tape)[0]
    minutes = sorted(int(m) for m in tape[sym])[:n]
    for minute in minutes:
        tape[sym].pop(str(minute))
    json.dump(tape, open(tape_path, "w"))
    empty_path = os.path.join(out, "tape-empty", "%s.json" % DAY)
    os.makedirs(os.path.dirname(empty_path), exist_ok=True)
    json.dump({"version": TF.EMPTY_NOTE_VERSION,
               "empty": {sym: {str(m): {"attempts": attempts, "reason": TF.REASON_NO_ROWS}
                               for m in minutes}},
               "failed": {}}, open(empty_path, "w"))
    return [(sym, m) for m in minutes]


def test_two_attempts_are_one_retry_and_the_minute_is_pulled_again(tmp_path):
    store, out = _fetch(tmp_path)
    sym, minute = _empty_one(out, attempts=2)
    doc = TC.run(store, out, [DAY])
    assert not [r for r in doc["empty"]["rows"] if r["symbol"] == sym and r["minute"] == minute]
    assert [r for r in doc["entry"]["rows"] if r["symbol"] == sym and r["minute"] == minute]


def test_an_empty_share_over_the_owner_ceiling_fails_the_gate(tmp_path):
    # Changed 2026-12-14: one empty minute on this one-day fixture is 0.146% of the minutes the gate
    # requires - over the 0.1% ceiling this test was written against, and under the 0.5% the owner set
    # on 14 December. The premise is now built rather than assumed: enough minutes are emptied to clear
    # the ceiling in force, whatever it is.
    store, out = _fetch(tmp_path)
    _empty_one(out, attempts=3)
    one_share = TC.run(store, out, [DAY])["empty"]["minutes_share"]
    n = int(TC.BLANK_MINUTES_CEILING / one_share) + 2
    store, out = _fetch(tmp_path / "over")
    _empty_many(out, n, attempts=3)
    doc = TC.run(store, out, [DAY])
    assert doc["empty"]["count"] == n
    assert doc["empty"]["minutes_share"] > TC.BLANK_MINUTES_CEILING, (n, doc["empty"]["minutes_share"])
    assert doc["empty"]["over_ceiling"] is True and doc["verdict"] == "fail"
    assert "CEILING" in TC.summary_line(doc)


def test_under_the_ceiling_the_empty_minutes_are_recorded_and_the_gate_passes(tmp_path):
    store, out = _fetch(tmp_path)
    _empty_one(out, attempts=3)
    orig = (TC.BLANK_MINUTES_CEILING, TC.BLANK_TRADES_CEILING)
    try:
        TC.BLANK_MINUTES_CEILING = TC.BLANK_TRADES_CEILING = 1.0
        doc = TC.run(store, out, [DAY])
    finally:
        TC.BLANK_MINUTES_CEILING, TC.BLANK_TRADES_CEILING = orig
    assert doc["empty"]["count"] == 1 and doc["empty"]["over_ceiling"] is False
