"""GR-24: the engine refuses a config that is not its own, by name, before it starts.

The document half of GR-24 is the earlier engine and its operator document under `legacy/`. This is
the other half, and the one that matters at 09:25 on a Monday: `MondayEngine` reads
`$PT_HOME/config.json` first, and the earlier engine's `engine/config.json` has no `accounts`,
`session`, `rules` or `execution` - its keys are flat (`watchlist`, `data_feed`, `flat_by`). Loaded
here it attaches no accounts, builds no books and runs a session with zero accounts and no rules,
and it does not raise. An operator who copied the wrong file got a process that looked healthy.

The refusal names what is missing and what to use instead, and it happens before the session
directory is written to or a chain is opened.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday.engine import MondayEngine                               # noqa: E402

# the four sections this engine cannot run without, spelled out here rather than imported, so the
# test states what it requires instead of asking the code under test what it requires
REQUIRED = ("accounts", "session", "rules", "execution")

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def old_engine_config():
    return json.load(open(os.path.join(HERE, "legacy", "engine", "config.json")))


def monday_config():
    return json.load(open(os.path.join(HERE, "monday", "config.json")))


def test_the_earlier_engines_config_is_refused_by_name(tmp_path):
    home = tmp_path / "session"
    home.mkdir()
    json.dump(old_engine_config(), open(str(home / "config.json"), "w"))
    with pytest.raises(ValueError) as err:
        MondayEngine(str(home))
    message = str(err.value)
    for section in REQUIRED:
        assert section in message, "the refusal does not say that %r is missing" % section
    assert "monday/config.json" in message, "the refusal does not say which config to use"


def test_the_refusal_happens_before_anything_is_written(tmp_path):
    """A refused config must not leave a session directory behind for the next run to find."""
    home = tmp_path / "session"
    home.mkdir()
    old = old_engine_config()
    json.dump(old, open(str(home / "config.json"), "w"))
    with pytest.raises(ValueError):
        MondayEngine(str(home))
    assert not os.path.exists(str(home / "log")), "the refused config still opened a log directory"
    assert json.load(open(str(home / "config.json"))) == old, "the refused config was rewritten"
    assert not os.path.exists(str(home / "state.json"))


def test_this_engines_config_is_accepted(tmp_path):
    """The check refuses the wrong config, not every config: the shipped one still builds."""
    home = tmp_path / "session"
    home.mkdir()
    json.dump(monday_config(), open(str(home / "config.json"), "w"))
    eng = MondayEngine(str(home))
    assert eng.cfg["accounts"] and eng.cfg["rules"] and eng.cfg["session"] and eng.cfg["execution"]
    assert set(eng.books.books) == {"V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b"}
