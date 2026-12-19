"""MR9: each part's report counts the name-days of its own sessions only (SPEC v10 §11.9, §13.1 item 8).

§11.9: "Development window and holdout are reported separately, never pooled." After the unseal one
invocation writes two reports, and every total, curve and missed book is cut at the boundary - but the
data-gap count (§13.1 item 8, "the data_gap count") was the whole run's in both: the development
report counted the holdout's name-days that could not be evaluated, and the holdout report counted
the development window's.

Hand check on the fixture of tests/test_replay_h1_holdout_reported_apart.py: four sessions, two each
side of the boundary, seven names each failing the history rule every session, so data_gap.jsonl holds
28 rows, 7 per session. Development (two sessions): 14 rows; holdout (two sessions): 14 rows. Both
reports used to print 28.
"""
import json
import os
from collections import Counter

from test_replay_h1_holdout_reported_apart import _open_run
from test_monday_a2b53_unsealed_holdout_replays import BOUNDARY


def test_each_part_counts_its_own_name_days(tmp_path):
    out = _open_run(tmp_path)
    rows = [json.loads(line) for line in open(os.path.join(out, "data_gap.jsonl")) if line.strip()]
    assert len(rows) == 28
    dev_rows = [r for r in rows if r["day"] < BOUNDARY]
    hold_rows = [r for r in rows if r["day"] >= BOUNDARY]
    dev = json.load(open(os.path.join(out, "report.json")))["meta"]["data_gap"]
    hold = json.load(open(os.path.join(out, "holdout", "report.json")))["meta"]["data_gap"]
    assert dev["rows"] == len(dev_rows) == 14
    assert hold["rows"] == len(hold_rows) == 14
    assert dev["by_reason"] == dict(Counter(r["reason"] for r in dev_rows))
    assert hold["by_reason"] == dict(Counter(r["reason"] for r in hold_rows))
