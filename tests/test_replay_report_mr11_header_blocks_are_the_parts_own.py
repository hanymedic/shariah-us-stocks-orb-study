"""MR11: after the unseal each report's header blocks are its own part's (SPEC v10 §11.5, §11.9).

§11.9: "Development window and holdout are reported separately, never pooled." MR9 cut the data-gap
count at the boundary, but five other header blocks were still computed over the WHOLE run and printed
in both reports: the splits applied, the ranking coverage, the quote coverage (minutes empty after two
retries), the candidate dump and V2's ATR calibration. The development report carried holdout days
and the holdout report development days.

The fixture is tests/test_replay_h1_holdout_reported_apart.py's: four sessions, 2025-02-01 and -02 in
development, 2025-02-03 and -04 in the holdout. Hand check of what each part must print:
- ranking coverage, year 2025: 2 sessions in each part (both printed 4);
- quote coverage: a coverage document with 2 empty minutes on 2025-02-01 and 3 on 2025-02-03 -
  development 2, holdout 3 (both printed 5);
- splits: SYM_A 2:1 effective 2025-02-02 restates a bar read on 02-02 (development) and on 02-03 and
  02-04 (holdout); SYM_B 4:1 effective 2025-02-04 restates only bars read on 02-04 (holdout). The
  development table has SYM_A alone, first and last session 2025-02-02, 1 session; the holdout table
  has SYM_A (02-03 to 02-04, 2 sessions) and SYM_B (02-04, 1 session). Both printed the run's rows;
- candidate dump: each part's rows are the rows whose day is in it, counted from the dump's own file;
- ATR calibration: the calibration of each part's first calibrated session - k 0.5 measured on
  2025-02-02 for development, k 0.7 on 2025-02-03 for the holdout (both printed 0.5).
"""
import gzip
import json
import os

import pytest

from monday.replay import cli, holdout
from monday.replay import tape_coverage as TC
from monday.replay.gate import rules_sha256
from test_monday_a2b53_unsealed_holdout_replays import _store_on_disk, BOUNDARY

DAYS = ["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"]
K = {"2025-02-01": None, "2025-02-02": 0.5, "2025-02-03": 0.7, "2025-02-04": 0.9}


def _symbols(root):
    bars = json.load(open(os.path.join(root, "bars", "%s.json" % DAYS[0])))
    return sorted(s for s in bars if s != "QQQ")


@pytest.fixture
def run(tmp_path, monkeypatch):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    root = _store_on_disk(tmp_path)
    sym_a, sym_b = _symbols(root)[:2]
    json.dump({sym_a: [{"ex_date": "2025-02-02", "ratio": 2}],
               sym_b: [{"ex_date": "2025-02-04", "ratio": 4}]},
              open(os.path.join(root, "splits.json"), "w"))
    cov = tmp_path / "coverage.json"
    cov.write_text(json.dumps({"verdict": "pass", "days": DAYS, "days_checked": 4,
                               "gaps_total": 0, "empty_total": 5,
                               "empty_by_day": {"2025-02-01": 2, "2025-02-03": 3},
                               "gaps_by_day": {}}))
    real = cli.per_day_inputs

    def per_day_inputs(store, day, splits):
        day_bars, history, rank, atr, k, cal = real(store, day, splits)
        cal = dict(cal or {}, k=K[str(day)], median_atr_pct=1.0, median_stop_width_pct=0.65,
                   stop_width_pct={"p10": 0.5, "p90": 0.8}, wider_than_daily_stop=0,
                   pool_requested=None, n=3)
        return day_bars, history, rank, atr, k, cal

    monkeypatch.setattr(cli, "per_day_inputs", per_day_inputs)
    out = str(tmp_path / "out")
    dump = str(tmp_path / "dump")
    args = ["--store", root, "--out", out, "--rules", str(rules), "--holdout-start", BOUNDARY,
            "--coverage", str(cov), "--candidate-dump", dump]
    assert cli.main(args) == 0
    holdout.unseal(root, rules_sha256(str(rules)), reason="test")     # B2: the data root's seal
    assert cli.main(args) == 0
    dev = json.load(open(os.path.join(out, "report.json")))
    hold = json.load(open(os.path.join(out, "holdout", "report.json")))
    dev_md = open(os.path.join(out, "report.md")).read()
    hold_md = open(os.path.join(out, "holdout", "report.md")).read()
    return dict(dev=dev, hold=hold, dev_md=dev_md, hold_md=hold_md, dump=dump,
                sym_a=sym_a, sym_b=sym_b)


def test_the_ranking_coverage_is_the_parts_own(run):
    assert run["dev"]["meta"]["ranking_coverage"]["2025"]["sessions"] == 2
    assert run["hold"]["meta"]["ranking_coverage"]["2025"]["sessions"] == 2


def test_the_quote_coverage_is_the_parts_own(run):
    assert run["dev"]["meta"]["coverage"]["empty_total"] == 2
    assert run["hold"]["meta"]["coverage"]["empty_total"] == 3
    assert run["dev"]["meta"]["coverage"]["days_checked"] == 2
    assert run["hold"]["meta"]["coverage"]["days_checked"] == 2
    assert "**2 quote minute(s) came back empty" in run["dev_md"]
    assert "**3 quote minute(s) came back empty" in run["hold_md"]
    assert "**5 quote minute(s)" not in run["dev_md"] + run["hold_md"]


def test_the_splits_applied_are_the_parts_own(run):
    a, b = run["sym_a"], run["sym_b"]
    dev = {r["symbol"]: r for r in run["dev"]["meta"]["splits_applied"]}
    hold = {r["symbol"]: r for r in run["hold"]["meta"]["splits_applied"]}
    assert set(dev) == {a}
    assert (dev[a]["first_day"], dev[a]["last_day"], dev[a]["sessions"]) == \
        ("2025-02-02", "2025-02-02", 1)
    assert set(hold) == {a, b}
    assert (hold[a]["first_day"], hold[a]["last_day"], hold[a]["sessions"]) == \
        ("2025-02-03", "2025-02-04", 2)
    assert (hold[b]["first_day"], hold[b]["last_day"], hold[b]["sessions"]) == \
        ("2025-02-04", "2025-02-04", 1)
    assert "**1 split(s) were applied.**" in run["dev_md"]
    assert "**2 split(s) were applied.**" in run["hold_md"]
    assert "| %s |" % b not in run["dev_md"]


def test_the_candidate_dump_is_the_parts_own(run):
    rows = [json.loads(line) for line in gzip.open(os.path.join(run["dump"], "candidates-2025.jsonl.gz"),
                                                   "rt") if line.strip()]
    dev_n = len([r for r in rows if str(r["day"]) < BOUNDARY])
    hold_n = len([r for r in rows if str(r["day"]) >= BOUNDARY])
    assert dev_n and hold_n
    dev, hold = run["dev"]["meta"]["candidate_dump"], run["hold"]["meta"]["candidate_dump"]
    assert dev["rows"] == dev_n and dev["years"]["2025"]["rows"] == dev_n and dev["days"] == 2
    assert hold["rows"] == hold_n and hold["years"]["2025"]["rows"] == hold_n and hold["days"] == 2


def test_the_atr_calibration_is_the_parts_first_session(run):
    dev, hold = run["dev"]["meta"]["atr_calibration"], run["hold"]["meta"]["atr_calibration"]
    assert dev["k"] == 0.5 and hold["k"] == 0.7
    assert dev["day"] == "2025-02-02" and hold["day"] == "2025-02-03"
    assert "k = 0.5 " in run["dev_md"] and "k = 0.7 " in run["hold_md"]
    assert "k = 0.5 " not in run["hold_md"]


def test_the_gate_document_counts_empty_minutes_per_day(tmp_path):
    """The producer: tape_coverage writes the per-day counts the parts are cut from."""
    from test_replay_ea34_blank_ceiling import _empty_one
    from test_replay_tape_coverage import DAY, _fetch
    store, out = _fetch(tmp_path)
    _empty_one(out, attempts=3)
    doc = TC.run(store, out, [DAY])
    assert doc["empty"]["count"] == 1
    assert doc.get("empty_by_day") == {DAY: 1}
    assert sum(doc["gaps_by_day"].values()) == doc["gaps_total"]
