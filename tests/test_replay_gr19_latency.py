"""GR-19: the latency the report names is the latency simulate_day runs on.

The reviewer's finding (13 Dec 2026): `cli.py` `run()` reads `decision_latency_declared_sec` from
the sealed rules and writes it into the report's metadata, but `_play` never passed `latency_s` to
`simulate_day`, which therefore always used the constant `DECISION_LATENCY_S`. The value is the
same today so no figure moves, but the stated source was not what ran.

These tests fail at dbb8900 and pass after the fix.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli as C                # noqa: E402
from monday.replay import engine as R             # noqa: E402
from monday.replay import synth                   # noqa: E402


def _store_one_day(tmp_path):
    root = str(tmp_path / "one")
    os.makedirs(os.path.join(root, "bars"))
    days = ["2024-12-%02d" % d for d in range(1, 21)] + ["2025-01-02"]
    json.dump(days, open(os.path.join(root, "days.json"), "w"))
    for n, d in enumerate(days):
        json.dump(synth.make_day(seed=n + 1, symbols=2),
                  open(os.path.join(root, "bars", "%s.json" % d), "w"))
    return root


def test_the_rules_latency_reaches_the_play(tmp_path, monkeypatch):
    """The reviewer's test, from the rules file to the run's own metadata."""
    store = _store_one_day(tmp_path)
    rules = tmp_path / "rules.json"
    json.dump({"execution": {"decision_latency_declared_sec": 3.0}}, open(str(rules), "w"))
    seen = {}

    def fake_play(days, store_, out, meta, *a, **k):
        seen.update(meta)
        return {}, ""

    monkeypatch.setattr(C, "_play", fake_play)
    C.run(["2025-01-02"], store, str(tmp_path / "out"),
          {"rules_path": str(rules), "no_coverage_gate": True})
    assert seen["latency_s"] == 3.0
    assert "sealed rules" in seen["latency_source"]


def test_simulate_day_is_given_the_latency_the_report_names(tmp_path, monkeypatch):
    """The report said 3.0 s and simulate_day ran on the constant 2.0; now it gets the 3.0."""
    store = C.Store(_store_one_day(tmp_path))
    out = str(tmp_path / "out")
    seen = []
    real = R.simulate_day

    def spy(*a, **kw):
        seen.append(kw.get("latency_s"))
        return real(*a, **kw)

    monkeypatch.setattr(R, "simulate_day", spy)
    from monday.replay import corporate
    C._play(["2025-01-02"], store, out, {"latency_s": 3.0}, None, True,
            corporate.Splits({}), None)
    assert seen and all(v == 3.0 for v in seen), (
        "simulate_day was given %s while the report said 3.0" % (seen,))
