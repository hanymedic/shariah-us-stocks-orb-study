"""M2-C5: the coverage gate reads the data root's seal; a seal elsewhere cannot open the holdout.

SPEC §11.5 (v10, B2): "There is one seal, at the data root ... A `--holdout-start` that disagrees with
it, or `--no-holdout` on a sealed root, is refused; a seal left in an `--out` folder is refused rather
than ignored." The gate read the seal from `--seal-dir` INSTEAD of the store when one was named, so a
copy of the seal that said `unsealed: true` in any folder made the gate read and gate the sealed days
while the data root's seal was closed (or absent). The replay and the fetcher read the data root's
seal whatever else is named; the gate now does the same, and refuses a seal elsewhere that disagrees.

Hand check: the store holds one day, 2025-02-03, on or after the boundary 2025-02-02.
    data root sealed and closed, --seal-dir holds a copy that says unsealed  -> refused (SealError)
    data root sealed and closed, no --seal-dir                               -> refused (HoldoutNotCovered)
    data root sealed and opened with the token                               -> 1 holdout day asked
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import holdout                # noqa: E402
from monday.replay import tape_coverage as TC    # noqa: E402

BOUNDARY = "2025-02-02"
DAY = "2025-02-03"


def _store(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    json.dump([DAY], open(str(store / "days.json"), "w"))
    rules = tmp_path / "rules.json"
    rules.write_text('{"rules": 1}')
    holdout.seal(str(rules), str(store), BOUNDARY)
    return str(store), str(rules)


def test_a_stray_unsealed_copy_does_not_open_the_holdout(tmp_path):
    store, _rules = _store(tmp_path)
    stray = tmp_path / "replay-out"
    stray.mkdir()
    doc = json.load(open(os.path.join(store, holdout.SEAL_NAME)))
    doc["unsealed"] = True
    json.dump(doc, open(str(stray / holdout.SEAL_NAME), "w"))
    with pytest.raises((holdout.SealError, TC.HoldoutNotCovered)):
        TC.run(store, days=[DAY], holdout_start=BOUNDARY, allow_no_calendar=True,
               seal_dir=str(stray))


def test_the_closed_root_refuses_and_the_opened_root_gates(tmp_path):
    store, rules = _store(tmp_path)
    with pytest.raises(TC.HoldoutNotCovered):
        TC.run(store, days=[DAY], holdout_start=BOUNDARY, allow_no_calendar=True)
    holdout.unseal(store, holdout.rules_sha256(rules))
    doc = TC.run(store, days=[DAY], holdout_start=BOUNDARY, allow_no_calendar=True)
    assert doc["holdout_unsealed"] is True and doc["holdout_days_asked"] == 1
