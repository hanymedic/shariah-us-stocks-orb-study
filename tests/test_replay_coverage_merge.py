"""A coverage gate that ran in shards: several documents, one rule.

The gate clears the tape under the run. Four shard documents are not one cleared tape unless every
part passed and their days cover the run exactly - a union that silently drops a day is a day the
gate never read, and a combined verdict that said pass because most parts passed would put a number
on tape nobody cleared.
"""
import json
import os

import pytest

from monday.replay import cli


def _doc(tmp_path, name, days, verdict="pass", gate="", gaps=0):
    p = str(tmp_path / name)
    json.dump({"verdict": verdict, "days": list(days), "gate": gate, "gaps_total": gaps,
               "empty_total": 0, "days_checked": len(days)}, open(p, "w"))
    return p


DAYS = ["2025-02-03", "2025-02-04", "2025-02-05", "2025-02-06"]


def test_two_passing_documents_that_together_cover_the_run_are_accepted(tmp_path):
    a = _doc(tmp_path, "a.json", DAYS[:2])
    b = _doc(tmp_path, "b.json", DAYS[2:])
    doc = cli.require_coverage(DAYS, {"coverage_files": [a, b]})
    assert doc["verdict"] == "pass"
    assert sorted(doc["days"]) == DAYS
    assert doc["merged_from"] == 2


def test_one_part_that_did_not_pass_refuses_the_run(tmp_path):
    a = _doc(tmp_path, "a.json", DAYS[:2])
    b = _doc(tmp_path, "b.json", DAYS[2:], verdict="fail", gate="12 minutes empty")
    with pytest.raises(cli.CoverageIncomplete) as e:
        cli.require_coverage(DAYS, {"coverage_files": [a, b]})
    assert "b.json" in str(e.value) and "12 minutes empty" in str(e.value)


def test_a_union_that_drops_a_day_refuses_the_run(tmp_path):
    """The L25 failure in a new place: the parts pass, but nobody covered 2025-02-05."""
    a = _doc(tmp_path, "a.json", DAYS[:2])
    b = _doc(tmp_path, "b.json", DAYS[3:])
    with pytest.raises(cli.CoverageIncomplete) as e:
        cli.require_coverage(DAYS, {"coverage_files": [a, b]})
    assert "2025-02-05" in str(e.value), str(e.value)


def test_one_document_still_works_and_is_returned_whole(tmp_path):
    a = _doc(tmp_path, "a.json", DAYS)
    doc = cli.require_coverage(DAYS, {"coverage_file": a})
    assert doc["days"] == DAYS and "merged_from" not in doc


def test_the_command_line_takes_the_flag_more_than_once(tmp_path):
    """--coverage a --coverage b, and the comma-separated form, both reach require_coverage."""
    import monday.replay.cli as C
    seen = {}

    def fake(days, meta, allow_missing=False):
        seen["files"] = meta.get("coverage_files")
        return None

    orig = C.require_coverage
    C.require_coverage = fake
    try:
        store = str(tmp_path / "store")
        os.makedirs(os.path.join(store, "bars"))
        s = C._SyntheticStore(["2025-02-01", "2025-02-02"])
        for day in s.days:
            json.dump(s.bars(day), open(os.path.join(store, "bars", "%s.json" % day), "w"))
        json.dump(s.days, open(os.path.join(store, "days.json"), "w"))
        out = str(tmp_path / "out")
        rc = C.main(["--store", store, "--out", out, "--day", s.days[0], "--no-session-calendar",
                     "--no-holdout", "--coverage", "/tmp/x1.json,/tmp/x2.json",
                     "--coverage", "/tmp/x3.json"])
        assert rc == 0
    finally:
        C.require_coverage = orig
    assert seen["files"] == ["/tmp/x1.json", "/tmp/x2.json", "/tmp/x3.json"], seen


def test_the_merged_document_is_written_as_one_artifact(tmp_path):
    """One file the run names and the register records, with the parts listed inside it."""
    import monday.replay.cli as C
    a = _doc(tmp_path, "a.json", DAYS[:2])
    b = _doc(tmp_path, "b.json", DAYS[2:])
    store = str(tmp_path / "store")
    os.makedirs(os.path.join(store, "bars"))
    s = C._SyntheticStore(DAYS)
    for day in s.days:
        json.dump(s.bars(day), open(os.path.join(store, "bars", "%s.json" % day), "w"))
    json.dump(s.days, open(os.path.join(store, "days.json"), "w"))
    out = str(tmp_path / "out")
    rc = C.main(["--store", store, "--out", out, "--days", _days_file(tmp_path, DAYS),
                 "--no-session-calendar", "--no-holdout", "--coverage", a, "--coverage", b])
    assert rc == 0
    merged = json.load(open(os.path.join(out, "coverage.json")))
    assert merged["verdict"] == "pass" and sorted(merged["days"]) == DAYS
    assert merged["files"] == [a, b]
    meta = json.load(open(os.path.join(out, "report.json")))["meta"]
    assert meta["coverage"]["file"] == "coverage.json", meta["coverage"]


def _days_file(tmp_path, days):
    p = str(tmp_path / "days.json")
    json.dump(list(days), open(p, "w"))
    return p
