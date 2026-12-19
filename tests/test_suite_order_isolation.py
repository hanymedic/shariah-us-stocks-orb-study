"""The suite must not depend on the order its files run in.

`monday/engine.py` prepended its own directory to `sys.path` so it could say `import shadow`. The
insert is permanent for the process, so every later bare import resolves against `monday/` first -
and `monday/replay/` is a package named `replay`. `tests/test_harness_and_hygiene.py` does
`import replay` expecting `engine/harness/replay.py`, so after `test_monday_engine.py` had run in the
same process 20 of its 35 scenarios failed with "module 'replay' has no attribute 'run_case'". Run
alone, the same file passed: the suite's greenness depended on file order.

Each test here runs in its own process, because the defect is exactly what one import does to the
process it runs in.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(code):
    env = dict(os.environ, PYTHONPATH=ROOT)
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         env=env, timeout=120)
    return out.returncode, (out.stdout or "") + (out.stderr or "")


def test_importing_the_engine_does_not_put_monday_on_the_import_path():
    code = ("import sys, os; sys.path.insert(0, %r);"
            "import monday.engine;"
            "print('MONDAY_ON_PATH', os.path.join(%r, 'monday') in sys.path)"
            % (ROOT, ROOT))
    rc, out = run(code)
    assert rc == 0, out
    assert "MONDAY_ON_PATH False" in out, out


def test_the_legacy_replay_module_still_resolves_after_the_engine_is_imported():
    code = ("import sys, os;"
            "sys.path.insert(0, %r); sys.path.insert(0, os.path.join(%r, 'legacy', 'engine', 'harness'));"
            "sys.path.insert(0, os.path.join(%r, 'legacy', 'engine'));"
            "import monday.engine;"
            "import replay;"
            "print('REPLAY', replay.__file__);"
            "print('HAS_RUN_CASE', hasattr(replay, 'run_case'))"
            % (ROOT, ROOT, ROOT))
    rc, out = run(code)
    assert rc == 0, out
    assert "HAS_RUN_CASE True" in out, out
    assert os.path.join("engine", "harness", "replay.py") in out, out


def test_a_bare_shadow_import_is_not_shadowed_by_monday_s_own_module():
    """The other half: `monday/shadow.py` must not answer a bare `import shadow` either."""
    code = ("import sys, os;"
            "sys.path.insert(0, %r); sys.path.insert(0, os.path.join(%r, 'legacy', 'engine', 'harness'));"
            "sys.path.insert(0, os.path.join(%r, 'legacy', 'engine'));"
            "import monday.engine;"
            "print('SHADOW', getattr(sys.modules.get('shadow'), '__file__', None))"
            % (ROOT, ROOT, ROOT))
    rc, out = run(code)
    assert rc == 0, out
    assert "SHADOW None" in out, out
