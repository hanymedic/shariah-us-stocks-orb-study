"""rules_final comes from the seal, not from a flag.

The index's holdout block, the checker's refusal and the dashboard all rest on this field. A field
anyone could set by typing --rules-final would make every one of those guards switchable, and the
seal's whole point is that it is written by whoever froze the rules.
"""
import json
import os

import pytest

from monday.replay import cli, holdout


def _store(root):
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03"])
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    return store


def _run(tmp_path, rules, sealed_sha, unsealed, extra=()):
    root = str(tmp_path / "store")
    store = _store(root)
    out = str(tmp_path / "out")
    os.makedirs(out, exist_ok=True)
    # B2: the seal is the data root's, not the run's --out
    json.dump({"rules_path": str(rules), "rules_sha256": sealed_sha, "holdout_start": "2025-02-03",
               "unsealed": unsealed, "unseals": []},
              open(os.path.join(root, holdout.SEAL_NAME), "w"))
    rc = cli.main(["--store", root, "--out", out, "--day", store.days[0], "--rules", str(rules),
                   "--no-session-calendar"] + list(extra))
    return rc, out


def test_a_sealed_run_with_the_sealed_rules_is_final(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    rc, out = _run(tmp_path, rules, holdout.rules_sha256(str(rules)), unsealed=True)
    assert rc == 0
    doc = json.load(open(os.path.join(out, "index.json")))
    assert doc["holdout"]["rules_final"] is True, doc["holdout"]


def test_the_flag_alone_does_not_make_the_rules_final(tmp_path):
    """No seal at all: --rules-final is a claim that is refused, not a field that is set."""
    root = str(tmp_path / "store")
    store = _store(root)
    out = str(tmp_path / "out")
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", out, "--day", store.days[0], "--rules", str(rules),
                  "--no-session-calendar", "--no-holdout", "--rules-final"])
    assert "derived from the seal" in str(e.value)


def test_a_seal_that_was_not_unsealed_is_not_final(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    rc, out = _run(tmp_path, rules, holdout.rules_sha256(str(rules)), unsealed=False)
    assert rc == 0
    doc = json.load(open(os.path.join(out, "index.json")))
    assert doc["holdout"]["rules_final"] is False, doc["holdout"]


def test_a_run_with_different_rules_than_the_seal_cannot_be_final(tmp_path):
    """Two guards fire here, and both are right: the seal refuses different rules at all, and the
    index would not have called them final even if it had let them through."""
    rules = tmp_path / "rules.json"
    rules.write_text('{"position_pct": 20}')
    other = tmp_path / "other.json"
    other.write_text('{"position_pct": 30}')
    with pytest.raises((holdout.SealError, SystemExit)) as e:
        _run(tmp_path, rules, holdout.rules_sha256(str(other)), unsealed=True)
    assert "cannot change" in str(e.value) or "derived from the seal" in str(e.value)
