"""L31: a reader cannot see the writer's half-finished append, so no false chain_broken.

`_append_locked` writes the record and then replaces `head.json`. A reader arriving between those two
writes sees a head that does not cover the newest record and reports "head is not the last record of
any log file". `watchdog state` runs exactly that verification against a live session, so the L15 lock
produced false `chain_broken` alerts - and a false chain_broken is the fastest way to teach the reader
that the alert means nothing.

The reader now takes the same OS lock as the writer, in shared mode. The writer holds it exclusively
for one append, so the wait is one append, and readers do not exclude each other.
"""
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.chain import Chain, canonical, recompute_hash   # noqa: E402


def _chain(tmp_path, n=20):
    log = os.path.join(str(tmp_path), "log")
    ch = Chain(log, ["system.jsonl"])
    for i in range(n):
        ch.append("system.jsonl", {"i": i, "ts_et": "2026-12-14 10:00:00 ET"})
    return ch, log


def test_a_verify_issued_mid_append_does_not_report_a_broken_chain(tmp_path):
    ch, log = _chain(tmp_path)
    assert ch.verify(strict=False)[0]

    # a writer mid-append: the record is in the file, head.json has not been replaced yet
    holder = ch._os_lock()          # the writer's exclusive lock
    holder.__enter__()
    path = os.path.join(log, "system.jsonl")
    head = json.load(open(os.path.join(log, "head.json")))
    rec = {"i": 999, "log": "system.jsonl", "ts_et": "2026-12-14 10:00:01 ET", "prev": head["head"]}
    rec["hash"] = recompute_hash(rec)
    with open(path, "a") as f:
        f.write(canonical(rec) + "\n")

    result = {}

    def reader():
        result["ok"], result["error"] = ch.verify(strict=False)[0], ch.last_error

    t = threading.Thread(target=reader)
    t.start()
    time.sleep(0.2)                 # the reader is now blocked on the lock, not reading
    assert "ok" not in result, "the reader did not wait for the writer's lock"

    # the writer finishes: head.json now covers the new record
    head["head"] = rec["hash"]
    head.setdefault("files", {}).setdefault("system.jsonl", {})
    head["files"]["system.jsonl"] = {"count": 21, "last": rec["hash"]}
    tmp = os.path.join(log, "head.json.tmp")
    json.dump(head, open(tmp, "w"))
    os.replace(tmp, os.path.join(log, "head.json"))
    holder.__exit__(None, None, None)
    t.join(timeout=5)

    assert result.get("ok") is True, "a reader mid-append reported the chain broken: %r" % (result,)


def test_a_genuinely_broken_chain_is_still_reported(tmp_path):
    ch, log = _chain(tmp_path)
    assert ch.verify(strict=False)[0]
    head = json.load(open(os.path.join(log, "head.json")))
    head["head"] = "0000000000000000"
    json.dump(head, open(os.path.join(log, "head.json"), "w"))

    ok, _n, _first = ch.verify(strict=False)
    assert not ok and "not the last record" in ch.last_error, ch.last_error


def test_the_watchdog_state_reading_of_a_live_session_is_not_broken(tmp_path):
    """The consumer that mattered: `watchdog state` verifies while the engine is writing."""
    from monday import watchdog

    ch, log = _chain(tmp_path)
    with open(os.path.join(str(tmp_path), "heartbeat.json"), "w") as f:
        json.dump({"at_utc": "2026-12-14T15:00:00+00:00", "pid": os.getpid(), "chain_ok": True}, f)
    ch.append("system.jsonl", {"i": 100, "ts_et": "2026-12-14 10:00:02 ET"})
    doc = watchdog.state(str(tmp_path), now=time.time())
    assert doc["chain"]["ok"] is not False
