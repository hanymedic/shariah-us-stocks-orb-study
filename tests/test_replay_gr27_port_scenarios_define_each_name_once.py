"""GR-27: every scenario in monday/replay/port_scenarios.py is defined once, so the one that runs is
the one that is read.

`sc_exit_records_quote_validity` was defined four times with two bodies, and `_b_runner_setup`,
`_b_runner_feed`, `sc_quote_validity_gate` and `sc_quote_validity_gate_fires` twice each: Python keeps
the last, so the hand-seeded variant of the exit-record scenario never ran while the ported count
included it. The one kept is the variant that drives B's runner exit through the engine; the
hand-seeded one, run on its own, takes no exit at all.
"""
import ast
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import monday.replay.port_scenarios as P       # noqa: E402

PATH = os.path.join(ROOT, "monday", "replay", "port_scenarios.py")


def _top_level_names():
    tree = ast.parse(open(PATH).read())
    seen = {}
    for node in tree.body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        for n in names:
            seen.setdefault(n, []).append(node.lineno)
    return seen


def test_no_name_is_defined_twice():
    twice = {n: lines for n, lines in _top_level_names().items() if len(lines) > 1}
    assert not twice, "defined more than once (name: lines): %r" % twice


def test_every_ported_scenario_is_the_function_the_module_defines():
    for name, fn in P.PORTED.items():
        assert getattr(P, fn.__name__) is fn, name


def test_the_exit_record_scenario_drives_the_runner_exit_through_the_engine():
    ok, detail = P.sc_exit_records_quote_validity()
    assert ok, detail
    assert "close_below_ema9" in detail or "close_below_vwap" in detail or "breakeven" in detail


def test_the_flatten_scenario_runs_on_a_fake_whose_legs_hold_the_shares(monkeypatch):
    import monday_fakes as fakes
    holds = []
    real = fakes.FakeAccountClient._hold

    def spy(self, order, qty):
        real(self, order, qty)
        holds.append(float(qty))
    monkeypatch.setattr(fakes.FakeAccountClient, "_hold", spy)
    ok, detail = P.sc_flatten_1550()
    assert ok, detail
    assert holds and holds[0] == 10.0, holds
