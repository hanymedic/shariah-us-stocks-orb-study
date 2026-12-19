"""PB: a decision whose ask minute cannot be obtained is a blank under the owner's ceiling.

SPEC §11.11 and decision 31: "A minute that cannot be obtained is a blank row, not a pending trade ...
the trade is counted in `pending_blank` and the minute is recorded as blank. It stays visible and still
counts against the ceiling; what changes is that it no longer blocks a shard from passing." The gate
counted the trade in `pending_blank` and nowhere else: it was outside `trades` and `trades_blank`, so
the 1% trades ceiling never saw it. §11.11 also says no test asserted the counter; this one does.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import engine as E           # noqa: E402
from monday.replay import tape_coverage as TC   # noqa: E402
from monday.replay import tape_fetcher as TF    # noqa: E402
from test_replay_tape_coverage import DAY, _fetch   # noqa: E402


def _blank_one_decision(tmp_path):
    """Empty the two minutes one decision's ask reads, and note each empty after three attempts."""
    store, out = _fetch(tmp_path)
    pull = str(tmp_path / "pull.jsonl")
    TC.run(store, out, [DAY], pull_list_path=pull)
    rows = [json.loads(line) for line in open(pull)]
    decisions = {}
    for r in rows:
        if TC.DECISION in r["roles"]:
            decisions.setdefault(r["symbol"], set()).add(int(r["minute"]))
    sym = sorted(decisions)[0]
    # a decision with no decision one minute earlier, so emptying its minutes leaves no other one
    # waiting on a minute the notes do not answer
    i = next(m for m in sorted(decisions[sym]) if m - 1 not in decisions[sym]
             and m + 1 not in decisions[sym])
    dminute = int(E.entry_window_start_s(i, E.DECISION_LATENCY_S) // 60)
    gone = [dminute, dminute - 1]
    tape_path = os.path.join(out, "tape", "%s.json" % DAY)
    tape = json.load(open(tape_path))
    for m in gone:
        tape[sym].pop(str(m), None)
    json.dump(tape, open(tape_path, "w"))
    empty_path = os.path.join(out, "tape-empty", "%s.json" % DAY)
    os.makedirs(os.path.dirname(empty_path), exist_ok=True)
    json.dump({"version": TF.EMPTY_NOTE_VERSION,
               "empty": {sym: {str(m): {"attempts": TC.RETRY_AFTER, "reason": TF.REASON_NO_ROWS}
                               for m in gone}},
               "failed": {}}, open(empty_path, "w"))
    return store, out, sym, gone


def test_the_pending_blank_counter_is_one(tmp_path):
    store, out, _sym, _gone = _blank_one_decision(tmp_path)
    doc = TC.run(store, out, [DAY])
    assert doc["entry"]["pending_blank"] == 1, doc["entry"]
    assert doc["entry"]["pending"] == 0, doc["entry"]


def test_its_minutes_are_blank_rows_in_the_minutes_count(tmp_path):
    store, out, sym, gone = _blank_one_decision(tmp_path)
    doc = TC.run(store, out, [DAY])
    blank = {(r["symbol"], r["minute"]) for r in doc["empty"]["rows"]}
    assert {(sym, m) for m in gone} <= blank, (gone, blank)
    assert doc["empty"]["count"] >= len(gone)


def test_its_trade_counts_against_the_trades_ceiling(tmp_path):
    store, out, _sym, _gone = _blank_one_decision(tmp_path)
    doc = TC.run(store, out, [DAY])
    # the decision that cannot be priced is a trade that touches a blank minute; nothing else on
    # this fixture does
    assert doc["empty"]["trades_blank"] == 1, doc["empty"]
    assert doc["empty"]["trades"] >= 1 and doc["empty"]["trades_share"] > 0.0, doc["empty"]


def test_over_the_trades_ceiling_it_fails_the_gate(tmp_path):
    store, out, _sym, _gone = _blank_one_decision(tmp_path)
    orig = (TC.BLANK_MINUTES_CEILING, TC.BLANK_TRADES_CEILING)
    try:
        TC.BLANK_MINUTES_CEILING, TC.BLANK_TRADES_CEILING = 1.0, 0.0
        doc = TC.run(store, out, [DAY])
    finally:
        TC.BLANK_MINUTES_CEILING, TC.BLANK_TRADES_CEILING = orig
    assert doc["empty"]["over_ceiling"] is True and doc["verdict"] == "fail"
