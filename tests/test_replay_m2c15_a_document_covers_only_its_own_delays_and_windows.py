"""M2-C15: a coverage document clears a run only at an arrival delay and a window it computed.

SPEC §11.3: the run is repeated at 0, 250 and 500 ms; §9.3: the window is 10 or 20 s. The gate
computes its requirement as the union over the delays 0 / 0.25 / 0.5 s and (M2-C3) the windows 10 / 20 s
and records both sets. The run accepts any delay from 0 to 10 s on --arrival-latency-ms, and
require_coverage never compared the run's delay or window with the document's: a run at 300 ms rests
its orders on minutes and seconds no document computed, and was cleared all the same.

Hand check: a document recording arrivals_s [0.0, 0.25, 0.5] and entry_windows_s [10.0, 20.0]
    clears a run at 0.5 s and 10 s, and a run at 0.25 s and 20 s;
    refuses a run at 0.3 s (not one of the three delays).
A document that predates the fields records neither and is read as before.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli   # noqa: E402

DAYS = ["2024-03-0%d" % d for d in range(1, 8)]


def _doc(tmp_path, **extra):
    p = tmp_path / "coverage.json"
    json.dump(dict({"verdict": "pass", "days": DAYS}, **extra), open(str(p), "w"))
    return str(p)


def test_a_run_inside_the_documents_sets_is_cleared(tmp_path):
    p = _doc(tmp_path, arrivals_s=[0.0, 0.25, 0.5], entry_windows_s=[10.0, 20.0])
    assert cli.require_coverage(DAYS, {"coverage_file": p, "arrival_s": 0.5, "entry_window_s": 10.0})
    assert cli.require_coverage(DAYS, {"coverage_file": p, "arrival_s": 0.25, "entry_window_s": 20.0})


def test_a_run_at_a_delay_the_document_did_not_compute_is_refused(tmp_path):
    p = _doc(tmp_path, arrivals_s=[0.0, 0.25, 0.5], entry_windows_s=[10.0, 20.0])
    with pytest.raises(cli.CoverageIncomplete):
        cli.require_coverage(DAYS, {"coverage_file": p, "arrival_s": 0.3, "entry_window_s": 10.0})


def test_a_run_at_a_window_the_document_did_not_compute_is_refused(tmp_path):
    p = _doc(tmp_path, arrivals_s=[0.5], entry_windows_s=[10.0])
    with pytest.raises(cli.CoverageIncomplete):
        cli.require_coverage(DAYS, {"coverage_file": p, "arrival_s": 0.5, "entry_window_s": 20.0})


def test_an_old_document_is_read_as_before(tmp_path):
    p = _doc(tmp_path)
    assert cli.require_coverage(DAYS, {"coverage_file": p, "arrival_s": 0.3, "entry_window_s": 10.0})
