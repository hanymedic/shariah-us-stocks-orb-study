"""M2-C6: the coverage gate computes with the latency the run declares, and the run checks it.

SPEC §4.4/§11.3: the decision quote is read at the candle's close plus the declared latency, and the
replay reads that latency from the sealed rules (`execution.decision_latency_declared_sec`, cli.
declared_latency). The gate used the engine's code constant instead, whatever the rules said, and its
document did not say which latency it assumed, so a run under rules declaring another latency could
start on a document computed for a different decision instant and a different resting window.

Hand check: rules declaring 1.0 s.
    the gate's document records latency_s = 1.0 (it read the rules), not the code's 2.0;
    a document that records 2.0 does not clear a run at 1.0: require_coverage refuses it;
    a document that records 1.0 clears it.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli                    # noqa: E402
from monday.replay import tape_coverage as TC    # noqa: E402

DAY = "2024-03-04"


def _rules(tmp_path, latency):
    p = tmp_path / "rules.json"
    p.write_text(json.dumps({"execution": {"decision_latency_declared_sec": latency,
                                           "entry_window_sec": 10}}))
    return str(p)


def test_the_gate_reads_the_latency_from_the_rules(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    json.dump([DAY], open(str(store / "days.json"), "w"))
    doc = TC.run(str(store), days=[DAY], holdout_start="2025-12-12", allow_no_calendar=True,
                 rules_path=_rules(tmp_path, 1.0))
    assert doc["latency_s"] == 1.0, doc.get("latency_s")


def test_a_document_for_another_latency_does_not_clear_the_run(tmp_path):
    cov = tmp_path / "coverage.json"
    days = ["2024-03-0%d" % d for d in range(1, 8)]          # more than the fixture allowance
    json.dump({"verdict": "pass", "days": days, "latency_s": 2.0}, open(str(cov), "w"))
    with pytest.raises(cli.CoverageIncomplete):
        cli.require_coverage(days, {"coverage_file": str(cov), "latency_s": 1.0})
    json.dump({"verdict": "pass", "days": days, "latency_s": 1.0}, open(str(cov), "w"))
    assert cli.require_coverage(days, {"coverage_file": str(cov), "latency_s": 1.0})["verdict"] == "pass"
