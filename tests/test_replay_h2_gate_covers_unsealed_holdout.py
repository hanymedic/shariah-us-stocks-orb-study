"""H-2 (external auditor v02): the coverage gate covers holdout days once the seal is opened.

The run after an authorized unseal replays the holdout (A2B-53) and refuses without a coverage
document that covers its days. The gate refused every holdout day whatever the seal said, so the
holdout run could only finish without a gate. SPEC v07 §11.5; the coverage gate.
"""
import json
import os

import pytest

from monday.replay import holdout
from test_replay_tape_coverage import _fetch, DAY, TC

BOUNDARY = "2025-02-02"          # DAY itself: inside the holdout for this test


def _seal(home, tmp_path, unseal):
    rules = tmp_path / "rules.json"
    rules.write_text('{"rules": 1}')
    holdout.seal(str(rules), home, BOUNDARY)
    if unseal:
        sha = json.load(open(os.path.join(home, holdout.SEAL_NAME)))["rules_sha256"]
        holdout.unseal(home, sha)


def test_a_sealed_holdout_day_is_still_refused(tmp_path):
    store, out = _fetch(tmp_path)
    _seal(store, tmp_path, unseal=False)
    with pytest.raises(TC.HoldoutNotCovered):
        TC.run(store, out, [DAY], holdout_start=BOUNDARY)


def test_an_unsealed_holdout_day_is_gated(tmp_path):
    store, out = _fetch(tmp_path)
    _seal(store, tmp_path, unseal=True)
    doc = TC.run(store, out, [DAY], holdout_start=BOUNDARY)
    assert doc["days_checked"] == 1
    assert doc["holdout_unsealed"] is True and doc["holdout_days_asked"] == 1


def test_the_seal_is_read_from_the_data_root_not_the_replays_out_folder(tmp_path):
    """M2-C5 (§11.5, B2): a seal in the replay's --out is refused, not read in place of the root's.

    This test used to assert the pre-B2 layout - a seal in the replay's --out, none at the data root,
    and the gate covering the holdout on it. §11.5 now keeps one seal at the data root and refuses a
    seal left in an --out folder; a --seal-dir that agrees with the root is accepted.
    """
    store, out = _fetch(tmp_path)
    replay_out = str(tmp_path / "replay")
    os.makedirs(replay_out)
    _seal(replay_out, tmp_path, unseal=True)
    with pytest.raises(holdout.SealError):
        TC.run(store, out, [DAY], holdout_start=BOUNDARY, seal_dir=replay_out)
    # the same seal at the data root, and an identical copy in the --out: the root's is read
    _seal(store, tmp_path, unseal=True)
    doc = TC.run(store, out, [DAY], holdout_start=BOUNDARY, seal_dir=replay_out)
    assert doc["days_checked"] == 1 and doc["seal_dir"] == store
