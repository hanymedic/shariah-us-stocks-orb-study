"""The two quiet failures a successor has to be able to see: a partly refused day, and a pinned rate.

A day with three refused symbols used to write a progress row identical in shape to a clean day with
slightly fewer quotes, and the per-window "stays absent" lines went to stdout rather than the log. A pull
pinned at one request a minute is not broken - it is hundreds of thousands of requests from finished -
and it looks exactly like a pull that is working.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402

DAY = "2024-06-03"


def _store(tmp_path, days=(DAY,)):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "days.json").write_text(json.dumps(list(days)))
    for d in days:
        (store / "bars" / ("%s.json" % d)).write_text(json.dumps({
            "AAA": [{"t": d + "T09:31:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "QQQ": []}))
    return store


def _patch(monkeypatch):
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                                             "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    monkeypatch.setattr(F, "plan_day", lambda store, day, splits: {"AAA": {31}})


class Refused:
    calls = 0

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        self.calls += 1
        raise OSError("the connection dropped")


def test_a_partly_refused_day_says_so_in_its_row(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store = _store(tmp_path)
    r = F.fetch_day(DAY, str(store), Refused(), str(tmp_path / "out"), {}, log=lambda *_: None,
                    workers=1, available=lambda: 8 * 1024 ** 3)
    assert r["refused"] == 1, r
    r2 = F.fetch_day(DAY, str(store), type("S", (), {"calls": 0, "quotes": staticmethod(
        lambda *a, **k: {"AAA": [{"t": a[1], "bp": 1.0, "ap": 1.01}]})})(), str(tmp_path / "out2"), {},
        log=lambda *_: None, workers=1, available=lambda: 8 * 1024 ** 3)
    assert r2["refused"] == 0, r2


def test_the_run_total_and_the_per_window_lines_reach_the_log(tmp_path, monkeypatch):
    _patch(monkeypatch)
    store = _store(tmp_path)
    out = tmp_path / "out"
    monkeypatch.setenv("APCA_API_KEY_ID", "k")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "s")
    monkeypatch.setattr(F, "AlpacaQuotes", lambda *a, **k: Refused())
    rc = F.main(["--store", str(store), "--out", str(out), "--all", "--workers", "1"])
    assert rc == 0
    log = (out / "tape-progress.log").read_text()
    assert "symbols refused" in log, log
    assert "stays absent" in log, "the per-window lines still only went to stdout:\n%s" % log


def test_a_pinned_rate_says_so_once():
    said = []
    src = F.AlpacaQuotes("k", "s", calls_per_minute=240, sleep=lambda s: None,
                         log=said.append, jitter=lambda a, b: 1.0)
    src.min_interval = 30.0                       # pinned: two requests a minute
    src.pinned_since = time.time() - 901          # and it has been pinned for fifteen minutes
    src._note_stall()
    assert len(said) == 1 and "pinned" in said[0] and "30.0s" in said[0], said
    src._note_stall()
    assert len(said) == 1, "the stall line must be written once, not every request"
    src.min_interval = src.base_interval          # back at full speed: the mark resets
    src._note_stall()
    assert src.pinned_since is None and src.stall_logged is False
