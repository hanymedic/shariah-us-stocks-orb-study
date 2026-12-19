"""The index carries the holdout boundary, and a development index that reaches it is refused.

A holdout that has been looked at is not a holdout: the five-year number becomes a backtest of a
decision already made with knowledge of the answer, and no later run repairs it. So the boundary
travels with the index file, and the validator refuses - not warns - a file that covers a session
on or after it unless that file declares itself the sealed run.

GR-21: there is ONE validator and it is the portal's. The replay tree used to carry a second copy
(portal-performance-checker.py, 614 lines different), and the runbook ran the portal's while the
tests proved the replay's - so "the check refuses" was true only of the copy nobody ran. The copy is
gone, and the tests below run the runbook's own command against the file:

    python3 /srv/paper/portal/serve.py --check-index <index>

bare, without --strict-paths, which would make it exit for a reason that has nothing to do with the
index. When the deployment is not on the box the checks skip and say so; what runs here without it
is the assertion that the replay tree holds no copy of the checker at all.
"""
import json
import os
import subprocess
import sys

import pytest

from monday.replay import index as IDX

REPLAY_TREE = os.path.dirname(IDX.__file__)
# 16 December 2026: these used to run only where /srv/paper/portal/serve.py existed, a layout no box
# has any more, so they skipped everywhere and the check-index conflict on the smoke run's index went
# unseen. The one checker is the portal's, and this repository holds it: run that.
RUNBOOK_CHECK = os.path.join(os.path.dirname(os.path.dirname(REPLAY_TREE)), "portal", "serve.py")


def _runbook_check(index_path):
    """The runbook's own command on one index file: (report, exit code)."""
    env = dict(os.environ)
    env.pop("PORTAL_SEAL_DIR", None)
    proc = subprocess.run([sys.executable, RUNBOOK_CHECK, "--check-index", str(index_path)],
                          capture_output=True, text=True, env=env)
    assert proc.returncode in (0, 1), proc.stderr
    return json.loads(proc.stdout), proc.returncode


def _write(tmp_path, doc, name="index.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc))
    return path


def _sip(seal, **extra):
    """A real index: `synthetic` is false only when the data source is the SIP feed."""
    meta = {"data_source": "sip", "seal": seal}
    meta.update(extra)
    return meta


class _Day:
    def __init__(self, day):
        self.day = day
        self.trades = []
        self.entries = []
        self.decisions = []
        self.ambiguous = 0


def test_the_index_carries_the_boundary_and_the_rules_final_flag():
    meta = {"seal": {"holdout_start": "2025-02-20", "rules_sha256": "ab"}}
    doc = IDX.build([_Day("2025-02-19")], meta=meta, declared=["V0"])
    assert doc["holdout"]["start"] == "2025-02-20", doc.get("holdout")
    assert doc["holdout"]["rules_final"] is False


def test_a_development_index_that_reaches_the_boundary_is_refused(tmp_path):
    """The runbook's own command, on a real index that reaches the boundary: it must ERROR."""
    meta = _sip({"holdout_start": "2025-02-20", "rules_sha256": "ab"})
    doc = IDX.build([_Day("2025-02-19"), _Day("2025-02-20")], meta=meta, declared=["V0"])
    v, rc = _runbook_check(_write(tmp_path, doc))
    assert rc == 1 and v["ok"] is False, v
    assert any("holdout" in e for e in v["errors"]), v["errors"]


def test_a_development_index_that_stays_before_the_boundary_passes_that_check(tmp_path):
    meta = _sip({"holdout_start": "2025-02-20", "rules_sha256": "ab"})
    doc = IDX.build([_Day("2025-02-18"), _Day("2025-02-19")], meta=meta, declared=["V0"])
    v, rc = _runbook_check(_write(tmp_path, doc))
    assert rc == 0 and not any("holdout" in e for e in v["errors"]), v


def test_the_sealed_run_may_reach_the_boundary(tmp_path):
    meta = _sip({"holdout_start": "2025-02-20", "rules_sha256": "ab"}, rules_final=True)
    doc = IDX.build([_Day("2025-02-20"), _Day("2025-02-21")], meta=meta, declared=["V0"])
    assert doc["holdout"]["rules_final"] is True
    v, rc = _runbook_check(_write(tmp_path, doc))
    assert rc == 0 and not any("holdout" in e for e in v["errors"]), v


def test_a_run_with_no_seal_and_no_boundary_refuses_before_it_replays(tmp_path):
    """The refusal belongs before the replay, not in whatever reads the index afterwards."""
    from monday.replay import holdout
    out = str(tmp_path / "out")
    with pytest.raises(holdout.SealError) as e:
        holdout.require_boundary(out, None)
    assert "--holdout-start" in str(e.value) and "Nothing was run" in str(e.value)


def test_a_scratch_run_must_say_so_and_its_index_declares_itself_unbounded(tmp_path):
    """The escape hatch is typed, and the file it writes cannot be mistaken for a result."""
    from monday.replay import cli
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03"])
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    out = str(tmp_path / "out")
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", out, "--day", store.days[0], "--no-session-calendar"])
    assert "holdout" in str(e.value)
    assert not os.path.exists(os.path.join(out, "report.md"))
    assert cli.main(["--store", root, "--out", out, "--day", store.days[0],
                     "--no-session-calendar", "--no-holdout"]) == 0
    doc = json.load(open(os.path.join(out, "index.json")))
    h = doc["holdout"]
    assert (h["start"], h["rules_final"], h["unbounded"]) == (None, False, True), h
    v, _rc = _runbook_check(os.path.join(out, "index.json"))
    assert not any("unbounded" in e for e in v["errors"]), v["errors"]
    assert any("unbounded" in w for w in v["warnings"]), v["warnings"]


def test_a_null_boundary_without_the_declaration_is_refused(tmp_path):
    meta = _sip({})
    doc = IDX.build([_Day("2025-02-18")], meta=meta, declared=["V0"])
    assert doc["holdout"]["start"] is None and doc["holdout"]["unbounded"] is False
    v, rc = _runbook_check(_write(tmp_path, doc))
    assert rc == 1 and v["ok"] is False, v
    assert any("holdout.start is null" in e for e in v["errors"]), v["errors"]


def test_the_replay_tree_carries_no_copy_of_the_index_checker():
    """GR-21: one validate_index, and it is the portal's. A second copy is how "the check refuses"
    came to be true only of the copy the runbook does not run."""
    import re
    hits = []
    for root, dirs, files in os.walk(REPLAY_TREE):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            text = open(path, encoding="utf-8", errors="replace").read()
            if re.search(r"^def validate_index\b", text, re.M):
                hits.append("def validate_index in %s" % path)
            for m in re.finditer(r"^\s*(?:from|import)\s+([\w\.]*performance[\w\.]*)", text, re.M):
                hits.append("%s imports %s" % (path, m.group(1)))
    assert hits == [], "the replay tree still carries a checker or a shim: %s" % hits
    assert not os.path.exists(os.path.join(REPLAY_TREE, "portal-performance-checker.py"))


def test_rules_frozen_and_unsealed_are_reported_as_two_facts():
    """A sealed, unopened holdout: the rules are frozen, the holdout is not open, and the gate's
    field (rules_final) stays false because the portal must refuse past the boundary."""
    rules = "a" * 64
    doc = IDX.build([_Day("2025-02-18")],
                    meta={"seal": {"holdout_start": "2025-02-20", "rules_sha256": rules,
                                   "unsealed": False}, "rules_sha": rules},
                    declared=["V0"])
    h = doc["holdout"]
    assert h["rules_frozen"] is True and h["unsealed"] is False and h["rules_final"] is False, h


def test_an_opened_holdout_reports_all_three_true():
    rules = "b" * 64
    doc = IDX.build([_Day("2025-02-18")],
                    meta={"seal": {"holdout_start": "2025-02-20", "rules_sha256": rules,
                                   "unsealed": True}, "rules_sha": rules, "rules_final": True},
                    declared=["V0"])
    h = doc["holdout"]
    assert h["rules_frozen"] is True and h["unsealed"] is True and h["rules_final"] is True, h


def test_a_run_with_other_rules_is_not_frozen():
    doc = IDX.build([_Day("2025-02-18")],
                    meta={"seal": {"holdout_start": "2025-02-20", "rules_sha256": "c" * 64,
                                   "unsealed": True}, "rules_sha": "d" * 64},
                    declared=["V0"])
    assert doc["holdout"]["rules_frozen"] is False, doc["holdout"]


def test_the_seal_records_where_the_holdout_ends(tmp_path):
    """§11.4 seals a window - the last twelve months - so the seal says where it ends. Without an
    end every consumer treats the holdout as open-ended, which withholds the live sessions too."""
    from monday.replay import holdout
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    doc = holdout.seal(str(rules), str(tmp_path), "2025-12-12", holdout_end="2026-12-11")
    assert doc["holdout_end"] == "2026-12-11"
    assert holdout.sealed_boundary(str(tmp_path)) == "2025-12-12"
    on_disk = json.load(open(os.path.join(str(tmp_path), holdout.SEAL_NAME)))
    assert on_disk["holdout_end"] == "2026-12-11", on_disk


def test_the_index_writes_the_end_and_an_absent_end_means_open_ended():
    rules = "e" * 64
    doc = IDX.build([_Day("2025-02-18")],
                    meta={"seal": {"holdout_start": "2025-12-12", "holdout_end": "2026-12-11",
                                   "rules_sha256": rules, "unsealed": False}, "rules_sha": rules},
                    declared=["V0"])
    assert doc["holdout"]["end"] == "2026-12-11", doc["holdout"]
    open_ended = IDX.build([_Day("2025-02-18")],
                           meta={"seal": {"holdout_start": "2025-12-12", "rules_sha256": rules,
                                          "unsealed": False}, "rules_sha": rules},
                           declared=["V0"])
    assert open_ended["holdout"]["end"] is None, open_ended["holdout"]


def test_a_run_that_seals_writes_the_end_from_the_stores_last_session(tmp_path):
    from monday.replay import cli as C
    root = str(tmp_path / "store")
    store = C._SyntheticStore(["2025-12-10", "2025-12-11", "2025-12-12", "2025-12-15"])
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    out = str(tmp_path / "out")
    rc = C.main(["--store", root, "--out", out, "--day", "2025-12-11", "--rules", str(rules),
                 "--holdout-start", "2025-12-12", "--no-session-calendar"])
    assert rc == 0
    # B2: the seal is the data root's, not the run's --out
    seal = json.load(open(os.path.join(root, "HOLDOUT-SEAL.json")))
    assert seal["holdout_start"] == "2025-12-12" and seal["holdout_end"] == "2025-12-15", seal
    idx = json.load(open(os.path.join(out, "index.json")))
    assert idx["holdout"]["end"] == "2025-12-15", idx["holdout"]
    assert json.load(open(os.path.join(out, "report.json")))["meta"]["seal"]["holdout_end"] == "2025-12-15"
