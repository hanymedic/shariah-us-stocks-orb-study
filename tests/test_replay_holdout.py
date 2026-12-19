"""The sealed holdout: the sha256 token, recorded before unsealing, opened once (§11.4, item 19)."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import holdout as H     # noqa: E402
from contract.blindfeed import HoldoutSealed, rules_sha256   # noqa: E402

RULES = {"stop_pct": 0.65, "target_pct": 1.30, "offset_bps": 2, "cap_bps": 3}


def _rules(tmp_path, doc=None):
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(doc or RULES, sort_keys=True))
    return str(p)


def test_the_hash_is_recorded_before_the_holdout_is_opened(tmp_path):
    rules = _rules(tmp_path)
    doc = H.seal(rules, str(tmp_path), holdout_start="2025-12-01")
    assert doc["rules_sha256"] == rules_sha256(rules)
    assert doc["unsealed"] is False and doc["unseals"] == []
    on_disk = json.load(open(tmp_path / H.SEAL_NAME))
    assert on_disk["rules_sha256"] == rules_sha256(rules)


def test_a_wrong_token_does_not_open_it_and_the_right_one_does(tmp_path):
    rules = _rules(tmp_path)
    H.seal(rules, str(tmp_path), holdout_start="2025-12-01")
    with pytest.raises(H.SealError):
        H.unseal(str(tmp_path), "0" * 64)
    doc = H.unseal(str(tmp_path), rules_sha256(rules), reason="first look")
    assert doc["unsealed"] is True and len(doc["unseals"]) == 1


def test_it_is_opened_once(tmp_path):
    rules = _rules(tmp_path)
    H.seal(rules, str(tmp_path), holdout_start="2025-12-01")
    H.unseal(str(tmp_path), rules_sha256(rules))
    with pytest.raises(H.SealError) as e:
        H.unseal(str(tmp_path), rules_sha256(rules))
    assert "already opened" in str(e.value)


def test_the_rules_cannot_change_after_sealing(tmp_path):
    rules = _rules(tmp_path)
    H.seal(rules, str(tmp_path), holdout_start="2025-12-01")
    changed = _rules(tmp_path, {"stop_pct": 0.50})
    with pytest.raises(H.SealError):
        H.seal(changed, str(tmp_path), holdout_start="2025-12-01")


def test_holdout_days_are_refused_until_unsealed(tmp_path):
    rules = _rules(tmp_path)
    H.seal(rules, str(tmp_path), holdout_start="2025-01-10")
    store = {("AAA", d): [{"i": 0, "o": 10, "h": 10, "l": 10, "c": 10, "v": 1}]
             for d in ("2025-01-09", "2025-01-10", "2025-01-11")}
    days = ["2025-01-09", "2025-01-10", "2025-01-11"]
    sealed = H.feed(store, days, str(tmp_path))
    sealed.session("2025-01-09")
    with pytest.raises(HoldoutSealed):
        sealed.session("2025-01-11")
    opened = H.feed(store, days, str(tmp_path), unseal_token=rules_sha256(rules))
    with pytest.raises(HoldoutSealed):
        opened.session("2025-01-11")          # the seal file, not the token, decides
    H.unseal(str(tmp_path), rules_sha256(rules))
    assert H.feed(store, days, str(tmp_path), unseal_token=rules_sha256(rules)).session("2025-01-11")


def test_a_holdout_start_that_disagrees_with_the_seal_is_refused(tmp_path):
    """C2: the boundary is read from the seal, so an argument cannot move it."""
    from monday.replay import holdout as H
    rules = tmp_path / "rules.txt"
    rules.write_text("frozen rules v06\n")
    home = str(tmp_path / "out")
    os.makedirs(home)
    H.seal(str(rules), home, "2025-12-12")
    assert H.sealed_boundary(home) == "2025-12-12"
    assert H.require_boundary(home, "2025-12-12") == "2025-12-12"
    assert H.require_boundary(home, None, fallback="2026-06-01") == "2025-12-12"
    with pytest.raises(H.SealError) as e:
        H.require_boundary(home, "2026-06-01")
    assert "2026-06-01" in str(e.value) and "2025-12-12" in str(e.value)


def test_the_seal_refuses_a_boundary_that_moves(tmp_path):
    from monday.replay import holdout as H
    rules = tmp_path / "rules.txt"
    rules.write_text("frozen rules v06\n")
    home = str(tmp_path / "out")
    os.makedirs(home)
    H.seal(str(rules), home, "2025-12-12")
    with pytest.raises(H.SealError):
        H.seal(str(rules), home, "2026-06-01")
    assert H.sealed_boundary(home) == "2025-12-12"


def test_the_coverage_gate_reads_its_boundary_from_the_seal(tmp_path):
    """`--all --holdout-start 2026-06-01` against a seal at 2025-12-12 is refused, not honoured."""
    from monday.replay import holdout as H, tape_coverage as TC
    rules = tmp_path / "rules.txt"
    rules.write_text("frozen rules v06\n")
    store = tmp_path / "store"
    os.makedirs(store)
    json.dump([], open(store / "days.json", "w"))
    H.seal(str(rules), str(store), "2025-12-12")
    with pytest.raises(H.SealError):
        TC.run(str(store), days=[], holdout_start="2026-06-01", allow_no_calendar=True)
