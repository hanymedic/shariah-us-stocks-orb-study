"""A2B-53: after an authorized unseal, the holdout dates are replayed.

`main` filtered `days` on the sealed boundary whenever a boundary existed - and it unsealed AFTER that
filter. So an authorized unseal changed the seal file and nothing else: the next run still replayed
development dates only, while the report could carry final rules. The auditor's reproduction on a
two-date fixture: the seal showed unsealed True and rules_final True, and only the first date reached
the run.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli, holdout                        # noqa: E402
from monday.replay.gate import rules_sha256                   # noqa: E402

BOUNDARY = "2025-02-03"


def _store_on_disk(tmp_path):
    store = cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"])
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    return root


def _last_day(out):
    """The last session replayed. H-1: after the unseal the holdout is reported apart, in holdout/."""
    hold = os.path.join(out, "holdout", "report.json")
    if os.path.exists(hold):
        return json.load(open(hold))["meta"]["last_day"]
    return json.load(open(os.path.join(out, "report.json")))["meta"]["last_day"]


def test_an_unsealed_holdout_is_replayed_on_the_next_run(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out")
    args = ["--store", root, "--out", out, "--rules", str(rules), "--holdout-start", BOUNDARY]

    assert cli.main(args) == 0
    assert _last_day(out) == "2025-02-02", "the sealed run replayed past the boundary"

    # B2: the seal is the data root's, not the run's --out
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")
    assert json.load(open(os.path.join(root, "HOLDOUT-SEAL.json")))["unsealed"] is True

    assert cli.main(args) == 0
    assert _last_day(out) == "2025-02-04", (
        "the seal is open and the run still stopped at the boundary: an unseal that changes no "
        "behaviour is worse than no unseal, because the report then carries final rules over "
        "development dates only")


def test_an_unseal_in_the_same_invocation_replays_the_holdout(tmp_path):
    """The unseal used to run AFTER the day filter, so the run that opened the holdout replayed less."""
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out2")
    args = ["--store", root, "--out", out, "--rules", str(rules), "--holdout-start", BOUNDARY]
    assert cli.main(args) == 0
    assert _last_day(out) == "2025-02-02"

    assert cli.main(args + ["--unseal", rules_sha256(str(rules))]) == 0
    assert _last_day(out) == "2025-02-04", (
        "the invocation that unsealed the holdout replayed development dates only")
