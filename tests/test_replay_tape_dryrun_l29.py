"""L29: a dry run must not mark the day done.

`tape_fetcher.fetch_day`'s dry-run branch wrote `state[day] = {"done": sorted(done | set(per_symbol)),
...}` and called `_write_state` before returning. Every symbol the plan touched was therefore recorded
as DONE in `tape-state.json` without a single quote being fetched - so a real run afterwards skipped
them ("a symbol already done") and the day was recorded as complete with zero quotes in the tape. A
dry run that destroys the run it was checking.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday.replay import tape_fetcher as F          # noqa: E402

DAY = "2024-06-03"


class _Source:
    calls = 0

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        self.calls += 1
        return {s: [{"t": start_iso, "bp": 100.0, "ap": 100.02, "bs": 1, "as": 1}] for s in symbols}


def _store(tmp_path):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % DAY)).write_text(json.dumps({"AAA": [{"t": DAY + "T09:31:00-05:00",
                                                                        "o": 1, "h": 1, "l": 1, "c": 1,
                                                                        "v": 1}], "QQQ": []}))
    return store


def _patch(monkeypatch):
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                                             "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    monkeypatch.setattr(F, "plan_day", lambda store, day, splits: {"AAA": {31}})


def test_a_dry_run_marks_nothing_done(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _patch(monkeypatch)
    out = tmp_path / "out"
    state = {}
    r = F.fetch_day(DAY, str(store), _Source(), str(out), state, dry_run=True, log=lambda *_: None)

    assert r is not None and r["quotes"] == 0
    assert state == {}, "the dry run wrote the caller's state: %r" % (state,)
    assert not (out / "tape-state.json").exists(), (
        "the dry run wrote tape-state.json, so the next real run would skip every symbol")


def test_a_real_run_after_a_dry_run_still_fetches(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _patch(monkeypatch)
    out = tmp_path / "out"
    src = _Source()

    F.fetch_day(DAY, str(store), src, str(out), {}, dry_run=True, log=lambda *_: None)
    calls_after_dry = src.calls
    # a real run reads the state file back, exactly as main() does
    state = json.load(open(str(out / "tape-state.json"))) if (out / "tape-state.json").exists() else {}
    r = F.fetch_day(DAY, str(store), src, str(out), state, dry_run=False, log=lambda *_: None)

    assert src.calls > calls_after_dry, "the real run made no request: the dry run marked the day done"
    assert r is not None and r["symbols"] >= 1, r
