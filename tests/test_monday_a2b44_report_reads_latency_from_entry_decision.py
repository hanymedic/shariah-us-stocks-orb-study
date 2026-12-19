"""A2B-44: the report reads the decision latency off the row the engine writes it on.

`report.build` collected `kind == "entry_sent"` rows and read `decision_latency_source`,
`decision_latency_sec` and `decision_quote_age_sec` off them. The engine writes those three fields on
`entry_decision` (engine.py:1619-1627); `entry_sent` rows are written by `Account.enter` and carry
none of them. So every live session's report said the latency figure was "not recorded" while the
decisions log had it on every entry - a published figure that was wrong in the one direction nobody
checks, because "not recorded" reads like a quiet day rather than a broken reader.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import report                                        # noqa: E402


def _home(tmp_path):
    (tmp_path / "log").mkdir()
    (tmp_path / "state.json").write_text(json.dumps({"accounts": {"A": {
        "equity": 100000.0, "realized": 0.0, "closed": []}}}))
    rows = [
        # what the engine writes for an entry the strategy decided
        {"kind": "entry_decision", "account": "A", "symbol": "AAA", "qty": 10,
         "decision_ask": 100.0, "decision_quote_ts": "2026-12-14T10:00:00-05:00",
         "decision_quote_age_sec": 0.4, "decision_latency_sec": 2.0,
         "decision_latency_source": "declared_2s"},
        # what the account writes when it posts the order: no latency fields at all
        {"kind": "entry_sent", "account": "A", "symbol": "AAA", "qty": 10},
    ]
    with open(tmp_path / "log" / "decisions.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    return str(tmp_path)


def test_the_latency_figure_comes_from_the_row_that_has_it(tmp_path):
    doc = report.build(_home(tmp_path))
    lat = doc["decision_latency"]
    assert lat["figure"] == "declared_2s", lat["figure"]
    assert lat["values_sec"] == [2.0], lat["values_sec"]
    assert lat["quote_ages_sec"] == [0.4], lat["quote_ages_sec"]
    assert "not recorded" not in json.dumps(lat), lat
