"""16 December 2026: the full five-year run was killed for memory before it wrote a report.

`_play` kept every session's bars in `bars_by_day` so that the missed book (§9) could be priced in one
pass after the last session: about 43 MB a session on the real tape, a shard grew about 100 MB a
minute, and the kernel killed shard 3 at 4.2 GB. The missed book reads nothing but the session it is
given, so it is now priced as each session finishes and the bars go with the session.

These tests hold the two things that change to account: the rows and the filled set are exactly what
the whole-run pass returned, and no session's bars outlive the next session.
"""
import gc
import os
import sys
import weakref

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli, missed, synth                    # noqa: E402

META = {"data_source": "synthetic", "synthetic": True, "no_coverage_gate": True}


def _rising(bar, spread=0.0002):
    """An ask that runs away 2.2 s into the minute, so some entries cancel and the missed book has rows."""
    o, h = bar["o"], bar["h"]
    pts = [(0.0, o), (2.2, h * 1.006), (5.0, h * 1.006), (10.0, h * 1.005), (15.0, h * 1.004),
           (25.0, h * 1.003)]
    return [(bar["i"] * 60.0 + t, round(p * (1 - spread), 4), round(p * (1 + spread), 4), round(p, 4))
            for t, p in pts]


def _store_on_disk(root, n=24, names=6):
    """24 weekdays on disk, read by the replay's own Store: 21 sessions of history, then three that
    trade. Never a result."""
    import datetime
    import json
    os.makedirs(os.path.join(root, "bars"))
    os.makedirs(os.path.join(root, "tape"))
    d, days = datetime.date(2024, 1, 1), []
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += datetime.timedelta(days=1)
    json.dump(days, open(os.path.join(root, "days.json"), "w"))
    json.dump({x: 389 for x in days}, open(os.path.join(root, "session-overrides.json"), "w"))
    for k, day in enumerate(days):
        bars = synth.make_day(seed=k + 1, symbols=names, spike=2.2 if k % 3 == 0 else 1.0,
                              trend=0.0006, vol=0.0012)
        json.dump(bars, open(os.path.join(root, "bars", day + ".json"), "w"))
        tape = {s: {str(b["i"]): [list(e) for e in (
            synth.path_from_bar(b) if (b["i"] + k) % 2 else _rising(b))] for b in bs if b}
            for s, bs in bars.items()}
        json.dump(tape, open(os.path.join(root, "tape", day + ".json"), "w"))
    return cli.Store(root)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return _store_on_disk(str(tmp_path_factory.mktemp("store") / "root"))


def _run(store, tmp_path, **kw):
    return cli.run(store.days[21:], store, str(tmp_path), dict(META), quiet=True, **kw)


def test_the_streamed_book_equals_the_whole_run_pass(store, tmp_path, monkeypatch):
    seen, got = [], {}
    add = missed.Aggregate.add

    def spy_add(self, result, day_bars):
        seen.append((result, day_bars))
        return add(self, result, day_bars)

    block = missed.report_block

    def spy_block(rows, filled, *a, **k):
        got["rows"], got["filled"] = list(rows), list(filled)
        return block(rows, filled, *a, **k)

    monkeypatch.setattr(missed.Aggregate, "add", spy_add)
    monkeypatch.setattr(missed, "report_block", spy_block)
    doc, _ = _run(store, tmp_path)
    assert "error" not in (doc["meta"].get("missed") or {}), doc["meta"].get("missed")
    assert got["rows"], "the fixture must give the missed book rows, or the test proves nothing"

    # the pass the run used to make after the last session, over every session's bars at once
    rows, filled = missed.aggregate([r for r, _ in seen], {str(r.day): b for r, b in seen})
    assert got["rows"] == rows
    assert got["filled"] == filled


def test_no_session_keeps_its_bars_past_the_next_one(store, tmp_path, monkeypatch):
    """The dict of a session's bars is unreachable once the following session starts."""
    class Bars(dict):
        pass

    refs, leaks = [], []
    inputs = cli.per_day_inputs

    def wrapped(store_, day, splits):
        out = list(inputs(store_, day, splits))
        gc.collect()
        # the previous session's dict may still sit in _play's local `day_bars`; older ones may not
        leaks.extend(d for d, r in refs[:-1] if r() is not None)
        out[0] = Bars(out[0])
        refs.append((day, weakref.ref(out[0])))
        return tuple(out)

    monkeypatch.setattr(cli, "per_day_inputs", wrapped)
    _run(store, tmp_path, compound_pass=True)
    assert len(refs) == len(store.days) - 21
    assert not leaks, "these sessions' bars were still held: %s" % sorted(set(leaks))


def test_a_broken_missed_book_is_recorded_and_the_run_finishes(store, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise ValueError("bad row")

    monkeypatch.setattr(missed, "build", boom)
    doc, _ = _run(store, tmp_path)
    assert "bad row" in str((doc["meta"].get("missed") or {}).get("error"))
    assert os.path.exists(os.path.join(str(tmp_path), "report.md"))
