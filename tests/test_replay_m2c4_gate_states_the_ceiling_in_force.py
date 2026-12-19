"""M2-C4: the coverage document states the minutes ceiling the gate applies.

SPEC §11.11: "The owner's ceiling is 0.5% of required minutes from 14 December 2026 and 0.1% before
that". The gate applies BLANK_MINUTES_CEILING = 0.005, but the explanation it writes into every
coverage document (`doc["gate"]`) still said "0.1% of required minutes", so the document that clears a
run named a ceiling four times stricter than the one that cleared it.

Hand check: 0.005 * 100 = 0.5, so the text must say 0.5% of required minutes, and 1% of trades
(0.01 * 100). It must not name 0.1% as the ceiling in force.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_coverage as TC   # noqa: E402


def _doc(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    json.dump(["2024-03-04"], open(str(store / "days.json"), "w"))
    return TC.run(str(store), days=["2024-03-04"], holdout_start="2025-12-12",
                  allow_no_calendar=True)


def test_the_gate_text_names_the_ceiling_it_applies(tmp_path):
    doc = _doc(tmp_path)
    assert TC.BLANK_MINUTES_CEILING == 0.005
    assert doc["empty"]["minutes_ceiling"] == 0.005
    assert "0.5% of required minutes" in doc["gate"], doc["gate"]
    assert "0.1% of required minutes" not in doc["gate"].split("before 14 December")[0], doc["gate"]
    assert "1% of trades" in doc["gate"], doc["gate"]
