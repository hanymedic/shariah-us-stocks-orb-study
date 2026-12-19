"""Counters come from the log; the end-of-day report reproduces Friday's published numbers."""
import csv
import json
import os

import logcounts
import report
from conftest import SESSION_FRI
from conftest import needs_friday

FRI_LOG = os.path.join(SESSION_FRI, "log")


@needs_friday
def test_friday_rejection_counts():
    c = logcounts.rejection_counts(FRI_LOG, "2026-12-11")
    assert c["condition_failures_total"] == 2231
    assert c["by_condition"]["cooldown_30m"] == 1
    assert c["by_condition"]["c5"] == 502
    assert c["signals_rejected"] + c["checks_with_no_condition_failed"] == c["signal_checks"] == 842


def test_session_filter(tmp_path):
    p = tmp_path / "rejections.jsonl"
    p.write_text(json.dumps({"ts_et": "2026-12-10 10:00:00 ET", "failed": ["c1"]}) + "\n"
                 + json.dumps({"ts_et": "2026-12-11 10:00:00 ET", "failed": ["c1", "c2"]}) + "\n")
    c = logcounts.rejection_counts(str(tmp_path), "2026-12-11")
    assert c["signal_checks"] == 1 and c["condition_failures_total"] == 2
    assert c["records_with_multiple_failures"] == 1


def test_unparsable_lines_are_counted_not_dropped(tmp_path):
    (tmp_path / "rejections.jsonl").write_text('{"failed":["c1"]}\n{broken\n')
    c = logcounts.rejection_counts(str(tmp_path))
    assert c["unparsable_records"] == 1 and c["signals_rejected"] == 1


def test_unknown_condition_keys_are_kept(tmp_path):
    (tmp_path / "rejections.jsonl").write_text('{"failed":["data_stale"]}\n')
    c = logcounts.rejection_counts(str(tmp_path))
    assert c["by_condition"]["data_stale"] == 1


def test_reconcile_flags_a_disagreement():
    counts = {"by_condition": {"cooldown_30m": 1}, "condition_failures_total": 1}
    r = logcounts.reconcile(counts, {"cooldown_30m": 0})
    assert r["agrees"] is False
    row = next(x for x in r["rows"] if x["condition"] == "cooldown_30m")
    assert row["delta"] == 1


@needs_friday
def test_report_reproduces_friday(tmp_path):
    out = tmp_path / "out"
    ret = report.main(["--home", SESSION_FRI, "--out", str(out), "--qqq-pct", "1.01"])
    s = json.load(open(out / "summary.json"))
    assert ret == s, "main() returns the summary it wrote"
    assert s["final_equity"] == 100263.11
    assert s["closed_trades"] == 4
    assert s["rejections_by_condition"]["cooldown_30m"] == 1
    with open(out / "trades.csv") as f:
        rows = list(csv.DictReader(f))
    sells = [r for r in rows if r.get("side", "").upper() == "SELL"]
    classes = sorted(r.get("classification") for r in sells)
    assert classes == ["invalid-quote", "invalid-quote", "target", "time"]
