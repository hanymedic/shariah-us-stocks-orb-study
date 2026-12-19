"""The flatten backstop: two obligations checked by the thing itself.

L15 made the 15:50 timer exit quietly when the engine holds the lock, and the 15:52 confirmation sits
behind the same lock, so a stuck engine makes both processes do nothing - the check that would have
caught a failed flatten disappears exactly when it is needed. The watchdog cannot cover it: its signal
is a heartbeat older than 180 s, so its earliest alert after a missed flatten is about 15:53, a slow
engine still writing heartbeats never trips it, and it cannot tell busy from stuck.

So `monday/backstop.py` checks `close_1550` at 15:51 and `close_confirmed` at 15:53, repeats every
60 s until 15:56, writes `alert_backstop.json`, and does nothing else: no chain write, no cancel, no
sell, no flatten, and it never holds the lock while it waits.
"""
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest   # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tests"))
import monday_fakes as fakes                      # noqa: E402

from monday import accounts, backstop, engine     # noqa: E402

DAY = "2026-12-14"

# The backstop's own instants, fixed here rather than derived. These five tests are about the loop -
# when it alerts, what it writes, that it never holds the lock - not about the calendar. Without this
# the loop calls deadlines(), which reads state.json, finds none (these homes write no state), and
# builds a broker client to read the calendar; it then passed here only because that call fails on a
# box with no keys. A suite that passes because the network is broken is not evidence.
LIMITS = {"flat_by": "15:50", "confirm_by": "15:52", "flat_at": "15:51", "confirm_at": "15:53",
          "stop_after": "15:56", "source": "fixed in the test"}


def _at(hhmmss):
    return datetime.fromisoformat("%sT%s" % (DAY, hhmmss)).replace(tzinfo=backstop.ET)


def _home(tmp_path, records, heartbeat=None):
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    with open(os.path.join(home, "log", "decisions.jsonl"), "w") as f:
        for r in records:
            # no setdefault here: a record the engine writes carries its own `ts_et`, and a fixture
            # that invents one proves a filter the engine's own records never satisfied
            f.write(json.dumps(dict(r)) + "\n")
    if heartbeat is not None:
        with open(os.path.join(home, "heartbeat.json"), "w") as f:
            json.dump(heartbeat, f)
    # a session that ran: the pre-open wrote the day and did not refuse it, which is what makes a
    # missing record a finding rather than a holiday
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": DAY, "preopen_done": True, "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)
    return home


def _normal_session(**extra):
    recs = [{"kind": "entry_decision", "at": "09:41:00", "symbol": "AAA",
             "ts_et": "%s 09:41:00 ET" % DAY},
            {"kind": "exit", "at": "10:20:00", "symbol": "AAA", "rule": "target",
             "ts_et": "%s 10:20:00 ET" % DAY}]
    recs.extend(extra.get("extra") or [])
    return recs


def _hold_the_lock(home):
    return engine.acquire_lock(home)


def _no_broker_calls(monkeypatch):
    """The backstop must never reach the broker: any exit or flatten call fails the test."""
    def boom(*a, **k):
        raise AssertionError("the backstop reached the broker")
    monkeypatch.setattr(accounts.Account, "exit_position", boom, raising=False)
    monkeypatch.setattr(accounts.Account, "flatten_all", boom, raising=False)
    monkeypatch.setattr(accounts.Account, "cancel", boom, raising=False)


def test_a_missing_flat_at_1551_alerts_once_and_touches_nothing(tmp_path, monkeypatch):
    home = _home(tmp_path, _normal_session(),
                 heartbeat={"at_utc": "%sT15:50:05+00:00" % DAY, "pid": os.getpid(),
                            "session_closed": False, "accounts": {"A": {"positions": 1}}})
    holder = _hold_the_lock(home)
    assert holder is not None
    _no_broker_calls(monkeypatch)
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    head_before = None
    if os.path.exists(os.path.join(home, "log", "head.json")):
        head_before = open(os.path.join(home, "log", "head.json")).read()

    moment = backstop.check(home, _at("15:51:05"), engine_holds_lock=True)
    assert [a["kind"] for a in moment] == ["flat_missing"], moment

    alerts = backstop.run(home, now=_at("15:51:05"), sleep=lambda s: None, limits=LIMITS)
    assert [a["kind"] for a in alerts].count("flat_missing") == 1, (
        "the same missing obligation must alert once across the repeats: %r" % (alerts,))
    assert client.calls == [] and client.posted == [] and client.cancelled == [] and client.patched == []
    assert (open(os.path.join(home, "log", "head.json")).read() if head_before is not None else None) == head_before, \
        "the backstop wrote the chain"
    assert not os.path.exists(os.path.join(home, "log", "decisions.jsonl.bak"))
    doc = json.load(open(os.path.join(home, backstop.ALERT_FILE)))
    kinds = [a["kind"] for a in doc["alerts"]]
    assert doc["day"] == DAY and kinds[0] == "flat_missing" and kinds.count("flat_missing") == 1, kinds
    # the lock is still the holder's, and the backstop did not keep it
    assert engine.acquire_lock(home) is None, "the backstop kept the lock"
    holder.close()


def test_a_present_flat_at_1551_is_quiet(tmp_path, monkeypatch):
    home = _home(tmp_path, _normal_session(extra=[{"kind": "close_1550", "at": "15:50:00",
                                                "ts_et": "%s 15:50:00 ET" % DAY,
                                                "accounts": {"A": {"positions_left": 0,
                                                                   "pending_left": 0}}}]))
    holder = _hold_the_lock(home)
    _no_broker_calls(monkeypatch)
    assert backstop.check(home, _at("15:51:05"), engine_holds_lock=True) == []
    alerts = backstop.run(home, now=_at("15:51:05"), sleep=lambda s: None, limits=LIMITS)
    assert not [a for a in alerts if a["kind"] == "flat_missing"], alerts
    holder.close()


def test_a_missing_confirmation_at_1553_alerts(tmp_path, monkeypatch):
    home = _home(tmp_path, _normal_session(extra=[{"kind": "close_1550", "at": "15:50:00",
                                                "ts_et": "%s 15:50:00 ET" % DAY,
                                                "accounts": {"A": {"positions_left": 0,
                                                                   "pending_left": 0}}}]))
    holder = _hold_the_lock(home)
    _no_broker_calls(monkeypatch)
    alerts = backstop.check(home, _at("15:53:05"), engine_holds_lock=True)
    assert [a["kind"] for a in alerts] == ["confirm_missing"], alerts
    backstop.run(home, now=_at("15:53:05"), sleep=lambda s: None, limits=LIMITS)
    assert json.load(open(os.path.join(home, backstop.ALERT_FILE)))["alerts"][0]["obligation"] == "close_confirmed"
    holder.close()


def test_a_free_lock_with_the_records_present_is_quiet(tmp_path, monkeypatch):
    """GR-7 ends the engine's process at the confirmation, so a free lock is the normal evening.

    It used to mean "the 15:50 timer took the lock and ran the close". What silences the backstop is
    the record, not the lock: here both records are there, so a free lock raises nothing.
    """
    home = _home(tmp_path, _normal_session())
    _no_broker_calls(monkeypatch)
    with open(os.path.join(home, "log", "decisions.jsonl"), "a") as f:
        f.write(json.dumps({"kind": "close_1550", "at": "2026-12-14 15:50:01 ET",
                            "ts_et": "2026-12-14 15:50:01 ET",
                            "accounts": {"A": {"closed": 1, "positions_left": 0,
                                               "pending_left": 0}}}) + "\n")
        f.write(json.dumps({"kind": "close_confirmed", "at": "2026-12-14 15:52:01 ET",
                            "ts_et": "2026-12-14 15:52:01 ET", "problems": []}) + "\n")
    assert backstop.check(home, _at("15:51:05"), engine_holds_lock=False) == []
    assert backstop.run(home, now=_at("15:51:05"), sleep=lambda s: None, limits=LIMITS) == []
    assert not os.path.exists(os.path.join(home, backstop.ALERT_FILE))


def test_a_free_lock_with_no_flatten_record_alerts(tmp_path, monkeypatch):
    """The engine died at 14:00: no process, no record, and nothing else that would flatten."""
    home = _home(tmp_path, _normal_session())
    _no_broker_calls(monkeypatch)
    # `engine_holds_lock=False` means no engine process is running, which under GR-7 is the normal
    # evening - so the alert must say the lock is FREE. It said "held" before FIX 6, which was the
    # inversion: the alarm described the opposite of the state it was given.
    alerts = backstop.check(home, _at("15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_missing"], alerts
    assert alerts[0]["lock"] == "free", alerts[0]


def test_the_loop_stops_at_1556_and_alerts_once_per_obligation(tmp_path, monkeypatch):
    home = _home(tmp_path, _normal_session())
    holder = _hold_the_lock(home)
    _no_broker_calls(monkeypatch)
    sleeps = []
    alerts = backstop.run(home, now=_at("15:51:05"), sleep=lambda s: sleeps.append(s),
                   limits=LIMITS)
    assert [a["kind"] for a in alerts] == ["flat_missing", "confirm_missing"], alerts
    assert len(sleeps) <= 5, "the loop must stop at 15:56, not run to the close"
    holder.close()


def test_the_loop_never_consults_the_calendar_when_its_instants_are_given(tmp_path, monkeypatch):
    """Pinned instants mean no calendar read. Before this, these tests passed on a box with no keys
    because the broker call failed, not because it was never made."""
    def boom(*a, **k):
        raise AssertionError("the backstop consulted the calendar although its instants were given")
    monkeypatch.setattr(backstop, "deadlines", boom)
    home = _home(tmp_path, [])
    # the point of this test is the calendar, not the verdict: with no records at 15:51 the backstop
    # now alerts, which is the GR-7 change, and the calendar is still never consulted
    alerts = backstop.run(home, now=_at("15:51:05"), sleep=lambda s: None, limits=LIMITS)
    # the point of this test is the calendar, not the verdict: with no records the backstop now
    # alerts on both obligations, which is the GR-7 change, and the calendar is still never consulted
    assert {a["kind"] for a in alerts} == {"flat_missing", "confirm_missing"}, alerts


def test_a_holiday_owes_nothing_and_the_backstop_is_silent(tmp_path, monkeypatch):
    """A day that never had a session is not a day that lost its records.

    The pre-open refuses a session it cannot time (a holiday, an unreadable calendar) and records
    `session_refused`. Nothing is owed, so a missing `close_1550` is not a finding - and the same field
    is what the watchdog reads, so this is one rule in two places.
    """
    home = _home(tmp_path, [])
    _no_broker_calls(monkeypatch)
    with open(os.path.join(home, "state.json"), "w") as f:
        f.write(json.dumps({"session_date": "2026-12-14", "preopen_done": False,
                            "session_refused": "calendar read failed: http 500"}))
    assert backstop.check(home, _at("15:51:05"), engine_holds_lock=False) == []
    assert backstop.check(home, _at("15:54:05"), engine_holds_lock=False) == []


def test_a_session_that_pre_opened_and_lost_its_records_still_alerts(tmp_path, monkeypatch):
    home = _home(tmp_path, [])
    _no_broker_calls(monkeypatch)
    with open(os.path.join(home, "state.json"), "w") as f:
        f.write(json.dumps({"session_date": "2026-12-14", "preopen_done": True,
                            "flat_by": "15:50", "confirm_by": "15:52"}))
    alerts = backstop.check(home, _at("15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_missing"], alerts
