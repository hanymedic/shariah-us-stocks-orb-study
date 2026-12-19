"""A2B-54: the acceptance verdict says what this invocation measured.

`main` counted the records in the output file, which is cumulative across invocations, and printed "all
automated checks pass" when the fail count was zero. So `--only 10` on a fresh file printed a pass over
one item, and `--only <unknown>` ran nothing at all, reused whatever was already in the file, printed the
same pass and returned 0. A reader - a person or a gate - takes that line for a full acceptance run.

Now: an unmatched selector is a usage error (2, nothing written), a subset run says "partial: N of M items
ran in this invocation", and the full-run verdict also refuses to claim a pass when some items have no
result at all.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import acceptance                                      # noqa: E402


def _stub(monkeypatch):
    table = [{"id": "A1", "kind": "check", "name": "one", "cmd": ["true"], "cwd": "."},
             {"id": "A2", "kind": "check", "name": "two", "cmd": ["true"], "cwd": "."}]
    monkeypatch.setattr(acceptance, "items", lambda: [dict(t) for t in table])

    def run_one(it):
        return dict(it, status="pass", seconds=0.0, counts={}, evidence="ok", problems=[])
    monkeypatch.setattr(acceptance, "run_one", run_one)
    return table


def test_a_subset_run_does_not_claim_a_full_pass(tmp_path, monkeypatch):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    assert acceptance.main(["--out", out, "--only", "A1"]) == 0
    doc = json.load(open(out))
    assert doc["verdict"].startswith("partial:"), doc["verdict"]
    assert "1 of 2" in doc["verdict"], doc["verdict"]
    assert doc["selection"]["ran"] == ["A1"], doc["selection"]
    assert doc["selection"]["complete"] is False
    assert sorted(doc["items"]) == ["A1"], sorted(doc["items"])


def test_an_unknown_selector_is_an_error_and_runs_nothing(tmp_path, monkeypatch, capsys):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    assert acceptance.main(["--out", out, "--only", "A1"]) == 0
    before = open(out).read()
    assert acceptance.main(["--out", out, "--only", "nope"]) == 2, (
        "an unmatched selector returned success and left the earlier pass in place")
    assert open(out).read() == before, "the file was touched by an invocation that ran nothing"
    assert "no such item" in capsys.readouterr().err


def test_a_full_run_still_passes(tmp_path, monkeypatch):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    assert acceptance.main(["--out", out]) == 0
    doc = json.load(open(out))
    assert doc["verdict"] == "all automated checks pass", doc["verdict"]
    assert doc["selection"]["complete"] is True and doc["summary"]["total"] == 2
