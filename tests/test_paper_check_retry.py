"""SPEC v11 §7.15: a failed morning check tries again by itself, so one unfilled order at the open
does not cost the day.

On 15 December 2026 the 09:30:30 run's one-share AAPL limit stayed `new` for its 90 s and was
cancelled; no marker was written and the gate held both accounts out until the unit was started again
by hand at 09:40. These tests pin the fix: a check that fails and then passes writes the marker and
the gate opens from the next minute; a check that keeps failing leaves no marker and the gate stays
shut; the retries end at the session's last entry minute; missing keys are never retried.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)
for p in (os.path.join(ROOT, "tools"), ROOT, TESTS):
    if p not in sys.path:
        sys.path.insert(0, p)

import paper_account_check as P                                    # noqa: E402
import test_paper_account_check_adversarial as ADV                 # noqa: E402
import test_monday_readiness_gate as GATE                          # noqa: E402

UNIT = os.path.join(ROOT, "monday", "deploy", "paper-trading-check.service")


class SlowOpenBroker(ADV.FakeBroker):
    """The first `misses` entries rest `new` and never fill, as AAPL's did at 09:30:30 on 15 December."""

    def __init__(self, misses, **kw):
        super().__init__(**kw)
        self.misses = misses
        self.buys = 0

    def post(self, path, body):
        if path == "/v2/orders" and body.get("side") == "buy":
            self.buys += 1
            if self.buys <= self.misses:
                self.calls.append(("POST", path, body))
                o = self._mk(id=self._id("ord"), status="new", qty=str(body.get("qty")),
                             side="buy", symbol=body["symbol"],
                             order_class=body.get("order_class") or "")
                if "take_profit" in body:
                    self._leg(o, "sell", "limit", "held")
                if "stop_loss" in body:
                    self._leg(o, "sell", "stop", "held")
                return 200, dict(o, legs=[{"id": i, "side": self.orders[i]["side"],
                                           "type": self.orders[i]["type"]} for i in o["legs"]])
        return super().post(path, body)


class Clock:
    """New York wall time that moves only when the retry loop pauses or a try runs."""

    def __init__(self, hhmm, per_try_s=95):
        day = datetime.now(P.ET).date()
        hh, mm = hhmm.split(":")
        self.t = datetime(day.year, day.month, day.day, int(hh), int(mm), 30, tzinfo=P.ET)
        self.per_try = timedelta(seconds=per_try_s)
        self.pauses = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.pauses.append(s)
        self.t += timedelta(seconds=s)


def _args(home, retry_until="15:30", every=60):
    return argparse.Namespace(check="entry-flatten", symbol="AAPL", qty=1, wait=0.2,
                              base=P.PAPER, creds=None, home=str(home),
                              retry_until=retry_until, retry_every=every)


def _setup(monkeypatch, broker, clock):
    monkeypatch.setenv("ALPACA_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "s")
    monkeypatch.setattr(P, "AlpacaClient", lambda *a, **k: broker)
    monkeypatch.setattr(P, "now_et", clock.now)
    real_run = P.run

    def timed_run(args):
        out = real_run(args)
        clock.t += clock.per_try            # a try takes its 90 s wait and the flatten
        return out
    monkeypatch.setattr(P, "run", timed_run)


def _tries(home):
    path = os.path.join(str(home), "paper_check_tries_%s.jsonl" % P.today_et())
    return [json.loads(l) for l in open(path)] if os.path.exists(path) else []


def _marker(home):
    return os.path.join(str(home), "paper_check_%s.json" % P.today_et())


# ---------------------------------------------------------------- the two cases the fix is for
def test_a_check_that_fails_then_passes_writes_the_marker(monkeypatch, tmp_path):
    broker = SlowOpenBroker(misses=2)
    clock = Clock("09:30")
    _setup(monkeypatch, broker, clock)
    out = P.run_until_pass(_args(tmp_path), sleep=clock.sleep)
    assert out["pass"] is True and out["tries"] == 3, out
    assert os.path.exists(_marker(tmp_path)), "a retry that passed left no marker"
    rows = _tries(tmp_path)
    assert [r["pass"] for r in rows] == [False, False, True], rows
    assert all(r["try"] == i + 1 for i, r in enumerate(rows))
    assert any("did not fill" in x for x in rows[0]["reasons"]), rows[0]
    assert clock.pauses == [60, 60], clock.pauses
    # the failed tries left nothing working and nothing held
    assert broker.live_orders() == [] and broker.held() == {}, (broker.live_orders(), broker.held())


def test_the_gate_opens_the_minute_after_a_retry_passes(monkeypatch, tmp_path):
    """The engine side: blocked at 09:39, open once the retry's marker exists, said once each way."""
    eng, client, home = GATE._engine(tmp_path)
    assert eng._entries(GATE.at("09:39"), {"AAA": GATE._sig()}) == {}
    assert GATE._entered(client) == []
    with open(os.path.join(home, "paper_check_%s.json" % GATE.DAY), "w") as f:
        json.dump(GATE._pass_marker(checked_at="2026-12-14T09:40:40-05:00"), f)
    eng._entries(GATE.at("09:41"), {"AAA": GATE._sig()})
    assert GATE._entered(client), "the gate stayed shut after the check passed"
    eng._entries(GATE.at("09:42"), {"AAA": GATE._sig()})
    rows = [json.loads(l) for l in open(os.path.join(eng.log_dir, "decisions.jsonl")) if l.strip()]
    kinds = [r["kind"] for r in rows if r["kind"] in ("entries_blocked", "entries_unblocked")]
    assert kinds == ["entries_blocked", "entries_unblocked"], kinds
    opened = [r for r in rows if r["kind"] == "entries_unblocked"][0]
    assert opened["date"] == GATE.DAY and opened["checked_at"].startswith("2026-12-14T09:40")


def test_a_check_that_keeps_failing_keeps_entries_blocked(monkeypatch, tmp_path):
    broker = SlowOpenBroker(misses=10 ** 6)
    clock = Clock("15:20")
    _setup(monkeypatch, broker, clock)
    out = P.run_until_pass(_args(tmp_path), sleep=clock.sleep)
    assert out["pass"] is False
    assert not os.path.exists(_marker(tmp_path)), "a check that never passed left a marker"
    assert any("gave up" in r for r in out["reasons"]), out["reasons"]
    assert clock.now().strftime("%H:%M") >= "15:30"
    assert out["tries"] == len(_tries(tmp_path)) >= 2
    assert broker.live_orders() == [] and broker.held() == {}
    # and the engine, reading that home, refuses
    from monday import engine as engine_mod
    ok, why, _m = engine_mod.read_readiness(str(tmp_path), P.today_et())
    assert not ok and why == "paper_check_missing"


# ---------------------------------------------------------------- the edges
def test_without_retry_until_it_is_one_try(monkeypatch, tmp_path):
    """A hand-run check behaves as before: one try, its verdict."""
    broker = SlowOpenBroker(misses=1)
    clock = Clock("09:30")
    _setup(monkeypatch, broker, clock)
    out = P.run_until_pass(_args(tmp_path, retry_until=None), sleep=clock.sleep)
    assert out["pass"] is False and out["tries"] == 1
    assert clock.pauses == []


def test_a_half_day_stops_the_retries_at_its_own_last_entry_minute(monkeypatch, tmp_path):
    """flat_by 12:40 on a 13:00 close: entries end 12:20, so the retries do too, not at 15:30."""
    with open(os.path.join(str(tmp_path), "state.json"), "w") as f:
        json.dump({"session_date": P.today_et(), "flat_by": "12:40"}, f)
    assert P.retry_deadline(_args(tmp_path), str(tmp_path), P.today_et()) == "12:20"
    broker = SlowOpenBroker(misses=10 ** 6)
    clock = Clock("12:15")
    _setup(monkeypatch, broker, clock)
    out = P.run_until_pass(_args(tmp_path), sleep=clock.sleep)
    assert out["pass"] is False and out["retry_deadline"] == "12:20"
    assert clock.now().strftime("%H:%M") < "12:30", clock.now()


def test_another_days_state_does_not_move_the_deadline(tmp_path):
    with open(os.path.join(str(tmp_path), "state.json"), "w") as f:
        json.dump({"session_date": "2001-01-02", "flat_by": "12:40"}, f)
    assert P.retry_deadline(_args(tmp_path), str(tmp_path), P.today_et()) == "15:30"


def test_missing_keys_are_never_retried(monkeypatch, tmp_path):
    for var in ("ALPACA_KEY_ID", "ALPACA_SECRET_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    clock = Clock("09:30")
    monkeypatch.setattr(P, "now_et", clock.now)
    with pytest.raises(P.NoKeys):
        P.run_until_pass(_args(tmp_path), sleep=clock.sleep)
    assert clock.pauses == []


def test_a_bad_retry_until_is_refused_by_name(capsys):
    assert P.main(["entry-flatten", "--retry-until", "half past nine"]) == 2
    assert "--retry-until must be HH:MM" in capsys.readouterr().out


# ---------------------------------------------------------------- the unit that runs it
def test_the_unit_retries_and_its_timeout_covers_the_retries():
    text = open(UNIT).read()
    exec_line = [l for l in text.splitlines() if l.startswith("ExecStart=")][0]
    assert "--retry-until 15:30" in exec_line and "--retry-every 60" in exec_line, exec_line
    t = [l for l in text.splitlines() if l.startswith("TimeoutStartSec=")][0].split("=", 1)[1]
    assert t.endswith("h") and int(t[:-1]) >= 7, t
