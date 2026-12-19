"""B2 (SPEC v09 §11.5): the holdout seal is one file at the data root, not one per --out folder.

The seal used to be kept in each run's --out. A fresh --out found no seal, so a later
--holdout-start was accepted there and the sealed days were replayed as development - the holdout
could be read by naming a new folder. `--no-holdout` did the same, and the tape fetcher refused a
sealed day only when the caller named the folder the seal was in.

Now the seal sits with the data (`<store>/HOLDOUT-SEAL.json`); the replay and the fetcher both read
it whatever --out they write to. A run whose holdout start disagrees with it, or that would read a
sealed day, is refused, and the fetcher refuses a sealed day by default. The authorized path stays
open: once the seal records the unseal, a run on any --out replays the holdout (A2B-53).
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli, holdout                        # noqa: E402
from monday.replay import tape_fetcher as F                   # noqa: E402
from monday.replay.gate import rules_sha256                   # noqa: E402

DAYS = ["2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"]
BOUNDARY = "2025-02-03"


def _setup(tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"position_pct": 20}))
    store = cli._SyntheticStore(DAYS)
    root = str(tmp_path / "store")
    os.makedirs(os.path.join(root, "bars"))
    for day in store.days:
        json.dump(store.bars(day), open(os.path.join(root, "bars", "%s.json" % day), "w"))
    json.dump(store.days, open(os.path.join(root, "days.json"), "w"))
    return str(rules), root


def _sealed(tmp_path):
    rules, root = _setup(tmp_path)
    out = str(tmp_path / "out-first")
    assert cli.main(["--store", root, "--out", out, "--rules", rules,
                     "--holdout-start", BOUNDARY]) == 0
    return rules, root


def _last_day(out):
    hold = os.path.join(out, "holdout", "report.json")
    if os.path.exists(hold):
        return json.load(open(hold))["meta"]["last_day"]
    return json.load(open(os.path.join(out, "report.json")))["meta"]["last_day"]


def test_the_seal_is_written_at_the_data_root(tmp_path):
    rules, root = _sealed(tmp_path)
    assert os.path.exists(os.path.join(root, holdout.SEAL_NAME))
    assert holdout.sealed_boundary(root) == BOUNDARY


def test_a_fresh_out_with_a_later_holdout_start_is_refused(tmp_path):
    rules, root = _sealed(tmp_path)
    fresh = str(tmp_path / "out-fresh")
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", fresh, "--rules", rules,
                  "--holdout-start", "2025-02-04"])
    assert "disagrees with the seal" in str(e.value), e.value
    assert not os.path.exists(os.path.join(fresh, "report.md")), (
        "a new --out read the sealed day 2025-02-03 as development")


def test_a_fresh_out_with_no_holdout_is_refused(tmp_path):
    rules, root = _sealed(tmp_path)
    fresh = str(tmp_path / "out-unbounded")
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", fresh, "--no-holdout"])
    assert "sealed" in str(e.value)
    assert not os.path.exists(os.path.join(fresh, "report.md"))


def test_a_fresh_out_with_no_boundary_argument_reads_the_seal_and_holds_the_holdout_back(tmp_path):
    rules, root = _sealed(tmp_path)
    fresh = str(tmp_path / "out-plain")
    assert cli.main(["--store", root, "--out", fresh, "--rules", rules]) == 0
    assert _last_day(fresh) == "2025-02-02"


def test_a_seal_left_in_an_out_folder_is_not_quietly_ignored(tmp_path):
    rules, root = _setup(tmp_path)
    out = str(tmp_path / "out-legacy")
    os.makedirs(out)
    holdout.seal(rules, out, BOUNDARY)                  # the old layout: a seal in --out only
    with pytest.raises(SystemExit) as e:
        cli.main(["--store", root, "--out", out, "--rules", rules, "--holdout-start", "2025-02-04"])
    assert "data root" in str(e.value)
    assert not os.path.exists(os.path.join(out, "report.md"))


def test_the_authorized_unseal_opens_the_holdout_for_every_out(tmp_path):
    """§11.5's single sealed final run still works: unsealed with the frozen rules' hash, the
    holdout is replayed - and on a new --out too, because the seal is the data's."""
    rules, root = _sealed(tmp_path)
    final = str(tmp_path / "out-final")
    assert cli.main(["--store", root, "--out", final, "--rules", rules,
                     "--unseal", rules_sha256(rules)]) == 0
    assert holdout.is_unsealed(root)
    assert _last_day(final) == "2025-02-04"
    again = str(tmp_path / "out-after")
    assert cli.main(["--store", root, "--out", again, "--rules", rules]) == 0
    assert _last_day(again) == "2025-02-04"


# ---------------------------------------------------------------- the fetcher
FDAY = "2024-06-03"


class _Src:
    calls = 0

    def quotes(self, symbols, start_iso, end_iso, **_kw):
        self.calls += 1
        syms = [symbols] if isinstance(symbols, str) else list(symbols)
        return {s: [{"t": start_iso, "bp": 200.0, "ap": 200.02}] for s in syms}


def _fetch_store(tmp_path, monkeypatch):
    store = tmp_path / "fstore"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % FDAY)).write_text(json.dumps({"AAA": [], "QQQ": []}))
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1,
                                                      "v": 1}], "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    return str(store)


def _seal_at(d, start, unsealed=False):
    json.dump({"holdout_start": start, "rules_sha256": "x", "unsealed": unsealed},
              open(os.path.join(d, holdout.SEAL_NAME), "w"))


def test_the_fetcher_refuses_a_sealed_day_by_default(tmp_path, monkeypatch):
    store = _fetch_store(tmp_path, monkeypatch)
    _seal_at(store, "2024-01-01")
    out, src = str(tmp_path / "tape-out"), _Src()
    with pytest.raises(F.SealedDay):
        F.fetch_day(FDAY, store, src, out, {}, log=lambda *_: None, workers=1, batch=True,
                    pull={"AAA": {33}})                    # no seal_dir named
    assert src.calls == 0
    assert not os.path.exists(os.path.join(out, "tape", "%s.json" % FDAY))


def test_the_fetcher_fetches_a_development_day_and_an_unsealed_holdout(tmp_path, monkeypatch):
    store = _fetch_store(tmp_path, monkeypatch)
    out = str(tmp_path / "tape-out")
    _seal_at(store, "2025-12-12")                            # FDAY is development
    assert F.fetch_day(FDAY, store, _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                       pull={"AAA": {33}})
    _seal_at(store, "2024-01-01", unsealed=True)             # the holdout was opened
    assert F.fetch_day(FDAY, store, _Src(), out, {}, log=lambda *_: None, workers=1, batch=True,
                       pull={"AAA": {34}})
