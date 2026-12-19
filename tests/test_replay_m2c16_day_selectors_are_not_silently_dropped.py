"""M2-C16: two day selectors on one run are refused, not resolved by dropping one of them.

SPEC §11.7: "`--day`, `--days`, `--start` and `--limit` select from" days.json. main() read them as an
if/elif chain, so a run given two of them used the first and silently ignored the rest: `--start
2025-02-02 --limit 1` replayed three sessions, not one, and the report could not say which selector
had been dropped. Which of the readings is meant (limit after start, or start inside the limit) is a
choice this code should not make, so the combination is refused and each selector alone is unchanged.

Hand check on 02-01 .. 02-04:
    --start 2025-02-02         -> 3 sessions (02-02, 02-03, 02-04)
    --limit 2                  -> 2 sessions (02-01, 02-02)
    --start 2025-02-02 --limit 1 -> refused (it ran 3)
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli                                          # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk   # noqa: E402


def _run(tmp_path, *extra):
    root = _store_on_disk(tmp_path)
    out = str(tmp_path / "out")
    assert cli.main(["--store", root, "--out", out, "--no-holdout"] + list(extra)) == 0
    return json.load(open(os.path.join(out, "report.json")))["meta"]["sessions_run"]


def test_each_selector_alone(tmp_path):
    assert _run(tmp_path / "a", "--start", "2025-02-02") == 3
    assert _run(tmp_path / "b", "--limit", "2") == 2


def test_start_and_limit_together_are_refused(tmp_path):
    with pytest.raises(SystemExit):
        _run(tmp_path, "--start", "2025-02-02", "--limit", "1")
