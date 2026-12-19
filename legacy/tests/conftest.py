"""Make the repository's shared fixtures importable from here.

`test_day_simulation.py` is the earlier engine's whole-day simulation: it drives `legacy/engine/engine.py`
through `load_engine()` from the root `tests/conftest.py`, and has no import of `monday/` and no reference
to `MondayEngine`. It moved here with the engine it tests (GR-24) and stays runnable:

    python3 -m pytest legacy/tests/test_day_simulation.py

It is not part of the suite that must be green before the branch moves: that suite is `tests/`, which
drives `monday/`. What this file proves is that the program nobody runs still runs.
"""
import importlib.util
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHARED = os.path.join(ROOT, "tests")
if SHARED not in sys.path:
    sys.path.insert(0, SHARED)

_spec = importlib.util.spec_from_file_location("root_tests_conftest", os.path.join(SHARED, "conftest.py"))
_root = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_root)

load_engine = _root.load_engine
EST = _root.EST
