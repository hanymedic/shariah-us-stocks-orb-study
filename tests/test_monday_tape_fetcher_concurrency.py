"""The fetcher's worker pool, its one shared pace, its memory floor, and what a crash leaves behind.

The pull is eight to sixteen hours against a live store, unattended. A pace that is per worker instead
of per account is a 429 at three in the morning; a floor that pauses and never resumes is a fetch that
silently ends; a truncating write that dies mid-dump leaves a file the next run counts as present.
"""
import json
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402

DAY = "2024-06-03"
GB = 1024 ** 3


# ------------------------------------------------------------------ fixtures
def _store(tmp_path):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % DAY)).write_text(json.dumps({
        "AAA": [{"t": DAY + "T09:31:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "QQQ": []}))
    return store


def _patch(monkeypatch, minutes=("AAA", (31, 32, 33, 34, 35, 36, 37, 38))):
    sym, mins = minutes
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {sym: [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                                             "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    monkeypatch.setattr(F, "plan_day", lambda store, day, splits: {sym: set(mins)})


class _Counting:
    """A source that records when each request was made."""

    def __init__(self, pace=None, raise_on=None, delay=0.0):
        self.delay = delay
        self.calls = 0
        self.stamps = []
        self.lock = threading.Lock()
        self.pace = pace
        self.raise_on = raise_on

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        if self.delay:
            time.sleep(self.delay)                   # the request's own latency
        if self.pace is not None:
            self.pace()
        if self.raise_on is not None and self.calls >= self.raise_on:
            raise KeyboardInterrupt("simulated ctrl-c mid-day")
        with self.lock:
            self.calls += 1
            self.stamps.append(time.time())
        syms = [symbols] if isinstance(symbols, str) else list(symbols)
        return {s: [{"t": start_iso, "bp": 100.0, "ap": 100.02, "bs": 1, "as": 1}] for s in syms}


# ------------------------------------------------------------------ one shared pace
def test_the_pace_is_one_lock_for_the_whole_process_not_one_per_worker():
    """Eight workers under one pace must space every call by the interval, whoever made it."""
    src = F.AlpacaQuotes("k", "s", calls_per_minute=6000, sleep=lambda s: time.sleep(s))  # 10 ms
    assert abs(src.min_interval - 0.01) < 1e-9
    stamps = []

    def worker():
        src._wait_turn()
        stamps.append(time.time())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.time() - t0

    stamps.sort()
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    assert min(gaps) >= 0.008, "two calls came closer than the interval: %r" % (gaps,)
    # eight calls at one shared pace take eight intervals, not one interval divided by eight
    assert elapsed >= 0.06, "eight calls at a 10 ms pace finished in %.3fs: the pace was per worker" % elapsed
    assert src.calls == 8


def test_the_pool_raises_throughput_without_raising_the_rate(tmp_path, monkeypatch):
    """N workers do N times one worker's work in the same wall time, at the same global rate."""
    _patch(monkeypatch, ("AAA", tuple(range(31, 100, 6))))       # 12 separate windows
    store = _store(tmp_path)

    def run(workers):
        src = _Counting(delay=0.02)
        t0 = time.time()
        F.fetch_day(DAY, str(store), src, str(tmp_path / ("out%d" % workers)), {},
                    log=lambda *_: None, batch="auto", workers=workers,
                    available=lambda: 8 * GB)
        return time.time() - t0, src

    serial_s, serial_src = run(1)
    par_s, par_src = run(8)
    assert serial_src.calls >= 8 and par_src.calls == serial_src.calls
    assert par_s < serial_s * 0.6, ("eight workers were no faster than one (%.2fs vs %.2fs): the pool is "
                                    "not running in parallel" % (par_s, serial_s))


# ------------------------------------------------------------------ memory floor
def test_the_memory_floor_pauses_and_resumes():
    readings = [1 * GB, 2 * GB, 5 * GB]
    slept = []
    said = []

    def fake_sleep(sec):
        slept.append(sec)

    waited = F.wait_for_memory(4 * GB, sleep=fake_sleep, log=said.append,
                               available=lambda: readings.pop(0), interval=5.0,
                               total=lambda: 16 * GB)
    assert waited == 10.0 and len(slept) == 2, (waited, slept)
    assert any("pausing" in s for s in said) and any("resuming" in s for s in said), said


def test_an_unknown_memory_reading_does_not_stall_the_fetch():
    slept = []
    assert F.wait_for_memory(4 * GB, sleep=slept.append, available=lambda: None,
                             total=lambda: 16 * GB) == 0.0
    assert slept == []


def test_a_machine_smaller_than_the_floor_does_not_pause_forever():
    """A floor above the machine's total memory can never be met, and waiting for it would end the pull."""
    said = []
    slept = []
    assert F.wait_for_memory(4 * GB, sleep=slept.append, log=said.append,
                             available=lambda: 1 * GB, total=lambda: 1 * GB) == 0.0
    assert slept == [] and any("the floor is off" in s for s in said), said


def test_the_fetcher_pauses_under_the_floor_and_fetches_when_memory_comes_back(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store = _store(tmp_path)
    readings = [1 * GB, 1 * GB, 8 * GB, 8 * GB, 8 * GB, 8 * GB, 8 * GB, 8 * GB, 8 * GB, 8 * GB]
    src = _Counting()
    slept = []
    r = F.fetch_day(DAY, str(store), src, str(tmp_path / "out"), {}, log=lambda *_: None,
                    workers=1, mem_floor=4 * GB, sleep=slept.append,
                    available=lambda: readings.pop(0) if readings else 8 * GB,
                    total=lambda: 16 * GB)
    assert slept, "the fetcher never paused under the floor"
    assert src.calls > 0, "the fetcher paused and never resumed"
    assert r["quotes"] > 0


# ------------------------------------------------------------------ the store it must not damage
def test_a_write_that_dies_mid_dump_leaves_the_old_file_whole(tmp_path):
    target = tmp_path / "tape" / ("%s.json" % DAY)
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"AAA": {"31": [[60.0, 100.0, 100.02, None]]}}))
    before = target.read_text()

    with __import__("pytest").raises(TypeError):
        F._write_json_atomic(str(target), {"AAA": {"31": {1, 2, 3}}})    # a set is not JSON

    assert target.read_text() == before, "the target was truncated by a failed write"
    leftovers = F.clear_stale_tmp(str(tmp_path))
    assert leftovers and not list((tmp_path / "tape").glob(".*.tmp")), leftovers


def test_a_crash_mid_day_marks_nothing_done_and_leaves_no_tape(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store = _store(tmp_path)
    out = tmp_path / "out"
    src = _Counting(raise_on=0)                 # the first request dies
    state = {}
    try:
        F.fetch_day(DAY, str(store), src, str(out), state, log=lambda *_: None, workers=1,
                    available=lambda: 8 * GB)
    except KeyboardInterrupt:
        pass
    else:                                        # pragma: no cover - the fixture must raise
        raise AssertionError("the simulated crash did not propagate")
    assert state == {}, "a crashed day was marked done: %r" % (state,)
    assert not (out / "tape" / ("%s.json" % DAY)).exists()
