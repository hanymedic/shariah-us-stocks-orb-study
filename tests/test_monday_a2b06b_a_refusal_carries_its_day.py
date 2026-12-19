"""A2B-06b: a refusal has to say which day it is about.

`state["session_refused"]` is a bare string. It carries no day, nothing else in state.json dates the run
(`readiness["date"]` is written by the readiness gate and can be absent on exactly the days a refusal
happened), and the file outlives the process that wrote it: a Friday refusal is still sitting in
state.json on Monday, where the outer watchdog reads it and reports the session OFF for a day nobody has
judged yet. The fix the watchdog needs is a second key beside the reason - the ET trading date the
calendar judged - so it can go OFF only when the reason is present AND its day is today in ET, and alert
instead when the day is old or missing. A wrong OFF hides a dead engine all session; a wrong alert costs
one line in a log.

The date is the day the calendar judged, not the wall-clock date of the write, and it is written in the
same place as the reason at every site that writes one, so no state can hold one without the other.
"""
import ast
import json
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_monday_scripted_day as sd                              # noqa: E402
from monday.engine import ET, MondayEngine, _refusal                # noqa: E402
from test_monday_a2b25_prior_session_on_a_normal_day import (      # noqa: E402
    NAMES, _engine_ready_to_trade)

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.join(os.path.dirname(HERE), "monday")


@pytest.fixture(autouse=True)
def _small_pool():
    saved = (sd.NAMES, sd.PRINTING)
    sd.NAMES, sd.PRINTING = NAMES, ("S001", "QQQ")
    try:
        yield
    finally:
        sd.NAMES, sd.PRINTING = saved


def _evening():
    """20:30 ET on the session's own day - whose UTC date is already the next one."""
    return datetime(2026, 12, 14, 20, 30, tzinfo=ET)


def test_the_day_is_the_et_trading_day_not_the_write_clock(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    now[0] = _evening()
    assert now[0].strftime("%Y-%m-%d") == "2026-12-14"
    assert now[0].astimezone(timezone.utc).strftime("%Y-%m-%d") == "2026-12-15", (
        "the fixture is pointless unless the write's UTC date is already the next day")
    _refusal(engine, RuntimeError("the calendar did not answer"))
    assert engine.state.get("session_refused"), "the reason was not written at all"
    assert engine.state.get("session_refused_day") == "2026-12-14", (
        "the refusal carries %r; the trading day the calendar judged was 2026-12-14, and a watchdog "
        "comparing it to today would be reading the UTC date (2026-12-15) instead"
        % (engine.state.get("session_refused_day"),))


def test_the_state_file_the_next_day_still_reports_its_own_day(tmp_path):
    engine, now, home = _engine_ready_to_trade(tmp_path)
    now[0] = _evening()
    _refusal(engine, RuntimeError("the calendar did not answer"))
    on_disk = json.load(open(os.path.join(home, "state.json")))
    assert on_disk.get("session_refused"), on_disk.get("session_refused")
    assert on_disk.get("session_refused_day") == "2026-12-14", (
        "yesterday's refusal is still in state.json today; it has to carry its own day, not the day it "
        "is read on: %r" % (on_disk.get("session_refused_day"),))
    # Monday: a fresh process on the same home, its clock on the next session, reads the file the
    # watchdog reads. The refusal is Friday's and says so.
    later = MondayEngine(home, cfg=engine.cfg, clients={}, clock=lambda: datetime(2026, 12, 15, 9, 26,
                                                                                tzinfo=ET))
    later.load_state("2026-12-15")
    on_disk = json.load(open(os.path.join(home, "state.json")))
    assert on_disk.get("session_refused_day") == "2026-12-14", on_disk.get("session_refused_day")
    assert not (later.state or {}).get("session_refused_day"), (
        "the next day's engine adopted yesterday's refusal into its own state: %r" % (later.state,))
    assert str(later.state.get("session_date") or "") != "2026-12-14"


KEYS = ("session_refused", "session_refused_day")


def _walks(pkg_root):
    """(files visited, [(file, function, line)] for every assignment to either refusal key).

    os.walk, not os.listdir: the first version scanned monday/ at the top level only, so monday/replay/
    and every other subpackage were outside its view and the invariant it asserts was guaranteed for
    some modules and unchecked for the rest.
    """
    visited, writers, loose = [], [], []
    for root, _dirs, files in os.walk(pkg_root):
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, os.path.dirname(pkg_root)).replace(os.sep, "/")
            visited.append(rel)
            tree = ast.parse(open(path).read(), path)
            owned = set()
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assign) and any(
                            isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                            and t.slice.value in KEYS for t in sub.targets):
                        writers.append((rel, node.name, sub.lineno))
                        owned.add(id(sub))
            for sub in ast.walk(tree):                     # a writer outside any function
                if (isinstance(sub, ast.Assign) and id(sub) not in owned and any(
                        isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                        and t.slice.value in KEYS for t in sub.targets)):
                    loose.append((rel, sub.lineno))
    return visited, writers, loose


def test_no_code_path_sets_the_reason_without_the_day():
    """The invariant is structural: one function writes the pair, and nothing else writes either key."""
    visited, writers, loose = _walks(PKG)
    # the walk has to reach the subpackages, or it proves nothing about them
    assert "monday/replay/cli.py" in visited, visited[:12]
    assert "monday/replay/books.py" in visited
    assert loose == [], "a refusal key is assigned outside any function: %r" % (loose,)
    found = {(f, fn) for f, fn, _line in writers}
    assert found == {("monday/engine.py", "_mark_refused")}, (
        "these write a refusal key directly, so a refusal can exist without its day: %r"
        % (sorted(found),))
    src = open(os.path.join(PKG, "engine.py")).read()
    body = src.split("def _mark_refused")[1].split("\n    def ")[0]
    assert 'self.state["session_refused"] =' in body and 'self.state["session_refused_day"] =' in body, body


def test_clearing_the_refusal_takes_the_day_with_it(tmp_path):
    engine, now, _home = _engine_ready_to_trade(tmp_path)
    assert engine.state.get("preopen_done") is True
    engine._mark_refused("FeedRefused: the stream refused", now[0])
    assert engine.state.get("session_refused_day") == now[0].strftime("%Y-%m-%d")
    engine.save_state(now[0])
    engine.preopen(now[0])                       # the retry that succeeds
    assert not engine.state.get("session_refused")
    assert not engine.state.get("session_refused_day"), (
        "the reason was cleared and its day was left behind: %r"
        % (engine.state.get("session_refused_day"),))
    cleared = engine.state.get("refusal_cleared") or {}
    assert cleared.get("day") == now[0].strftime("%Y-%m-%d"), cleared
