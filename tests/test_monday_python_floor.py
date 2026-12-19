"""The interpreter floor: declared in the package metadata, and the parser works on 3.10."""
import os
import re
import sys

import pytest

from monday import marketdata, signals


def test_package_metadata_declares_the_floor():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = open(os.path.join(root, "pyproject.toml")).read()
    assert re.search(r'requires-python\s*=\s*">=3\.10"', text)


@pytest.mark.parametrize("raw,expect", [
    ("2026-12-11T14:44:05.1+00:00", "14:44:05.100000"),
    ("2026-12-11T14:44:05.123456789Z", "14:44:05.123456"),
    ("2026-12-11T14:44:05Z", "14:44:05.000000"),
    ("2026-12-11T14:44:05-05:00", "14:44:05.000000"),
])
def test_parse_iso_on_this_interpreter(raw, expect):
    assert marketdata.parse_iso(raw).strftime("%H:%M:%S.%f") == expect
    assert signals.parse_iso(raw).strftime("%H:%M:%S.%f") == expect


def test_the_friday_engine_parser_also_handles_both_forms():
    import importlib.util
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("friday_engine_floor", os.path.join(root, "legacy", "engine", "engine.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.parse_iso("2026-12-11T14:44:05.1+00:00").strftime("%H:%M:%S") == "14:44:05"
    assert mod.parse_iso("2026-12-11T14:44:05.123456789Z").strftime("%H:%M:%S") == "14:44:05"
