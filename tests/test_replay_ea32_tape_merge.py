"""EA-32: a second fetch pass merges into the day's tape file; it never writes over it.

On main, fetch_day started from `tape = {}` and wrote that over tape/<day>.json, so a pass that
pulled only the minutes the gate says are missing left the day holding only those minutes.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402

DAY = "2024-06-03"


def _store(tmp_path):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % DAY)).write_text(json.dumps({"AAA": [], "QQQ": []}))
    return store


def _patch(monkeypatch):
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1,
                                                      "v": 1}], "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})


class _Src:
    calls = 0

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        self.calls += 1
        syms = [symbols] if isinstance(symbols, str) else list(symbols)
        return {s: [{"t": start_iso, "bp": 200.0, "ap": 200.02}] for s in syms}


OLD = {"AAA": {"31": [[1860.5, 100.0, 100.02, None]], "32": [[1920.5, 101.0, 101.02, None]]},
       "BBB": {"40": [[2400.5, 50.0, 50.01, None]]}}


def _seed(out):
    os.makedirs(os.path.join(out, "tape"), exist_ok=True)
    path = os.path.join(out, "tape", "%s.json" % DAY)
    json.dump(OLD, open(path, "w"))
    return path


def test_a_partial_pull_keeps_every_record_already_on_disk(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    path = _seed(out)
    F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                pull={"AAA": {33, 34}})
    tape = json.load(open(path))
    assert tape["AAA"]["31"] == OLD["AAA"]["31"] and tape["AAA"]["32"] == OLD["AAA"]["32"]
    assert tape["BBB"] == OLD["BBB"]                          # a symbol this pass never asked for
    assert sorted(tape["AAA"], key=int) == ["31", "32", "33", "34"]


def test_a_minute_already_on_disk_is_kept_as_it_was(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    path = _seed(out)
    F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                pull={"AAA": {31, 35}})
    tape = json.load(open(path))
    assert tape["AAA"]["31"] == OLD["AAA"]["31"]              # the disk copy wins on the same minute
    assert tape["AAA"]["35"][0][1] == 200.0


def test_a_crash_before_the_rename_leaves_the_old_file_whole(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    path = _seed(out)

    def boom(*_a, **_k):
        raise OSError("simulated crash between the write and the rename")

    monkeypatch.setattr(F.os, "replace", boom)
    with pytest.raises(OSError):
        F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                    pull={"AAA": {33}})
    assert json.load(open(path)) == OLD


def test_an_unreadable_day_file_is_not_written_over(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    path = _seed(out)
    open(path, "w").write("{not json")
    with pytest.raises(F.TapeUnreadable):
        F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                    pull={"AAA": {33}})
    assert open(path).read() == "{not json"


def _seal(d, start, unsealed=False):
    os.makedirs(d, exist_ok=True)
    json.dump({"holdout_start": start, "rules_sha256": "x", "unsealed": unsealed},
              open(os.path.join(d, "HOLDOUT-SEAL.json"), "w"))


def test_a_day_inside_a_closed_seal_is_refused_and_nothing_is_fetched(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    path = _seed(out)
    seal = str(tmp_path / "replay")
    _seal(seal, "2024-01-01")
    src = _Src()
    with pytest.raises(F.SealedDay):
        F.fetch_day(DAY, str(store), src, out, {}, log=lambda *_: None, workers=1, batch=True,
                    pull={"AAA": {33}}, seal_dir=seal)
    assert src.calls == 0 and json.load(open(path)) == OLD


def test_an_unsealed_holdout_or_a_development_day_is_fetched(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store, out = _store(tmp_path), str(tmp_path / "out")
    _seed(out)
    seal = str(tmp_path / "replay")
    _seal(seal, "2025-12-12")                                  # DAY is development
    assert F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                       pull={"AAA": {33}}, seal_dir=seal)
    _seal(seal, "2024-01-01", unsealed=True)                   # the holdout was opened
    assert F.fetch_day(DAY, str(store), _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                       pull={"AAA": {34}}, seal_dir=seal)
