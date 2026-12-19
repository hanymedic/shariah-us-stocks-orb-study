"""M2-C12: a day in the calendar with no tape is not in the run, and the report names it.

SPEC §11.7: "A day in the calendar with no tape is not in the run and is not counted as a missed read."
The run replayed every day of days.json that had bars, tape or no tape: a day with no tape file was
simulated against an empty tape, counted in `sessions_run` and in every per-session average, and
nothing said its quotes had never existed (§2.8: 2021-12-13 is such a day). A day with no bars was
dropped with no record at all.

Hand check: days.json holds 02-01 .. 02-04, all with bars; the tape folder holds 02-01, 02-03, 02-04.
    sessions_run = 3 (02-02 is not in the run)
    meta days_without_tape = ["2025-02-02"]
With bars removed for 02-04 as well: sessions_run = 2, days_without_bars = ["2025-02-04"].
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


def _store(tmp_path, tape_days):
    root = _store_on_disk(tmp_path)
    os.makedirs(os.path.join(root, "tape"))
    for d in tape_days:
        json.dump({}, open(os.path.join(root, "tape", "%s.json" % d), "w"))
    return root


def _meta(out):
    return json.load(open(os.path.join(out, "report.json")))["meta"]


def test_a_day_with_no_tape_is_left_out_and_named(tmp_path):
    root = _store(tmp_path, ["2025-02-01", "2025-02-03", "2025-02-04"])
    out = str(tmp_path / "out")
    assert cli.main(["--store", root, "--out", out, "--no-holdout"]) == 0
    meta = _meta(out)
    assert meta["sessions_run"] == 3, meta["sessions_run"]
    assert meta["days_without_tape"] == ["2025-02-02"]


def test_a_day_with_no_bars_is_named(tmp_path):
    root = _store(tmp_path, ["2025-02-01", "2025-02-03", "2025-02-04"])
    os.remove(os.path.join(root, "bars", "2025-02-04.json"))
    out = str(tmp_path / "out")
    assert cli.main(["--store", root, "--out", out, "--no-holdout"]) == 0
    meta = _meta(out)
    assert meta["sessions_run"] == 2, meta["sessions_run"]
    assert meta["days_without_bars"] == ["2025-02-04"]
