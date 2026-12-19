"""L37: one bad day must not end a nine-hour pull.

`main` called `fetch_day` with nothing around it. Any raise - a corrupt bars file, a corporate-action
check that cannot read the store, a disk that fills on the tape write - ended the process with the rest
of the days unfetched, and nobody is awake at hour nine to restart it. The state file makes a restart
cheap, so the loop has to survive and leave the day not-done.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402

DAYS = ["2024-06-03", "2024-06-04", "2024-06-05"]


def test_a_day_that_raises_does_not_end_the_run(tmp_path, monkeypatch):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "days.json").write_text(json.dumps(DAYS))
    for d in DAYS:
        (store / "bars" / ("%s.json" % d)).write_text(json.dumps({"AAA": []}))
    out = tmp_path / "out"

    monkeypatch.setenv("APCA_API_KEY_ID", "k")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "s")
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    monkeypatch.setattr(F, "AlpacaQuotes", lambda *a, **k: object())

    tried = []

    def fake_fetch(day, *a, **k):
        tried.append(day)
        if day == DAYS[0]:
            raise RuntimeError("the bars file is not JSON")
        return {"day": day, "symbols": 0, "minutes": 0, "quotes": 0, "seconds": 0.0, "calls": 0}

    monkeypatch.setattr(F, "fetch_day", fake_fetch)
    rc = F.main(["--store", str(store), "--out", str(out), "--all"])

    assert rc == 0
    assert tried == DAYS, "the run stopped at the day that raised: %r" % (tried,)
    log = (out / "tape-progress.log").read_text()
    assert DAYS[0] in log and "the next run asks for it again" in log, log
