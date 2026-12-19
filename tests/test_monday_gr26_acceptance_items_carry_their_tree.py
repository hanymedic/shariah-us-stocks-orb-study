"""GR-26: an acceptance verdict counts only results from the tree that is running.

`main()` reloaded the previous acceptance.json and overwrote only the items it reran, so an item run on
an older tree stayed in the file and counted in the summary and the verdict, with no tree recorded per
item: "all automated checks pass" could rest on results from another tree. And a subprocess timeout
raised out of the whole run instead of failing that one item. SPEC §12.7: the acceptance verdict says
what it measured.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import acceptance                                      # noqa: E402

TREE_X = {"commit": "c" * 40, "tree": "x" * 40, "dirty": 0, "key": "x" * 40}
TREE_Y = {"commit": "d" * 40, "tree": "y" * 40, "dirty": 0, "key": "y" * 40}


def _stub(monkeypatch, status="pass"):
    table = [{"id": "A", "kind": "check", "name": "one", "cmd": ["true"], "cwd": "."},
             {"id": "B", "kind": "check", "name": "two", "cmd": ["true"], "cwd": "."}]
    monkeypatch.setattr(acceptance, "items", lambda: [dict(t) for t in table])
    monkeypatch.setattr(acceptance, "run_one",
                        lambda it: dict(it, status=status, seconds=0.0, counts={}, evidence="ok",
                                        problems=[]))


def test_each_item_records_the_tree_it_ran_on(tmp_path, monkeypatch):
    _stub(monkeypatch)
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_X))
    out = os.path.join(str(tmp_path), "acceptance.json")
    acceptance.main(["--out", out])
    doc = json.load(open(out))
    assert all(r["tree"]["key"] == TREE_X["key"] for r in doc["items"].values()), doc["items"]
    assert doc["tree"]["key"] == TREE_X["key"]


def test_an_item_from_another_tree_does_not_count(tmp_path, monkeypatch):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_X))
    acceptance.main(["--out", out, "--only", "A"])
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_Y))
    acceptance.main(["--out", out, "--only", "B"])
    doc = json.load(open(out))
    assert sorted(doc["items"]) == ["B"], sorted(doc["items"])
    assert doc["summary"]["total"] == 1 and doc["summary"]["pass"] == 1, doc["summary"]
    assert "A" in doc["excluded_other_tree"], doc.get("excluded_other_tree")
    assert doc["excluded_other_tree"]["A"]["tree"]["key"] == TREE_X["key"]
    assert "another tree" in doc["verdict"], doc["verdict"]


def test_a_full_pass_on_y_does_not_rest_on_x(tmp_path, monkeypatch):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_X))
    acceptance.main(["--out", out, "--only", "A"])
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_Y))
    acceptance.main(["--out", out, "--only", "B"])
    doc = json.load(open(out))
    assert doc["verdict"] != "all automated checks pass", doc["verdict"]
    acceptance.main(["--out", out])
    doc = json.load(open(out))
    assert doc["verdict"] == "all automated checks pass", doc["verdict"]
    assert all(r["tree"]["key"] == TREE_Y["key"] for r in doc["items"].values())


def test_a_result_with_no_tree_is_another_tree(tmp_path, monkeypatch):
    _stub(monkeypatch)
    out = os.path.join(str(tmp_path), "acceptance.json")
    json.dump({"items": {"A": {"id": "A", "name": "one", "status": "pass"}}}, open(out, "w"))
    monkeypatch.setattr(acceptance, "current_tree", lambda: dict(TREE_Y))
    acceptance.main(["--out", out, "--only", "B"])
    doc = json.load(open(out))
    assert sorted(doc["items"]) == ["B"] and "A" in doc["excluded_other_tree"]


def test_a_timeout_fails_its_item_and_the_run_goes_on(tmp_path, monkeypatch):
    table = [{"id": "SLOW", "kind": "check", "name": "slow", "timeout": 0.2,
              "cmd": [sys.executable, "-c", "import time; time.sleep(5)"], "cwd": "."},
             {"id": "OK", "kind": "check", "name": "ok", "cmd": [sys.executable, "-c", "pass"],
              "cwd": "."}]
    monkeypatch.setattr(acceptance, "items", lambda: [dict(t) for t in table])
    out = os.path.join(str(tmp_path), "acceptance.json")
    assert acceptance.main(["--out", out]) == 1
    doc = json.load(open(out))
    assert doc["items"]["SLOW"]["status"] == "fail", doc["items"]["SLOW"]
    assert any("timeout" in p for p in doc["items"]["SLOW"]["problems"])
    assert doc["items"]["OK"]["status"] == "pass"
