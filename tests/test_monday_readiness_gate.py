"""No entry today unless today's paper-account check passed.

The deployed tree had no readiness gate at all: `_entries` submitted a bracket buy with no check for
that date, the check was a script nothing ran, and a pass was a number printed to stdout. So the
paper-account check could not stop a session - it was a report arriving after the thing it was meant
to prevent.

The contract: the check writes `$PT_HOME/paper_check_<YYYY-MM-DD>.json` on pass only, and `_entries`
refuses unless that marker exists, names this session's date, and carries `pass: true`. Absence is
the refusal, because nothing is written on failure.

`tree_hash` is recorded, never refused on - the two halves do not share a recipe for computing it yet,
and refusing a correct pass because two recipes disagree is a guard satisfied by its own failure.
Tests below pin that decision so it cannot drift silently.

Every refusal test here fails if the gate is removed: with the gate gone the entry is submitted and
the "no order reached the broker" assertion is what breaks.
"""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import engine as engine_mod, marketdata              # noqa: E402

EST = fakes.EST
DAY, YESTERDAY = "2026-12-14", "2026-12-11"
CFG = {
    "accounts": {"A": {"creds": "creds_a.json"}},
    "log_files": ["system.jsonl", "decisions.jsonl", "rejections.jsonl", "fills.jsonl"],
    "rules": {"stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
              "max_quote_age_sec": 60, "no_reentry_after_stop": True, "cooldown_minutes": 30,
              "max_positions": 2, "position_pct": 10.0, "max_invested_pct": 40.0,
              "cash_guard_pct": 98.0},
    "execution": {"entry_order_type": "limit", "entry_limit_offset_cents": 1,
                  "entry_window_sec": 10, "entry_post_window_sec": 60, "entry_sample_sec": 0.5},
    "session": {"start_capital": 100000.0, "entry_window_start": "09:39",
                "entry_window_end": "15:30", "flat_by": "15:50", "confirm_by": "15:52"},
    "books": {}, "inplay": {},
}


def at(hhmm):
    return datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=EST)


def _market():
    m = marketdata.ReplayMarket(["AAA"])
    m.load({}, {"AAA": (100.00, 100.02, at("09:40"))})
    return m


def _engine(tmp_path, ready_marker=None, raw_marker=None):
    home = str(tmp_path)
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    # a deep copy: `dict(CFG)` shares the nested `session`/`execution` dicts, and a test that flips a
    # key in one engine's config then changes the fixture for every later test in the file
    eng = engine_mod.MondayEngine(home, cfg=json.loads(json.dumps(CFG)), clients={"A": client},
                                  market=_market(), clock=lambda: at("09:41"),
                                  sleep=lambda s: None)
    eng.attach_accounts()
    eng.state["session_date"] = DAY
    eng.state["preopen_done"] = True
    eng.ranks = {"AAA": 1}
    # the pre-open's tradable/active table, which a live session always has: since FIX 1 an empty
    # map refuses an entry rather than reading as "everything is tradable"
    eng.assets = {"AAA": {"symbol": "AAA", "tradable": True, "status": "active"}}
    if raw_marker is not None:
        with open(os.path.join(home, "paper_check_%s.json" % DAY), "w") as f:
            f.write(raw_marker)
    elif ready_marker is not None:
        with open(os.path.join(home, "paper_check_%s.json" % DAY), "w") as f:
            json.dump(ready_marker, f)
    return eng, client, home


def _sig():
    return {"symbol": "AAA", "ready": True, "rank": 1, "rel_strength": 2.0, "score": 7,
            "cond": {}, "ask": 100.02, "bid": 100.00, "spread_pct": 0.02,
            "bar_ts": at("09:39").isoformat()}


def _pass_marker(**over):
    doc = {"date": DAY, "pass": True, "tree_hash": "deadbeef", "account_id": "PA35T23XZ",
           "checked_at": "2026-12-14T09:30:41-05:00"}
    doc.update(over)
    return doc


def _refusals(eng):
    path = os.path.join(eng.log_dir, "decisions.jsonl")
    out = []
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and json.loads(line).get("kind") == "entries_blocked":
                out.append(json.loads(line))
    return out


def _entered(client):
    return [o for o in client.orders.values() if o.get("side") == "buy"]


# ---------------------------------------------------------------- the refusals
def test_no_marker_means_no_entry(tmp_path):
    eng, client, _ = _engine(tmp_path)
    assert eng._entries(at("09:41"), {"AAA": _sig()}) == {}
    assert _entered(client) == [], "an entry was submitted with no paper-account check for the day"
    refusals = _refusals(eng)
    assert len(refusals) == 1, refusals
    assert refusals[0]["reason"] == "paper_check_missing", refusals[0]
    assert refusals[0]["date"] == DAY, refusals[0]


def test_a_marker_for_another_day_means_no_entry(tmp_path):
    eng, client, _ = _engine(tmp_path, _pass_marker(date=YESTERDAY))
    assert eng._entries(at("09:41"), {"AAA": _sig()}) == {}
    assert _entered(client) == [], "yesterday's pass opened today"
    assert _refusals(eng)[0]["reason"].startswith("paper_check_wrong_date"), _refusals(eng)[0]


def test_pass_false_means_no_entry(tmp_path):
    eng, client, _ = _engine(tmp_path, {"date": DAY, "pass": False, "tree_hash": "x"})
    assert eng._entries(at("09:41"), {"AAA": _sig()}) == {}
    assert _entered(client) == [], "a failed check opened the session"
    assert _refusals(eng)[0]["reason"].startswith("paper_check_not_passed"), _refusals(eng)[0]


def test_an_unreadable_marker_means_no_entry(tmp_path):
    eng, client, _ = _engine(tmp_path, raw_marker="{not json at all")
    assert eng._entries(at("09:41"), {"AAA": _sig()}) == {}
    assert _entered(client) == [], "an unreadable marker opened the session"
    assert _refusals(eng)[0]["reason"].startswith("paper_check_unreadable"), _refusals(eng)[0]


# ---------------------------------------------------------------- the pass
def test_a_passing_marker_lets_the_entry_through(tmp_path):
    """The control: without it, a gate that refuses everything would pass every test above."""
    eng, client, _ = _engine(tmp_path, _pass_marker())
    eng._entries(at("09:41"), {"AAA": _sig()})
    assert _entered(client), "a passing check did not let the entry through"
    assert _refusals(eng) == [], _refusals(eng)


def test_a_marker_with_no_tree_hash_still_passes(tmp_path):
    """`tree_hash` is recorded, not refused on: the two halves have no shared recipe for it yet."""
    doc = _pass_marker()
    doc.pop("tree_hash")
    eng, client, home = _engine(tmp_path, doc)
    eng._entries(at("09:41"), {"AAA": _sig()})
    assert _entered(client), "a pass was refused for a field the engine does not compare"
    ok, why, marker = engine_mod.read_readiness(home, DAY)
    assert ok and marker.get("tree_hash") is None, (ok, why, marker)


def test_a_mismatched_tree_hash_is_recorded_not_refused(tmp_path):
    eng, client, home = _engine(tmp_path, _pass_marker(tree_hash="0" * 40))
    eng._entries(at("09:41"), {"AAA": _sig()})
    assert _entered(client), "a mismatched tree_hash refused a correct pass"
    ok, why, marker = engine_mod.read_readiness(home, DAY)
    assert ok and marker["tree_hash"].startswith("0000"), (ok, why, marker)


def test_the_refusal_is_logged_once_for_the_session_not_every_minute(tmp_path):
    eng, _, _ = _engine(tmp_path)
    for minute in ("09:41", "09:42", "09:43"):
        eng._entries(at(minute), {"AAA": _sig()})
    assert len(_refusals(eng)) == 1, _refusals(eng)


# ---------------------------------------------------------------- the unit and the reader agree
UNIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "monday", "deploy", "paper-trading-check.service")
TIMER = UNIT.replace(".service", ".timer")


def _unit_env(name):
    for line in open(name):
        line = line.strip()
        if line.startswith("Environment=") and "=" in line[len("Environment="):]:
            k, v = line[len("Environment="):].split("=", 1)
            yield k, v


def test_the_unit_writes_the_marker_where_the_reader_looks(tmp_path):
    """The check's PT_HOME and the engine's reader must name the same directory.

    A marker written to a different home than the engine reads is a gate that refuses every correct
    pass, and its reason (`paper_check_missing`) is indistinguishable from a check that failed. This
    reads the unit's own PT_HOME rather than repeating a constant, so changing one side alone fails.
    """
    env = dict(_unit_env(UNIT))
    assert "PT_HOME" in env, "the unit does not set PT_HOME"
    home = env["PT_HOME"]
    assert home == "/var/lib/paper-trading/current", home
    assert engine_mod.readiness_marker_path(home, DAY) == os.path.join(home, "paper_check_%s.json" % DAY)
    # The reader is exercised against a TEMP home, never the live one: on the box after the 09:30:30
    # check has run on a trading day the live marker exists, and a test that asserted
    # `paper_check_missing` there would fail because the product is working.
    tmp = str(tmp_path)
    assert engine_mod.readiness_marker_path(tmp, DAY) == os.path.join(tmp, "paper_check_%s.json" % DAY)
    assert engine_mod.read_readiness(tmp, DAY)[1] == "paper_check_missing"


def test_the_timer_fires_before_the_entry_window_opens():
    text = open(TIMER).read()
    assert "OnCalendar=Mon..Fri 09:30:30 America/New_York" in text, text
    assert "Unit=paper-trading-check.service" in text, text
    assert "09:30:30" < "09:39", "the check must finish before the 09:39 window opens"


def test_the_unit_can_write_the_marker_under_its_own_hardening():
    """ProtectSystem=strict plus a PT_HOME outside ReadWritePaths means the marker write fails.

    The gate would then stay closed on a check that passed, with the reason pointing at the check.
    """
    text = open(UNIT).read()
    assert "ProtectSystem=strict" in text, text
    assert "ReadWritePaths=" in text, text
    rw = [l for l in text.splitlines() if l.startswith("ReadWritePaths=")][0]
    env = dict(_unit_env(UNIT))
    # the unit grants the PARENT directory (ReadWritePaths=/var/lib/paper-trading), which covers
    # $PT_HOME below it; asserting the exact PT_HOME would fail on a correct unit
    assert os.path.dirname(env["PT_HOME"]) in rw, (env.get("PT_HOME"), rw)
    assert "/var/lib/paper-trading" in rw, rw


def test_the_unit_does_not_start_the_engine():
    """`pt-engine-run` ignores "$@" and execs the engine under its own lock."""
    text = open(UNIT).read()
    assert "pt-engine-run" not in text.replace("# NOT pt-engine-run", ""), text
    assert "/opt/paper-trading/.venv/bin/python" in text, text
    assert "tools/paper_account_check.py entry-flatten" in text, text


def test_the_unit_passes_a_symbol_and_a_size():
    """An empty argument is a refusal, and a refusal at 09:30 on Monday is the failure mode."""
    text = open(UNIT).read()
    assert "--symbol AAPL" in text, text
    assert "--qty 1" in text, text
    assert "paper_account_check.py entry-flatten" in text, text


def test_the_check_actually_writes_a_marker_the_reader_accepts(tmp_path):
    """End to end through the real writer: call it, then read with the engine's own reader.

    No source scanning and no skip. The writer is `tools/paper_account_check.py`'s `write_marker`,
    owned by another agent; the point of this test is that its file and the engine's reader are the
    same contract. If the writer's signature changes, this fails loudly rather than skipping.
    """
    import importlib.util

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "tools", "paper_account_check.py")
    spec = importlib.util.spec_from_file_location("_pac_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    home = str(tmp_path)
    written = mod.write_marker(home, DAY, "PA35T23XZ")
    assert written is not None
    ok, why, marker = engine_mod.read_readiness(home, DAY)
    assert ok, why
    assert marker["date"] == DAY and marker["pass"] is True, marker
    assert marker["account_id"] == "PA35T23XZ", marker
    # and the two halves agree on the file's name, not just on its contents
    assert mod.marker_path(home, DAY) == engine_mod.readiness_marker_path(home, DAY)


def test_a_replay_writes_its_own_marker_and_enters(tmp_path):
    """A replay has no paper account to check, so it writes the marker it is entitled to."""
    from monday import history
    eng, client, home = _engine(tmp_path)
    path = history.write_replay_marker(home, DAY)
    assert path == os.path.join(home, "paper_check_%s.json" % DAY), path
    ok, why, marker = engine_mod.read_readiness(home, DAY)
    assert ok, why
    assert marker["account_id"].startswith("replay:"), marker
    eng._entries(at("09:41"), {"AAA": _sig()})
    assert _entered(client), "the replay's own marker did not open the gate"


def test_the_replay_marker_never_lands_in_the_live_home(tmp_path, monkeypatch):
    """A replay must not be able to leave a passing marker where the live engine reads."""
    from monday import history
    live = str(tmp_path / "live")
    os.makedirs(live, exist_ok=True)
    monkeypatch.setenv("PT_HOME", live)
    replay_home = str(tmp_path / "replay")
    os.makedirs(replay_home, exist_ok=True)
    history.write_replay_marker(replay_home, DAY)
    assert os.listdir(live) == [], "the replay wrote into the live PT_HOME"
    assert os.path.exists(os.path.join(replay_home, "paper_check_%s.json" % DAY))


def test_no_configuration_opens_the_gate_without_a_marker(tmp_path):
    """The engine has one behaviour. Grep the tree: no key turns the gate off."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    hits = []
    for dirpath, _dirs, files in os.walk(root):
        if "__pycache__" in dirpath or "/.git" in dirpath:
            continue
        if os.path.abspath(dirpath) == os.path.dirname(os.path.abspath(__file__)):
            continue            # this file names the keys it is proving absent
        for name in files:
            if name.endswith(".py"):
                p = os.path.join(dirpath, name)
                try:
                    if ("paper_check" + "_required") in open(p, encoding="utf-8", errors="ignore").read():
                        hits.append(os.path.relpath(p, root))
                except OSError:
                    pass
    assert hits == [], "a switch that turns the readiness gate off exists: %r" % (hits,)
    # built rather than written, so this file is not itself a hit for the grep above
    for key in ("paper_check" + "_required", "readiness" + "_required", "skip" + "_paper_check"):
        eng, client, _ = _engine(tmp_path)
        eng.cfg.setdefault("session", {})[key] = False
        eng.cfg[key] = False
        eng._entries(at("09:41"), {"AAA": _sig()})
        assert _entered(client) == [], "config key %r opened the gate" % key


def test_the_rejection_file_names_the_reason_on_the_first_blocked_pass_only(tmp_path):
    """Four of the failing tests read `rejections.jsonl` to learn why an entry did not happen.

    A blocked session runs 6.5 hours at one pass a minute, so this must be one line per candidate on
    the first blocked pass and silence after - not hundreds of duplicates burying the reason.
    """
    eng, _, _ = _engine(tmp_path)
    for minute in ("09:41", "09:42", "09:43"):
        eng._entries(at(minute), {"AAA": _sig()})
    path = os.path.join(eng.log_dir, "rejections.jsonl")
    rows = [json.loads(line) for line in open(path) if line.strip()]
    assert len(rows) == 1, rows
    assert rows[0]["failed"] == ["paper_check_missing"], rows[0]
    assert rows[0]["symbol"] == "AAA" and rows[0]["account"] == "A", rows[0]
