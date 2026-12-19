"""GR-7: the process runs one session and ends, so the next day starts from nothing.

The engine's loop never exited. `flat_by`, `confirm_by`, `closed` and `confirmed` were read once and
the process ran forever, so on day two `state` still said `preopen_done: true` for day one and
`on_minute` raised "session rolled over without a pre-open" every minute; the 09:20 pre-open unit and
the 12:40 close and confirm units found the lock held by the running engine and exited. Tuesday
traded nothing and the only trace was a `cycle_error` a minute.

The fix is that the loop writes the day's end at the confirmation and returns, so systemd starts the
next day's process, and a process started after that instant does nothing at all rather than confirm
a second time.

What this test drives: two consecutive sessions in one test process, each its own `MondayEngine` on
the same home (as systemd starts them), on a scripted market whose prints arrive through the stream's
own `on_trade` at real minute boundaries. A clock that reaches 16:10 without the loop returning is
the defect, and it raises instead of hanging, so the failure at 2c6cbbe is a failure and not a
timeout.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import marketdata, watchdog                             # noqa: E402
from monday.engine import MondayEngine, run_session                  # noqa: E402

DAY1, DAY2 = "2026-12-14", "2026-12-15"
EST = fakes.EST
POOL = 190


def at(day, hhmm, sec=0):
    return datetime.fromisoformat("%sT%s:%02d" % (day, hhmm, sec)).replace(tzinfo=EST)


# ---------------------------------------------------------------- the scripted market
class Clock:
    """The engine's wall clock. It moves only when the engine sleeps: one minute per cycle.

    The tape is delivered inside that sleep, which is where the stream lives in a real session: the
    last prints of the minute that is ending, then the first prints of the minute that is starting,
    both before the next decision cycle runs. A clock that reaches `hard_stop` means the loop was
    still alive after the session it was supposed to end.
    """

    def __init__(self, start, hard_stop="16:10"):
        self.now = start
        self.tape = None
        self.hard_stop = hard_stop
        self.moves = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        if float(seconds) >= 55:                       # the session loop's wait for the next minute
            minute = self.now.replace(second=0, microsecond=0)
            if self.tape is not None:
                self.tape(minute, minute + timedelta(minutes=1))
            self.now = minute + timedelta(minutes=1, seconds=1)
            self.moves += 1
        else:                                          # a cancel's quarter second, a fill poll
            self.now = self.now + timedelta(seconds=float(seconds))
        if self.now.strftime("%H:%M") >= self.hard_stop:
            raise AssertionError(
                "the session loop was still running at %s on %s: the process outlived its session"
                % (self.now.strftime("%H:%M"), self.now.strftime("%Y-%m-%d")))


class Tape:
    """Two names printing every minute of the regular session, through the stream's own entry point.

    S001 rises 5 cents a minute on 3,000 shares a minute against a 1,000 baseline, so it is 7/7 from
    the opening range onward and both accounts enter it; QQQ is flat, so condition 6 holds. The
    first print of each minute lands in the first second of that minute, which is the print that
    must not become a candle until its minute is over.
    """

    def __init__(self, market, day):
        self.stream = fakes.TradeStream(market, day=day)
        self.day = day
        self.opened = set()

    @staticmethod
    def price(sym, minute):
        if sym == "QQQ":
            return 500.0
        i = (minute.hour * 60 + minute.minute) - (9 * 60 + 30)
        return round(100.0 + 0.05 * max(0, i), 2)

    def _open(self, minute):
        if minute in self.opened:
            return
        self.opened.add(minute)
        hhmm = minute.strftime("%H:%M")
        for sym in ("S001", "QQQ"):
            px = self.price(sym, minute)
            self.stream.quote(sym, round(px - 0.01, 2), px, hhmm, 0.1)
            self.stream.trade(sym, px, 1500, hhmm, 0.2)

    def _late(self, minute):
        hhmm = minute.strftime("%H:%M")
        for sym in ("S001", "QQQ"):
            # a cent and a half above the opening print, so every minute closes green (c4)
            self.stream.trade(sym, round(self.price(sym, minute) + 0.015, 2), 1500, hhmm, 30.0)

    def __call__(self, minute, next_minute):
        if "09:30" <= minute.strftime("%H:%M") <= "15:49":
            self._late(minute)
        if "09:30" <= next_minute.strftime("%H:%M") <= "15:49":
            self._open(next_minute)


class FakeStream:
    """No socket and no key: the tape is the feed. It stands where SipStream stands."""

    def __init__(self):
        self.stop_flag = False

    def run(self):
        while not self.stop_flag:
            time.sleep(0.01)

    def close(self):
        self.stop_flag = True


# ---------------------------------------------------------------- the acceptance home
def vol_base():
    """The baseline for the two names that print.

    A 190-name baseline is 74,000 entries and the engine writes state.json every cycle, which is a
    real cost of the live design and makes a two-day test take minutes. The pool-wide baseline is
    asserted by the scripted day (tests/test_monday_scripted_day.py); this test is about the process
    boundary, so it carries only what S001 and QQQ are judged on.
    """
    minutes = {}
    for i in range(0, 390):
        h, m = 9 + (30 + i) // 60, (30 + i) % 60
        minutes["%02d:%02d" % (h, m)] = 1000.0
    return {s: dict(minutes) for s in ("S001", "QQQ")}


def home_config(tmp_path):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = json.load(open(os.path.join(here, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = fakes.make_pool(tmp_path, n=POOL)
    cfg["vol_baseline"] = {"provided": vol_base()}
    cfg["session"]["preopen_at"] = "09:25"
    return cfg


def brokers():
    """The two accounts and the data client, as the broker holds them across both sessions."""
    symbols = ["S%03d" % i for i in range(1, POOL + 1)] + ["QQQ"]
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(symbols)}
    data = fakes.FakeAccountClient("data", daily_bars=daily)
    return {"data": data,
            "A": fakes.FakeAccountClient("A", prices={"S001": (100.0, 100.01)}),
            "B": fakes.FakeAccountClient("B", prices={"S001": (100.0, 100.01)})}


def session(home, cfg, clients, day, start="09:29"):
    """One session's process: a fresh engine on the same home, a fresh clock, the tape as the feed."""
    clock = Clock(at(day, start))
    market = marketdata.LiveMarket(["S%03d" % i for i in range(1, POOL + 1)] + ["QQQ"], now_fn=clock)
    clock.tape = Tape(market, day)
    fakes.clear_day(home, day)           # each day's readiness marker, as the 09:30:30 check writes it
    eng = MondayEngine(home, cfg=cfg, market=market, clients=clients, clock=clock, sleep=clock.sleep)
    return run_session(home, stream=FakeStream(), engine=eng), eng, clock


def records(eng, name):
    path = os.path.join(eng.log_dir, name)
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def state(home):
    return json.load(open(os.path.join(home, "state.json")))


def kinds(eng, name):
    return [r.get("kind") or r.get("event") for r in records(eng, name)]


# ---------------------------------------------------------------- the day
def test_one_process_per_session_and_the_next_day_starts_fresh(tmp_path):
    home = str(tmp_path)
    cfg = home_config(tmp_path)
    clients = brokers()

    day1, eng1, clock1 = session(home, cfg, clients, DAY1)
    assert day1.get("exit") == "confirmed", day1
    assert day1["session_end"]["day"] == DAY1
    assert clock1.moves, "the first session never ran a cycle"
    # the day's end is on disk, not only in memory: that is what the next process reads
    assert state(home)["session_end"]["day"] == DAY1
    assert "session_end" in kinds(eng1, "system.jsonl")
    # and the day actually traded, closed and confirmed
    assert "entry_decision" in kinds(eng1, "decisions.jsonl")
    assert "close_1550" in kinds(eng1, "decisions.jsonl")
    assert "close_confirmed" in kinds(eng1, "decisions.jsonl")

    # ---- the next day: a new process on the same home, as systemd starts it
    day2, eng2, clock2 = session(home, cfg, clients, DAY2)
    assert day2.get("exit") == "confirmed", day2
    assert day2["session_end"]["day"] == DAY2
    assert state(home)["session_date"] == DAY2, "the second session never pre-opened for its own day"
    assert state(home)["session_end"]["day"] == DAY2
    # the second day pre-opened, traded and closed on its own deadlines, in its own process
    entries = [r for r in records(eng2, "decisions.jsonl") if r.get("kind") == "entry_decision"]
    assert entries, "the second session took no entry"
    assert [r for r in records(eng2, "decisions.jsonl") if r.get("kind") == "close_1550"]
    confirmed = [r for r in records(eng2, "decisions.jsonl")
                 if r.get("kind") == "close_confirmed" and str(r.get("at", "")).startswith(DAY2)]
    assert len(confirmed) == 1, "the second day confirmed %d times" % len(confirmed)
    # no cycle on the second day raised "session rolled over without a pre-open"
    errors = [r for r in records(eng2, "system.jsonl") if r.get("event") == "cycle_error"]
    assert errors == [], errors[:2]


def test_a_process_started_after_the_confirmation_does_nothing(tmp_path):
    """systemd restarts on failure, and a manual restart is possible: neither may confirm twice."""
    home = str(tmp_path)
    cfg = home_config(tmp_path)
    clients = brokers()
    day1, eng1, _clock1 = session(home, cfg, clients, DAY1)
    assert day1.get("exit") == "confirmed"
    before = len([r for r in records(eng1, "decisions.jsonl") if r.get("kind") == "close_confirmed"])

    late, eng_late, clock_late = session(home, cfg, clients, DAY1, start="16:30")
    assert late.get("skipped") == "session already ended", late
    assert clock_late.moves == 0, "a process started after the day's end ran a cycle"
    after = len([r for r in records(eng_late, "decisions.jsonl") if r.get("kind") == "close_confirmed"])
    assert after == before, "the late process confirmed the day a second time"


def test_the_watchdog_does_not_call_the_end_of_the_day_an_incident(tmp_path):
    """The engine is meant to be gone after the confirmation; an alert every evening trains him off it."""
    home = str(tmp_path)
    cfg = home_config(tmp_path)
    clients = brokers()
    session(home, cfg, clients, DAY1)

    at_evening = at(DAY1, "16:00")
    alerts = watchdog.check(home, now=at_evening, pid_alive=lambda pid: False)
    # the two kinds this guard is about. Any other kind in the list is a different finding and is not
    # this test's business (chain_broken is one, and it is reported separately).
    loud = [a for a in alerts if a.get("kind") in ("engine_stale", "process_stopped")
            and a.get("alert", True) is not False]
    assert loud == [], "the watchdog raised %r after the recorded end of the session" % (loud,)
    quiet = [a for a in alerts if a.get("kind") in ("engine_stale", "process_stopped")]
    assert quiet and all(a.get("severity") == "informational" for a in quiet), alerts

    # the day before any end is recorded is still an incident: the guard must not swallow a real death
    st = state(home)
    st.pop("session_end", None)
    json.dump(st, open(os.path.join(home, "state.json"), "w"))
    alerts = watchdog.check(home, now=at_evening, pid_alive=lambda pid: False)
    assert any(a.get("kind") == "process_stopped" and a.get("alert", True) for a in alerts), alerts
