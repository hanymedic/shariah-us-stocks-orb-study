"""A2B-45: the pull's completion is a fact about what was pulled, not about the date.

`read_state` indexed completion by the date alone, and `main` skipped every date in that index. So a
smoke run over three symbols marked the day complete, and every later run over the 190-name pool
skipped it: the state said 270 days were done that were never pulled at that width, and 887 days of
the store had to be replaced with tape 2.4x to 3.4x larger. The date is not the fact. The universe
and the symbol count are.

These tests run the real script, twice each: the first run writes the record and the second one has to
read it, so nothing here depends on the test knowing the state file's format.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PULL = os.path.join(ROOT, "monday", "deploy", "bin", "pt_pull_history.py")

DAY = "2024-01-02"          # a Tuesday, a real session, and a session trading_days() returns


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
    spec = importlib.util.spec_from_file_location("pt_pull_history_under_test", PULL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stub_market(mod, calls):
    """A broker that returns one in-session bar per symbol asked for, and counts the asks."""
    mod.load_creds = lambda: (object(), "creds_a.json")

    def fetch_bars(client, symbols, start, end, feed=None):
        calls.append(list(symbols))
        return {s: [{"t": "%sT14:31:00Z" % start[:10]}] for s in symbols}

    mod.fetch_bars = fetch_bars


def _argv(monkeypatch, tmp_path, pool, extra=()):
    argv = [PULL, "--pool", pool, "--out", str(tmp_path / "bars"),
            "--state", str(tmp_path / "state.tsv"), "--from", DAY, "--to", DAY] + list(extra)
    monkeypatch.setattr(sys, "argv", argv)
    return argv


def _state_lines(tmp_path):
    path = tmp_path / "state.tsv"
    return [ln for ln in path.read_text().splitlines() if ln.strip()] if path.exists() else []


# ---------------------------------------------------------------- the defect, end to end
def test_a_narrow_run_does_not_mark_the_date_complete_for_the_pool(monkeypatch, tmp_path, capsys):
    """The 270 days: a two-symbol smoke run, then the real pool over the same date."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    pool = _pool(tmp_path, ["AAA", "BBB", "CCC"])

    _argv(monkeypatch, tmp_path, pool, ["--symbols", "AAA,BBB"])
    assert mod.main() == 0
    assert calls == [["AAA", "BBB"]]
    assert len(_state_lines(tmp_path)) == 1

    capsys.readouterr()
    _argv(monkeypatch, tmp_path, pool)
    assert mod.main() == 0
    assert calls == [["AAA", "BBB"], ["AAA", "BBB", "CCC", "QQQ"]], (
        "the pool run skipped %s because a two-symbol run had already marked the date done: %s"
        % (DAY, capsys.readouterr().out))


def test_a_pull_that_covers_the_request_is_not_fetched_again(monkeypatch, tmp_path):
    """The other direction: the fix must not make every date look incomplete."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    pool = _pool(tmp_path, ["AAA", "BBB", "CCC"])

    _argv(monkeypatch, tmp_path, pool)
    assert mod.main() == 0
    assert len(calls) == 1
    assert mod.main() == 0
    assert len(calls) == 1, "a second run over the same universe fetched the day again"


def test_the_state_line_records_the_universe_and_the_symbol_count(monkeypatch, tmp_path):
    """The record itself: the date plus what was pulled for it."""
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    pool = _pool(tmp_path, ["AAA", "BBB"])

    _argv(monkeypatch, tmp_path, pool)
    assert mod.main() == 0
    line = _state_lines(tmp_path)[0]
    fields = line.split("\t")
    assert fields[0] == DAY and fields[1] == "ok", line
    assert "universe=" in line, line
    assert "requested=3" in line, line            # AAA, BBB and the benchmark QQQ
    assert "symbols=3" in line, line


def test_a_legacy_ok_line_is_not_taken_as_complete(monkeypatch, tmp_path, capsys):
    """A line written before the fix says a day is done and cannot say what was pulled.

    It is the shape the thin store was built on, so it is not proof: the date is fetched again.
    """
    mod = _load(monkeypatch, tmp_path)
    calls = []
    _stub_market(mod, calls)
    pool = _pool(tmp_path, ["AAA", "BBB"])
    (tmp_path / "state.tsv").write_text(
        "%s\tok\t2026-12-13T10:00:00Z\tsymbols=3\tbars=900\t1.0s\n" % DAY)

    _argv(monkeypatch, tmp_path, pool)
    assert mod.main() == 0
    assert calls, "a legacy ok line with no universe was read as this date being complete"
    assert DAY in capsys.readouterr().out


def test_dry_run_plans_the_date_a_narrow_run_left_behind(tmp_path):
    """The black-box half: the plan line, from the command line, without any broker."""
    pool = _pool(tmp_path, ["AAA", "BBB"])
    (tmp_path / "state.tsv").write_text(
        "%s\tok\t2026-12-13T10:00:00Z\tsymbols=3\tbars=900\t1.0s\n" % DAY)
    env = dict(os.environ, APP_DIR=ROOT, PT_LIB=str(tmp_path / "no-lib"),
               PT_HOME=str(tmp_path / "home"), PT_HISTORY=str(tmp_path / "history"))
    r = subprocess.run([sys.executable, PULL, "--pool", pool, "--out", str(tmp_path / "bars"),
                        "--state", str(tmp_path / "state.tsv"),
                        "--from", DAY, "--to", DAY, "--dry-run"],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "would fetch %s" % DAY in r.stdout, r.stdout + r.stderr
