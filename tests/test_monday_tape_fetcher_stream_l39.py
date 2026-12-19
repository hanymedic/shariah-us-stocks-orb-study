"""L39: a day is assembled as its windows land, not after the last one returns.

`ex.map` plus `results.append` held every payload for the day in memory before anything was merged, so
peak memory followed the day rather than the workers, and the memory floor paused new requests without
touching what had already piled up.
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


def test_the_first_window_is_merged_before_the_slow_one_finishes(tmp_path, monkeypatch):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % DAY)).write_text(json.dumps({
        "AAA": [{"t": DAY + "T09:31:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "QQQ": []}))
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                                             "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    # two separate windows: minute 31 answers at once, minute 40 takes 300 ms
    monkeypatch.setattr(F, "plan_day", lambda store, day, splits: {"AAA": {31, 40}})

    added = []

    def fake_add(tape, day, sym, q, minutes, only_minute=None):
        added.append((time.time(), q.get("t")))

    monkeypatch.setattr(F, "_add", fake_add)

    class Source:
        calls = 0

        def quotes(self, symbols, start_iso, end_iso, **_kw):
            self.calls += 1
            if "T10:10:00" in start_iso:            # 09:30 + 40 minutes: the slow window
                time.sleep(0.3)
            return {"AAA": [{"t": start_iso, "bp": 100.0, "ap": 100.02}]}

    t0 = time.time()
    F.fetch_day(DAY, str(store), Source(), str(tmp_path / "out"), {}, log=lambda *_: None, workers=2,
                available=lambda: 8 * 1024 ** 3, batch="auto")
    assert added, "nothing was merged"
    first = min(t for t, _ in added)
    assert first < t0 + 0.25, ("the first window was not merged until the slow one returned: "
                               "first merge at %.2fs, the slow window takes 0.30s" % (first - t0))
