"""What the holdout seal covers: everything the engine reads, not just the 13 strategy thresholds.

The seal hashes the --rules file's bytes and nothing else, so the file is the whole question. The
freeze used to extract c['rules'] alone, which left the entry window, the daily stop, the pool size
and the limit offset outside the seal: a seal that covers a third of the rules looks like a seal and
is not one.
"""
import json
import os
import shutil

import pytest

from monday.replay import holdout
from monday.replay.gate import rules_sha256


CONFIG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "monday", "config.json")


def test_the_frozen_file_carries_session_universe_and_execution_not_only_rules():
    cfg = json.load(open(CONFIG))
    for section in ("session", "universe", "execution", "rules"):
        assert section in cfg, section
    # the keys the parent found outside the old seal
    for path in (("session", "entry_window_start"), ("session", "flat_by"),
                 ("session", "daily_stop_pct"), ("universe", "pool_size"),
                 ("universe", "tradeable_count"), ("universe", "liquidity_lookback_sessions"),
                 ("execution", "entry_limit_offset_bps"), ("execution", "entry_limit_cap_bps"),
                 ("execution", "entry_limit_floor_cents")):
        assert cfg[path[0]].get(path[1]) is not None, path


@pytest.mark.parametrize("section,key,new", [
    ("session", "entry_window_end", "16:00"),
    ("session", "daily_stop_pct", 5.0),
    ("universe", "tradeable_count", 120),
    ("execution", "entry_limit_offset_bps", 7),
    ("rules", "position_pct", 25.0),
])
def test_changing_any_of_them_changes_the_sealed_sha(tmp_path, section, key, new):
    """The regression that matters: a rule outside the seal can be moved without the seal noticing."""
    cfg = json.load(open(CONFIG))
    path = tmp_path / "rules-frozen.json"
    shutil.copyfile(CONFIG, str(path))
    before = rules_sha256(str(path))
    cfg[section][key] = new
    path.write_text(json.dumps(cfg, sort_keys=True, indent=1))
    after = rules_sha256(str(path))
    assert before != after


def test_the_seal_refuses_a_rules_file_that_changed_after_sealing(tmp_path):
    path = tmp_path / "rules-frozen.json"
    shutil.copyfile(CONFIG, str(path))
    home = str(tmp_path / "out")
    os.makedirs(home)
    holdout.seal(str(path), home, "2025-12-12")
    cfg = json.load(open(str(path)))
    cfg["session"]["entry_window_end"] = "16:00"
    path.write_text(json.dumps(cfg, sort_keys=True, indent=1))
    with pytest.raises(holdout.SealError):
        holdout.seal(str(path), home, "2025-12-12")


def test_the_thirteen_key_extraction_would_have_missed_all_of_them(tmp_path):
    """Proof of the defect, kept so nobody restores the old freeze command."""
    cfg = json.load(open(CONFIG))
    rules_only = tmp_path / "rules-only.json"
    rules_only.write_text(json.dumps(cfg["rules"], sort_keys=True, indent=1))
    whole = tmp_path / "whole.json"
    whole.write_text(json.dumps(cfg, sort_keys=True, indent=1))
    moved = json.load(open(CONFIG))
    moved["session"]["entry_window_end"] = "16:00"
    moved["session"]["daily_stop_pct"] = 5.0
    moved["execution"]["entry_limit_offset_bps"] = 7
    probe = tmp_path / "probe.json"
    probe.write_text(json.dumps(moved, sort_keys=True, indent=1))
    # the rules-only extraction is byte-identical to the unmoved config's rules, so its sha would
    # not have changed at all; the whole config's sha does
    assert json.load(open(str(rules_only))) == moved["rules"]
    assert rules_sha256(str(whole)) != rules_sha256(str(probe))
