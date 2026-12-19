"""The pull refuses the sealed holdout while the seal records it closed.

`covers` treats a state line with no `universe=` as proof of nothing, which is right: the store was
written by a puller older than A2B-45 and not one of its 1,255 lines carries the field. So every day
of the five years looks pending, and a plain `pt-pull` fetches all of them again, the 251 sealed 2026
days included, and writes over their files. The seal is the record that says which days those are.

The guard is the pull's, not the coverage question's: `covers` is untouched and the state file is
untouched. What these tests hold is the boundary - on the seal's `holdout_start` and after it a date
is refused and nothing is written for it, before it the day is fetched as always, and an open or
absent seal changes nothing.

Every test runs the real script with the broker stubbed, so nothing here depends on the network or on
the test knowing the state file's format.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PULL = os.path.join(ROOT, "monday", "deploy", "bin", "pt_pull_history.py")

HOLD = "2026-01-05"         # a Monday session, and the boundary the seal records
AFTER = "2026-01-06"        # the next session, on the sealed side
BEFORE = "2025-12-30"       # the last session before it, on the development side


def _pool(tmp_path, tickers):
    path = tmp_path / "pool.csv"
    path.write_text("rank,ticker,company\n" + "".join(
        "%d,%s,Test %s\n" % (i + 1, t, t) for i, t in enumerate(tickers)))
    return str(path)


def _load(monkeypatch, tmp_path):
    """The script as a module, with its paths pointed at tmp_path and no network under it."""
    monkeypatch.setenv("APP_DIR", ROOT)
    monkeypatch.setenv("PT_LIB", str(tmp_path / "no-lib"))
    monkeypatch.setenv("PT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PT_HISTORY", str(tmp_path / "history"))
    monkeypatch.setenv("PT_REPLAY", str(tmp_path / "replay"))
    spec = importlib.util.spec_from_file_location("pt_pull_history_under_test", PULL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seal(tmp_path, holdout_start=HOLD, unsealed=False):
    """The seal monday/replay/holdout.py writes, in the shape it writes it."""
    replay = tmp_path / "replay"
    replay.mkdir(parents=True, exist_ok=True)
    doc = {"rules_path": str(tmp_path / "RULES.md"), "rules_sha256": "0" * 64,
           "holdout_start": holdout_start, "holdout_end": "2026-12-11",
           "recorded_at": "2026-12-13T09:00:00Z", "development_days": 1255,
           "unsealed": unsealed, "unseals": []}
    if unsealed:
        doc["unseals"].append({"at": "2026-12-13T10:00:00Z", "token_sha256": "0" * 64,
                               "reason": "the authorized open"})
    path = replay / "HOLDOUT-SEAL.json"
    path.write_text(json.dumps(doc, indent=1))
    return str(path)


def _stub_market(mod, calls):
    """A broker that returns one in-session bar per symbol asked for, and counts the asks."""
    mod.load_creds = lambda: (object(), "creds_a.json")

    def fetch_bars(client, symbols, start, end, feed=None):
        calls.append((start[:10], list(symbols)))
        return {s: [{"t": "%sT14:31:00Z" % start[:10]}] for s in symbols}

    mod.fetch_bars = fetch_bars


def _argv(monkeypatch, tmp_path, pool, extra=()):
    argv = [PULL, "--pool", pool, "--out", str(tmp_path / "bars"),
            "--state", str(tmp_path / "state.tsv")] + list(extra)
    monkeypatch.setattr(sys, "argv", argv)
    return argv


def _state_lines(tmp_path):
    path = tmp_path / "state.tsv"
    return [ln for ln in path.read_text().splitlines() if ln.strip()] if path.exists() else []


def _bar_file(tmp_path, day):
    return tmp_path / "bars" / ("%s.json" % day)


# ---------------------------------------------------------------- the defect, one date at a time
def test_a_date_on_the_holdout_start_is_refused(monkeypatch, tmp_path, capsys):
    """The boundary day itself: the first sealed session, and the one a `>=` off-by-one loses."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    seal = _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", HOLD])
    assert mod.main() != 0, "a pull over the sealed boundary day exited 0"
    assert calls == [], "the sealed boundary day was fetched from the broker"
    assert not _bar_file(tmp_path, HOLD).exists(), "a bar file was written for the sealed day"
    assert _state_lines(tmp_path) == [], "the sealed day was recorded in the state file"
    out = capsys.readouterr().out
    assert "%s REFUSED" % HOLD in out, out
    assert seal in out, "the refusal does not name the seal it read: %s" % out


def test_a_date_after_the_holdout_start_is_refused(monkeypatch, tmp_path, capsys):
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", AFTER])
    assert mod.main() != 0
    assert calls == []
    assert not _bar_file(tmp_path, AFTER).exists()
    assert _state_lines(tmp_path) == []
    assert "%s REFUSED" % AFTER in capsys.readouterr().out


def test_a_date_before_the_holdout_start_is_written(monkeypatch, tmp_path):
    """The other direction: the guard must not withhold the development years it was not asked to."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", BEFORE])
    assert mod.main() == 0, "a development day before the boundary was refused"
    assert [c[0] for c in calls] == [BEFORE]
    assert _bar_file(tmp_path, BEFORE).exists()
    assert len(_state_lines(tmp_path)) == 1


def test_a_range_writes_the_open_days_and_refuses_the_sealed_ones(monkeypatch, tmp_path, capsys):
    """The real invocation: five years, a boundary inside them. The open days still run."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--from", BEFORE, "--to", AFTER])
    assert mod.main() != 0, "the run wrote what it could and exited 0 with two dates refused"
    open_days = [BEFORE, "2025-12-31", "2026-01-02"]      # the sessions before the boundary
    assert [c[0] for c in calls] == open_days, "fetched outside the development side: %s" % calls
    for day in open_days:
        assert _bar_file(tmp_path, day).exists(), day
    assert not _bar_file(tmp_path, HOLD).exists()
    assert not _bar_file(tmp_path, AFTER).exists()
    assert [ln.split("\t")[0] for ln in _state_lines(tmp_path)] == open_days
    out = capsys.readouterr().out
    assert "%s REFUSED" % HOLD in out and "%s REFUSED" % AFTER in out, out


def test_dry_run_refuses_and_does_not_plan_the_sealed_day(monkeypatch, tmp_path, capsys):
    """A plan that says "would fetch" a sealed day is the same lie as fetching it."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--from", BEFORE, "--to", AFTER, "--dry-run"])
    assert mod.main() != 0
    out = capsys.readouterr().out
    assert "would fetch %s" % BEFORE in out, out
    assert "would fetch %s" % HOLD not in out, out
    assert "would fetch %s" % AFTER not in out, out


# ---------------------------------------------------------------- the seal says otherwise
def test_an_unsealed_seal_lets_a_sealed_date_through(monkeypatch, tmp_path, capsys):
    """A2B-53: an authorized unseal changes the seal file, and the seal's own record is what counts."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    _seal(tmp_path, unsealed=True)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", HOLD])
    assert mod.main() == 0, capsys.readouterr().out
    assert [c[0] for c in calls] == [HOLD]
    assert _bar_file(tmp_path, HOLD).exists()
    assert len(_state_lines(tmp_path)) == 1


def test_a_missing_seal_behaves_as_before(monkeypatch, tmp_path):
    """No seal, no boundary: the pull is what it was. This is the case every test here runs under."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", HOLD])
    assert mod.main() == 0
    assert [c[0] for c in calls] == [HOLD]
    assert _bar_file(tmp_path, HOLD).exists()


def test_an_unreadable_seal_refuses_the_run(monkeypatch, tmp_path, capsys):
    """A seal that exists and cannot say where the boundary is is not an open one."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    replay = tmp_path / "replay"
    replay.mkdir(parents=True, exist_ok=True)
    (replay / "HOLDOUT-SEAL.json").write_text("{not json at all")
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", BEFORE])
    assert mod.main() != 0, "an unreadable seal was read as no seal and the run went ahead"
    assert calls == [], "an unreadable seal still let the pull fetch"
    assert not _bar_file(tmp_path, BEFORE).exists()
    assert "REFUSED" in capsys.readouterr().out


# ---------------------------------------------------------------- black box, from the command line
def test_the_refusal_is_in_the_process_exit_status(tmp_path):
    """Without any monkeypatching: the script as pt-pull execs it, over a sealed day."""
    _seal(tmp_path)
    pool = _pool(tmp_path, ["AAA", "BBB"])
    env = dict(os.environ, APP_DIR=ROOT, PT_LIB=str(tmp_path / "no-lib"),
               PT_HOME=str(tmp_path / "home"), PT_HISTORY=str(tmp_path / "history"),
               PT_REPLAY=str(tmp_path / "replay"))
    r = subprocess.run([sys.executable, PULL, "--pool", pool, "--out", str(tmp_path / "bars"),
                        "--state", str(tmp_path / "state.tsv"), "--date", HOLD],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "%s REFUSED" % HOLD in r.stdout, r.stdout + r.stderr
    assert not _bar_file(tmp_path, HOLD).exists()


# ---------------------------------------------------------------- B2: the seal at the data root
def test_a_seal_at_the_data_root_is_read_by_the_pull(monkeypatch, tmp_path, capsys):
    """B2 (SPEC §11.5): the replay now keeps the seal at the data root, <history>/HOLDOUT-SEAL.json.
    A pull that read only the replay's output directory would fetch every sealed day again."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    legacy = _seal(tmp_path)
    history = tmp_path / "history"
    history.mkdir(parents=True, exist_ok=True)
    os.replace(legacy, str(history / "HOLDOUT-SEAL.json"))
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool, ["--date", HOLD])
    assert mod.main() != 0, "a pull over a day the data root's seal holds back exited 0"
    assert calls == [], "the sealed day was fetched although the data root is sealed"
    assert "%s REFUSED" % HOLD in capsys.readouterr().out
