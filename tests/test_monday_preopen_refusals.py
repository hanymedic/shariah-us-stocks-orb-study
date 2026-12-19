"""Five ways the session could run, or record a clean close, without having looked.

Found by a line-by-line read of the ~1,500 lines of engine.py nobody had opened. All five are the
same shape: a read that failed is treated as an answer - the assets map empty means "all tradable",
an unreadable account means "empty", a baseline that could not be built means "no signals today".

The broker fake could not fail, which is why these survived every suite run: `/v2/account` and
`/v2/positions` answered 200 unconditionally in 42 test files. `FakeAccountClient(fail={...})` makes
that forgiveness deliberate, and every test here uses it.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import backstop, engine as engine_mod, marketdata    # noqa: E402
from test_monday_engine import DAY, at, cfg_for                   # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_broker(monkeypatch):
    """NET: `main` builds its own engine; its broker clients are fakes, never the real paper API.

    A home with no credentials used to get a real client that answered status 0 to every read; the
    fake that stands in for it cannot read the account, the positions or the assets either."""
    fakes.no_real_broker(monkeypatch, fail={"account", "positions", "assets"})


def _engine(tmp_path, fail=(), n=190):
    pool = fakes.make_pool(tmp_path, n=n, tradeable=n)
    cfg = cfg_for(tmp_path, pool)
    symbols = ["S%03d" % i for i in range(1, n + 1)] + ["QQQ"]
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(symbols)}
    data = fakes.FakeAccountClient("data", daily_bars=daily, fail=fail)
    market = marketdata.ReplayMarket(symbols)
    clients = {"data": data,
               "A": fakes.FakeAccountClient("A", prices={s: (100.0, 100.02) for s in symbols},
                                            fail=fail),
               "B": fakes.FakeAccountClient("B", prices={s: (100.0, 100.02) for s in symbols},
                                            fail=fail)}
    eng = engine_mod.MondayEngine(str(tmp_path), cfg=cfg, market=market, clients=clients,
                                  clock=lambda: at("09:25"))
    eng.attach_accounts()
    return eng


def _records(eng, name, kind):
    path = os.path.join(eng.log_dir, name)
    out = []
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and json.loads(line).get("kind") == kind:
                out.append(json.loads(line))
    return out


# ---------------------------------------------------------------- fix 1
def test_a_failed_assets_fetch_refuses_the_preopen(tmp_path):
    """One bad call at 09:20 used to turn off the only tradable/active check for 190 names."""
    eng = _engine(tmp_path, fail={"assets"})
    with pytest.raises(engine_mod.AssetsUnavailable):
        eng.preopen(at("09:25"))
    assert eng.state.get("preopen_done") is not True


def test_an_empty_assets_map_is_never_tradable(tmp_path):
    eng = _engine(tmp_path)
    eng.assets = {}
    assert eng._assets_ok("S001") == (False, "assets_unavailable")


# ---------------------------------------------------------------- fix 2
def test_a_close_that_could_not_read_the_broker_is_refused_by_the_backstop(tmp_path):
    eng = _engine(tmp_path)
    eng.preopen(at("09:25"))
    for acc in eng.accounts.values():
        acc.client.fail = {"account", "positions"}
    eng.close(at("15:50"))
    rec = _records(eng, "decisions.jsonl", "close_1550")[-1]
    for name, row in rec["accounts"].items():
        assert row["positions_ok"] is False, (name, row)
    home = str(tmp_path)
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": DAY, "preopen_done": True, "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)
    alerts = backstop.check(home, at("15:51"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_incomplete"], alerts


def test_the_heartbeat_says_when_the_account_could_not_be_read(tmp_path):
    eng = _engine(tmp_path)
    eng.preopen(at("09:25"))
    for acc in eng.accounts.values():
        acc.client.fail = {"positions"}
        acc.refresh()
    eng._mark_and_publish(at("09:31"), {}, False)
    hb = json.load(open(os.path.join(str(tmp_path), "heartbeat.json")))
    assert all(row["positions_ok"] is False for row in hb["accounts"].values()), hb["accounts"]


# ---------------------------------------------------------------- fix 3
def test_a_failed_account_read_does_not_set_the_opening_equity(tmp_path):
    eng = _engine(tmp_path, fail={"account"})
    with pytest.raises(engine_mod.OpeningEquityUnavailable):
        eng.preopen(at("09:25"))
    assert _records(eng, "decisions.jsonl", "daily_stop_set") == []


# ---------------------------------------------------------------- fix 4
def test_an_unreadable_baseline_refuses_the_session(tmp_path, monkeypatch):
    """The page cap refused and the missing client refused; this branch shrugged."""
    eng = _engine(tmp_path)
    eng.cfg["vol_baseline"] = {"build": True}       # force a read rather than a provided baseline
    eng.state.pop("vol_base", None)
    eng.tradeable = ["S001"]                        # the loop reads the pool the pre-open locked
    eng.shadow_names = ["QQQ"]

    def boom(*a, **k):
        raise ConnectionError("connection reset by peer")
    monkeypatch.setattr(marketdata, "fetch_bars", boom)
    with pytest.raises(marketdata.BaselineUnavailable):
        eng._build_vol_baseline(at("09:25"))
    assert eng.state.get("session_refused", "").startswith("vol_baseline_unreadable"), eng.state


# ---------------------------------------------------------------- fix 5
def test_a_failed_assets_refresh_keeps_the_previous_table(tmp_path):
    eng = _engine(tmp_path)
    eng.preopen(at("09:25"))
    good = dict(eng.assets)
    assert good, "the pre-open produced no assets to keep"
    eng.assets_at = None
    eng.clients["data"].fail = {"assets"}
    eng._refresh_assets(at("10:00"))
    assert eng.assets == good, "a failed refresh cleared a good table"
    events = [json.loads(l) for l in open(os.path.join(eng.log_dir, "system.jsonl"))
              if json.loads(l).get("event") == "assets_refresh_failed"]
    assert events and events[-1]["kept_previous"] is True, events[-1:]


def test_a_refusal_exits_2_with_a_refused_line_not_a_traceback(tmp_path, capsys):
    """At 09:26 a refusal must not look like a crash.

    These three used to propagate to the top of the process: exit 1, a traceback, no REFUSED line,
    no {"ok": false} object, and no `session_refused` in state.json.
    """
    eng = _engine(tmp_path)                     # writes the home's config.json
    assert os.path.exists(os.path.join(str(tmp_path), "config.json"))
    rc = engine_mod.main(["preopen", "--home", str(tmp_path)])
    out = capsys.readouterr()
    assert rc == 2, rc
    assert "REFUSED:" in out.err, out.err
    assert '"refused"' in out.out, out.out
    state = json.load(open(os.path.join(str(tmp_path), "state.json")))
    assert state.get("session_refused"), state


# ---------------------------------------------------------------- the dispatch
def _recorder(monkeypatch, refusal=None):
    calls = []

    def fake_run_session(home, *a, **k):
        calls.append(("run_session", home))
        if refusal is not None:
            raise refusal
        return {"ok": True}
    monkeypatch.setattr(engine_mod, "run_session", fake_run_session)
    return calls


def test_main_run_calls_run_session(tmp_path, monkeypatch, capsys):
    """`run` is the default command and it must reach run_session.

    It used to take a `pass` branch in the if/elif chain while the call sat in that chain's `else`, so
    `main(["run"])` returned 0 with run_session never called - a session that exits 0 and trades
    nothing. Asserted on a recorder, not a return code: the return code was 0 in both broken cases.
    """
    calls = _recorder(monkeypatch)
    rc = engine_mod.main(["run", "--home", str(tmp_path)])
    assert calls and calls[0][0] == "run_session", calls
    assert rc == 0, rc


def test_main_with_no_arguments_calls_run_session(tmp_path, monkeypatch):
    """No arguments at all: the command defaults to `run`, and the home defaults to ".".

    `["--home", tmp]` is NOT this case - argv[0] is then "--home", which never matched the broken
    branch, so that version of this test passed against the bug.
    """
    calls = _recorder(monkeypatch)
    monkeypatch.chdir(tmp_path)
    rc = engine_mod.main([])
    assert calls and calls[0][0] == "run_session", calls
    assert rc == 0, rc


def test_a_refusal_on_the_run_path_exits_2_and_says_so(tmp_path, monkeypatch, capsys):
    _recorder(monkeypatch, refusal=engine_mod.AssetsUnavailable("no /v2/assets"))
    rc = engine_mod.main(["run", "--home", str(tmp_path)])
    out = capsys.readouterr()
    assert rc == 2, rc
    assert "REFUSED:" in out.err, out.err
    assert '"refused"' in out.out, out.out


def test_a_bad_pool_refuses_the_session_instead_of_crashing(tmp_path, monkeypatch, capsys):
    """`universe.lock` raises UniverseError in three places and nothing caught it.

    Reachable from a truncated pool file at 09:20 - the sort of thing a bad night produces - and it
    exited 1 with a traceback, which reads as a crash rather than a refusal.
    """
    from monday import universe as universe_mod

    # preopen is stubbed rather than universe.lock, because with no credentials the calendar read
    # fails first and would be the refusal under test instead. What this proves is the mapping:
    # UniverseError is in the handler's tuple and reaches the same exit-2 contract as the other four.
    def boom(self, *a, **k):
        raise universe_mod.UniverseError("pool holds 12 names, the approved pool is 190")
    monkeypatch.setattr(engine_mod.MondayEngine, "preopen", boom)
    rc = engine_mod.main(["preopen", "--home", str(tmp_path)])
    out = capsys.readouterr()
    assert rc == 2, rc
    assert "REFUSED:" in out.err and "UniverseError" in out.err, out.err
    assert '"refused"' in out.out, out.out
