"""M2-C14: the store's day list must be strictly in order, or the past is read by position wrongly.

SPEC §11.1: at day D the engine may read "complete sessions strictly before D" and "the universe
ranking and the volume baseline: the 20 sessions before D only". The run takes those sessions by
POSITION in days.json (`store.days[i - 20:i]`, and `[i - 14:i]` for the ATR calibration) and never
checked that the list is in order or free of repeats. A days.json out of order puts a later session
into day D's lookback; a repeated day is replayed twice and counted twice.

Hand check: days.json = [02-01, 02-03, 02-02, 02-04]. Position of 02-02 is 2, so its lookback is
[02-01, 02-03]: 02-03 is a day after D. The store must refuse the list, and a list with a repeat.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli   # noqa: E402


def _root(tmp_path, days):
    root = tmp_path / "store"
    root.mkdir()
    json.dump(days, open(str(root / "days.json"), "w"))
    return str(root)


def test_a_day_list_out_of_order_is_refused(tmp_path):
    root = _root(tmp_path, ["2025-02-01", "2025-02-03", "2025-02-02", "2025-02-04"])
    with pytest.raises(ValueError):
        cli.Store(root)


def test_a_repeated_day_is_refused(tmp_path):
    root = _root(tmp_path, ["2025-02-01", "2025-02-02", "2025-02-02", "2025-02-03"])
    with pytest.raises(ValueError):
        cli.Store(root)


def test_an_ordered_list_is_read_as_it_is(tmp_path):
    days = ["2025-02-01", "2025-02-02", "2025-02-03"]
    assert cli.Store(_root(tmp_path, days)).days == days
