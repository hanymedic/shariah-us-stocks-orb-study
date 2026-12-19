"""L15: one lock for every writer, and an OS lock inside the chain.

Two processes flatten the accounts at 15:50 - `paper-close.timer` runs `monday.engine close` while
the engine's own loop also calls `close()` at `flat_by` - and `acquire_lock` was taken only in
`run_session`, not in `main()`'s `preopen`, `close`, `confirm` or `minute` branches. In the same
minute two processes cancel and flatten the same two accounts, each with its own refresh.

The chain had the same shape one level down: `Chain.append` serialised with `threading.Lock`, which
does not cross processes, so two writers read the same head and both appended, and one record's
`prev` pointed at a head that was no longer the last line.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday import engine                      # noqa: E402
from monday.chain import Chain                 # noqa: E402


def test_a_timer_command_exits_quietly_while_the_engine_holds_the_lock(tmp_path, monkeypatch):
    """`monday.engine close` under a held lock must do nothing at all: no state, no order, no log."""
    home = str(tmp_path)
    with open(os.path.join(home, "config.json"), "w") as f:
        json.dump({"log_files": ["system.jsonl"]}, f)
    holder = engine.acquire_lock(home)
    assert holder is not None, "the fixture must hold the lock, or this proves nothing"

    built = []
    real = engine.MondayEngine

    def spy(*a, **k):
        built.append(a)
        return real(*a, **k)

    monkeypatch.setattr(engine, "MondayEngine", spy)
    rc = engine.main(["close", "--home", home])

    assert rc == 0, "a timer that finds the engine holding the lock exits 0, it does not fail"
    assert not built, "the command built the engine and did work while another process held the lock"
    log_dir = os.path.join(home, "log")
    assert not os.path.exists(log_dir) or not os.listdir(log_dir), "it wrote to the log"


def test_the_engine_itself_still_takes_the_lock(tmp_path):
    """The lock the timers now respect is the same one the session loop takes."""
    holder = engine.acquire_lock(str(tmp_path))
    assert holder is not None
    assert engine.acquire_lock(str(tmp_path)) is None, "a second acquire must fail while it is held"
    holder.close()
    again = engine.acquire_lock(str(tmp_path))
    assert again is not None, "releasing the lock must let the next process in"
    again.close()


_APPEND = r'''
import os, sys
sys.path.insert(0, sys.argv[1])
from monday.chain import Chain
ch = Chain(sys.argv[2], ["system.jsonl"])
for i in range(200):
    ch.append("system.jsonl", {"i": i, "pid": os.getpid()})
'''


def test_two_processes_appending_two_hundred_records_each_leave_one_verifiable_chain(tmp_path):
    """Two writers, 400 records, one chain: it must verify and the manifest must agree."""
    log = os.path.join(str(tmp_path), "log")
    procs = [subprocess.Popen([sys.executable, "-c", _APPEND, ROOT, log],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for _ in range(2)]
    for p in procs:
        out, err = p.communicate(timeout=180)
        assert p.returncode == 0, err.decode()[-2000:]

    ch = Chain(log, ["system.jsonl"])
    rep = ch.report()
    assert rep["ok"], rep
    assert rep["files"]["system.jsonl"]["records"] == 400
    with open(os.path.join(log, "head.json")) as f:
        head = json.load(f)
    assert head["files"]["system.jsonl"]["count"] == 400
    assert head["head"] == rep["files"]["system.jsonl"]["last_hash"]
