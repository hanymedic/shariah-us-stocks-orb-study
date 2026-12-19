"""The data gate, imported from the shipped reference implementation (tests/contract).

The gate is not reimplemented here: tests/contract/blindfeed.py is the spec's own reference and
the same file the contract tests call. This module is only the import path, so the replay has one
place to look and the tests keep one source.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.join(_ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "tests"))

from contract.blindfeed import BlindFeed, HoldoutSealed, LookaheadError, rules_sha256  # noqa: E402,F401
