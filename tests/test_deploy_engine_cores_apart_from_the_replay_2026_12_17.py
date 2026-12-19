"""CORES (SPEC v15 §0.F): the engine and the five-year replay never share a core.

The engine unit pinned cores 2 to 5 and the pre-open 6, the very cores the replay's shards (2 and 3)
and its compounded pass (6) were pinned to by the run's instructions. The engine stayed stopped for the
whole of 16 December so the two would not share them. The engine is now on 4 and 5, the pre-open and
the watchdog on 6, and the replay's instructions put the compounded pass on 7 and the gate on 3 after
the shards: every core a replay process is given is outside every core a session's process is given.
"""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY = os.path.join(ROOT, "monday", "deploy")
REPLAY_DOCS = [os.path.join(ROOT, "instructions", "v02_2026-12-16_replay_full_five_years.md"),
               os.path.join(ROOT, "monday", "replay", "REPLAY-RUNBOOK.md")]


def _cores(spec):
    out = set()
    for part in spec.replace(",", " ").split():
        if "-" in part:
            a, b = part.split("-")
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def _unit_cores(name):
    text = open(os.path.join(DEPLOY, name)).read()
    found = re.findall(r"^CPUAffinity=(.+)$", text, re.M)
    assert len(found) == 1, (name, found)
    return _cores(found[0])


def _replay_cores(path):
    """Every core a replay process is pinned to in the run's commands."""
    text = open(path).read()
    cores = set()
    for m in re.finditer(r"taskset -c (\$\(\([^)]*\)\)|\S+) python3[^\n]*-m monday\.replay\.", text):
        spec = m.group(1)
        if spec.startswith("$(("):
            # the shards of a wave: $((i % 2 + 2)) gives 2 and 3
            k = re.match(r"\$\(\(i % (\d+) \+ (\d+)\)\)", spec)
            assert k, spec
            cores.update(int(k.group(2)) + j for j in range(int(k.group(1))))
        else:
            cores |= _cores(spec)
    return cores


def test_the_engine_is_on_four_and_five_and_its_helpers_on_six():
    assert _unit_cores("paper-trading-engine.service") == {4, 5}
    assert _unit_cores("paper-trading-preopen.service") == {6}
    assert _unit_cores("paper-trading-watchdog.service") == {6}


def test_no_replay_process_is_pinned_to_a_session_core():
    session = (_unit_cores("paper-trading-engine.service") | _unit_cores("paper-trading-preopen.service")
               | _unit_cores("paper-trading-watchdog.service"))
    for path in REPLAY_DOCS:
        replay = _replay_cores(path)
        assert replay == {2, 3, 7}, (path, sorted(replay))
        assert not (replay & session), (path, sorted(replay & session))


def test_the_engine_unit_says_why():
    text = open(os.path.join(DEPLOY, "paper-trading-engine.service")).read()
    assert "CORES" in text and "2 and 3" in text and "on 7" in text
