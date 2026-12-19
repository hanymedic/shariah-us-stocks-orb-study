"""L28: the chain's per-cycle check is bounded, and the full one stays at the boundaries.

`Chain.verify`'s `walk` tested `if cur in seen` with `seen` a list, so walking the head chain was
O(n^2); `_mark_and_publish` called `chain.report()` every cycle, and the report re-read every record
of every file. At the day's full count - `bars.jsonl` reaches 74,100 records by the close - the
reviewer measured 29.2 s to verify and 30.3 s to report. On a one-vCPU VPS that is past the cycle's
own minute: a cycle that overruns skips minutes and the 15:50 flatten is taken on the next iteration.

What a cycle needs is not the whole day re-verified. It needs to know that what it just wrote joins
the chain and that `head.json` still describes the files. That is `report(tail=True)`: every record
after the checkpoint is re-hashed, the first one must point at the record the checkpoint ended on, and
the head must still be the last record of a file. The full verification - which is the only one that
can see an edit made before the checkpoint - stays where it belongs: pre-open, the 15:52 confirmation,
and `monday.engine verify`. The budget below is the cycle's, stated here rather than left implicit: a
tail report must finish in under two seconds on a chain at the day's full record count, and the full
report of the same chain is measured alongside it.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.chain import Chain, canonical, recompute_hash   # noqa: E402

FULL_DAY_RECORDS = 74700          # bars.jsonl at the close, as the reviewer measured it
TAIL_BUDGET_SEC = 2.0             # the cycle's budget, stated rather than implied


def _big_chain(log_dir, n=FULL_DAY_RECORDS, name="bars.jsonl"):
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, name)
    prev = "genesis"
    with open(path, "w") as f:
        for i in range(n):
            rec = {"i": i, "log": name, "ts_et": "2026-12-14 10:00:00 ET", "prev": prev}
            rec["hash"] = recompute_hash(rec)
            f.write(canonical(rec) + "\n")
            prev = rec["hash"]
    with open(os.path.join(log_dir, "head.json"), "w") as f:
        json.dump({"head": prev, "carry": None, "files": {name: {"count": n, "last": prev}}}, f)
    return path


def test_a_full_day_chain_verifies_and_its_tail_report_fits_the_cycle_budget(tmp_path):
    log = os.path.join(str(tmp_path), "log")
    path = _big_chain(log)
    ch = Chain(log, ["bars.jsonl"])

    t0 = time.perf_counter()
    full = ch.report()                       # the session-boundary check
    full_sec = time.perf_counter() - t0
    assert full["ok"], full
    assert full["files"]["bars.jsonl"]["records"] == FULL_DAY_RECORDS
    # the O(n^2) walk alone made this 20 s at this size on the untouched tree; the budget covers the
    # full check too, so the set fix is pinned as well as the tail report
    assert full_sec < 5.0, "the full report took %.2f s at %d records" % (full_sec, FULL_DAY_RECORDS)

    for i in range(5):                       # one cycle's worth of new records
        ch.append("bars.jsonl", {"i": FULL_DAY_RECORDS + i, "ts_et": "2026-12-14 15:49:00 ET"})

    t1 = time.perf_counter()
    tail = ch.report(tail=True)
    tail_sec = time.perf_counter() - t1

    assert tail["ok"], tail
    assert tail["files"]["bars.jsonl"]["records"] == FULL_DAY_RECORDS + 5
    assert tail_sec < TAIL_BUDGET_SEC, (
        "the per-cycle report took %.2f s on a %d-record chain; the cycle budget is %.1f s"
        % (tail_sec, FULL_DAY_RECORDS, TAIL_BUDGET_SEC))
    assert tail_sec < full_sec / 5.0, (
        "the tail report (%.2f s) is not materially cheaper than the full one (%.2f s)" % (tail_sec, full_sec))


def test_a_record_added_since_the_checkpoint_that_does_not_hash_is_caught(tmp_path):
    log = os.path.join(str(tmp_path), "log")
    path = _big_chain(log, n=200)
    ch = Chain(log, ["bars.jsonl"])
    assert ch.report()["ok"]
    ch.append("bars.jsonl", {"i": 999, "ts_et": "2026-12-14 10:00:00 ET"})

    lines = open(path).read().splitlines()
    rec = json.loads(lines[-1])
    rec["i"] = 1000                          # edited after it was written
    lines[-1] = canonical(rec)
    open(path, "w").write("\n".join(lines) + "\n")

    rep = ch.report(tail=True)
    assert not rep["ok"] and "does not match its hash" in rep["error"], rep


def test_a_head_that_is_not_the_last_record_is_caught_by_the_tail_report(tmp_path):
    log = os.path.join(str(tmp_path), "log")
    _big_chain(log, n=50)
    ch = Chain(log, ["bars.jsonl"])
    assert ch.report()["ok"]
    doc = json.load(open(os.path.join(log, "head.json")))
    doc["head"] = "0000000000000000"
    json.dump(doc, open(os.path.join(log, "head.json"), "w"))

    rep = ch.report(tail=True)
    # the behaviour is the claim: a head that is not the last record is refused. The wording is a
    # convenience and must not be the thing the test leans on.
    assert rep["ok"] is False, rep
    assert rep["error"], "the tail report refused the head without saying why"


def test_an_edit_before_the_checkpoint_is_the_full_verification_s_job_and_is_stated_here(tmp_path):
    """The limit of a tail check, pinned so nobody reads it as a full verification.

    A cycle verifies what it wrote. An edit made earlier in the day is caught by the full
    verification at pre-open, at the 15:52 confirmation, and by `monday.engine verify` - not by a
    cycle. That is the trade, and this test is where it is written down.
    """
    log = os.path.join(str(tmp_path), "log")
    path = _big_chain(log, n=200)
    ch = Chain(log, ["bars.jsonl"])
    assert ch.report()["ok"]

    before = os.path.getsize(path)
    lines = open(path).read().splitlines()
    rec = json.loads(lines[10])
    rec["i"] = 99                            # same byte length, so the checkpoint's offset still lands on EOF
    lines[10] = canonical(rec)
    open(path, "w").write("\n".join(lines) + "\n")
    assert os.path.getsize(path) == before

    assert ch.report(tail=True)["ok"], "a tail report is not expected to see an old edit"
    assert not ch.report()["ok"], "the full verification must see it"
