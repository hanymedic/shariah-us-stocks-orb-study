"""M3: the ported v06 scenarios run in the suite, and each one passes.

monday/replay/port_scenarios.py was only run by hand (`--run`), so two scenarios that failed -
partial_fill_settlement and cooldown_after_reconciled_exit - stayed red unseen. Each scenario is
now a test of its own.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import port_scenarios as P                       # noqa: E402


def test_every_v06_scenario_is_ported():
    assert sorted(P.V06_SCENARIOS) == sorted(P.PORTED), \
        sorted(set(P.V06_SCENARIOS) ^ set(P.PORTED))


@pytest.mark.parametrize("name", P.V06_SCENARIOS)
def test_the_scenario_passes(name):
    ok, detail = P.PORTED[name]()
    assert ok, "%s: %s" % (name, detail)
