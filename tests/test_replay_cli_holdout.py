"""The holdout boundary: sealed sessions are held back, and a gate refusal never writes a partial
report.

Pinned in its own file so a rebase onto a newer engine tree cannot drop the behaviour quietly. Both
cases came out of a smoke test of the deployed command line: the run used to die at the first sealed
session with no report and no message.
"""
import json
import os

import pytest

from monday.replay import cli, holdout


def _store():
    return cli._SyntheticStore(["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"])


def test_the_cli_holds_back_the_sealed_sessions_and_still_writes_the_report(tmp_path):
    store = _store()
    out = str(tmp_path / "out")
    meta = {"data_source": "synthetic", "synthetic": True}
    days = [d for d in store.days if d < "2025-02-03"]
    doc, md = cli.run(days, store, out, meta, quiet=True)
    assert doc["meta"]["last_day"] == "2025-02-02"
    for name in ("report.md", "report.json", "index.json"):
        assert os.path.exists(os.path.join(out, name)), name


def test_the_holdout_flag_holds_days_back_rather_than_reaching_them(tmp_path):
    """The command line itself, not just run(): a store holding sealed days must still produce a report."""
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    out = str(tmp_path / "out-flag")
    store = _store()
    # drive main() through a store on disk so --holdout-start and the day filter are both real
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    rc = cli.main(["--store", root, "--out", out, "--rules", str(rules),
                   "--holdout-start", "2025-02-03"])
    assert rc == 0
    assert os.path.exists(os.path.join(out, "report.md"))
    assert os.path.exists(os.path.join(root, "HOLDOUT-SEAL.json"))     # B2: at the data root


def test_a_run_that_reaches_a_sealed_day_stops_with_a_message_and_no_report(tmp_path):
    store = _store()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    out = str(tmp_path / "out2")
    os.makedirs(out, exist_ok=True)
    holdout.seal(str(rules), out, "2025-02-03")
    meta = {"data_source": "synthetic", "synthetic": True}
    with pytest.raises(SystemExit) as e:
        cli.run(store.days, store, out, meta, quiet=True)     # days include the sealed session
    assert "No report was written" in str(e.value)
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_the_gate_refuses_any_day_in_the_last_twelve_months_not_one_day(tmp_path):
    """the owner's requirement: the gate refuses ANY day inside the holdout, tested at the boundary and
    deep inside. A gate loosened from `>=` to `>` fails the first case; a gate that only checks one
    hardcoded day fails the second."""
    from monday.replay.gate import BlindFeed, HoldoutSealed
    days = ["2025-11-28", "2025-12-01", "2025-12-02", "2026-03-16", "2026-11-27", "2026-12-01"]
    feed = BlindFeed({}, days, holdout_start="2025-12-01",
                     frozen_rules_sha="a" * 64, unseal_token="b" * 64)
    assert feed.session("2025-11-28").day == "2025-11-28"      # the last development day is open
    for day in ("2025-12-01", "2025-12-02", "2026-03-16", "2026-11-27", "2026-12-01"):
        with pytest.raises(HoldoutSealed):
            feed.session(day)


def test_a_run_that_reaches_a_day_deep_inside_the_holdout_writes_no_report(tmp_path):
    store = _store()
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    out = str(tmp_path / "out3")
    os.makedirs(out, exist_ok=True)
    holdout.seal(str(rules), out, "2025-02-02")
    meta = {"data_source": "synthetic", "synthetic": True}
    with pytest.raises(SystemExit) as e:
        cli.run(store.days, store, out, meta, quiet=True)     # 2025-02-04 is well inside
    assert "No report was written" in str(e.value)
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_the_latency_comes_from_the_rules_the_seal_hashes(tmp_path):
    """PAIR 14: the figure that sets every decision price belongs to the sealed rules, not to code."""
    from monday.replay import cli as C
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"execution": {"decision_latency_declared_sec": 2.5}}))
    secs, src = C.declared_latency(str(rules))
    assert secs == 2.5 and "sealed rules" in src
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"execution": {}}))
    secs, src = C.declared_latency(str(bare))
    assert secs == 2.0 and "code default" in src and "do not name" in src
    secs, src = C.declared_latency(None)
    assert secs == 2.0 and "no rules file" in src
