"""M2-C13: the run's `half_days` count and list hold the 13:00 sessions, not every calendar day.

SPEC §2.7: the calendar maps each day to its last session bar, 389 for a 16:00 close and 209 for a
13:00 close; §2.8: 10 of the 1,255 sessions are early closes. The run added a day to `half_days` and
`half_day_list` whenever the calendar NAMED it (`end_i is not None`), so with the full calendar every
session was counted as a half day: the report.json meta of the five-year run would say 1,255 half days.

Hand check: four sessions, the calendar gives 389, 389, 209, 389.
    half_days = 1, half_day_list = ["2025-02-03"]
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import cli                                          # noqa: E402
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk   # noqa: E402


def test_only_the_thirteen_hundred_close_is_a_half_day(tmp_path):
    root = _store_on_disk(tmp_path)
    json.dump({"2025-02-01": 389, "2025-02-02": 389, "2025-02-03": 209, "2025-02-04": 389},
              open(os.path.join(root, cli.SESSION_OVERRIDES), "w"))
    out = str(tmp_path / "out")
    assert cli.main(["--store", root, "--out", out, "--no-holdout"]) == 0
    meta = json.load(open(os.path.join(out, "report.json")))["meta"]
    assert meta["session_calendar"]["half_days"] == ["2025-02-03"]
    assert meta.get("half_days") == 1, meta.get("half_days")
    assert meta.get("half_day_list") == ["2025-02-03"], meta.get("half_day_list")
