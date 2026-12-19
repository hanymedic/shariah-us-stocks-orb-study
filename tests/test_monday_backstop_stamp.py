"""The backstop was satisfied by the thing it exists to catch.

GR-7's backstop reads the day's records out of `log/decisions.jsonl` with
`if not ts or ts.startswith(day)`: a record that cannot say when it happened counted as today's.
`close_1550` and `close_confirmed` were the only two records in that file written with no `ts_et`
at all (`chain.append` fills `ts_et` from `ts`, and neither record carried either), so every
`close_1550` ever written looked like today's. From the second session onward the backstop found a
record, concluded the flatten had run, and said nothing - whether the flatten had run or not. The
last guard between a failed 15:50 flatten and a position held overnight was quiet by construction.

Two more of the same shape sat next to it: `check()` tested the *kind* of the record and never its
payload, so a `close_1550` that recorded a position still open silenced it just the same, and a
`close_confirmation_failed` - the 15:52 zero check running and finding the account not empty - was
counted among the records that mean the check ran, and raised nothing.

What this test drives: the engine's own `close()` and `confirm()` for the stamps and the payload
shape (real producer output, not a fixture), and `backstop.check()` against records built the way
the engine builds them for the reading rules.
"""
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import backstop, marketdata                             # noqa: E402
from monday.engine import MondayEngine                              # noqa: E402

DAY, NEXT = "2026-12-14", "2026-12-15"
EST = fakes.EST
POOL = 190
LIMS = {"tries": 1, "interval": 0}


def _at(day, hhmmss):
    return datetime.fromisoformat("%sT%s" % (day, hhmmss)).replace(tzinfo=EST)


def _vol_base():
    minutes = {}
    for i in range(0, 390):
        minutes["%02d:%02d" % (9 + (30 + i) // 60, (30 + i) % 60)] = 1000.0
    return {s: dict(minutes) for s in ("S001", "QQQ")}


def _engine(tmp_path):
    """A real engine on a real home, far enough along to close and confirm."""
    home = str(tmp_path)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = json.load(open(os.path.join(here, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = fakes.make_pool(tmp_path, n=POOL)
    cfg["vol_baseline"] = {"provided": _vol_base()}
    symbols = ["S%03d" % i for i in range(1, POOL + 1)] + ["QQQ"]
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(symbols)}
    clients = {"data": fakes.FakeAccountClient("data", daily_bars=daily),
               "A": fakes.FakeAccountClient("A", prices={"S001": (100.0, 100.01)}),
               "B": fakes.FakeAccountClient("B", prices={"S001": (100.0, 100.01)})}
    now = _at(DAY, "15:50:00")
    market = marketdata.LiveMarket(symbols, now_fn=lambda: now)
    eng = MondayEngine(home, cfg=cfg, market=market, clients=clients,
                       clock=lambda: now, sleep=lambda s: None)
    eng.attach_accounts(clients)
    return home, eng


def _records(home, kind):
    path = os.path.join(home, "log", "decisions.jsonl")
    out = []
    for line in open(path):
        line = line.strip()
        if line:
            r = json.loads(line)
            if r.get("kind") == kind:
                out.append(r)
    return out


def _home(tmp_path, records, day=DAY):
    """A session that ran: the pre-open wrote the day, and the records are the engine's own shape."""
    home = str(tmp_path)
    os.makedirs(os.path.join(home, "log"), exist_ok=True)
    with open(os.path.join(home, "log", "decisions.jsonl"), "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": day, "preopen_done": True, "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)
    return home


def _stamped(hhmmss, day=DAY):
    return "%s %s ET" % (day, hhmmss)


def _flat(positions_left=0, pending_left=0, day=DAY):
    return {"kind": "close_1550", "ts_et": _stamped("15:50:01", day), "ts": _stamped("15:50:01", day),
            "at": "15:50", "accounts": {"A": {"closed": 1, "positions_left": positions_left,
                                              "pending_left": pending_left},
                                        "B": {"closed": 0, "positions_left": 0, "pending_left": 0}}}


def _confirmed(day=DAY):
    return {"kind": "close_confirmed", "ts_et": _stamped("15:52:01", day), "ts": _stamped("15:52:01", day),
            "at": _stamped("15:52:01", day), "problems": []}


# ---------------------------------------------------------------- the producer
def test_the_close_records_carry_the_day_the_backstop_reads(tmp_path):
    """Asserted from what `close()` and `confirm()` actually write, not from a fixture."""
    home, eng = _engine(tmp_path)
    eng.close(_at(DAY, "15:50:00"))
    eng.confirm(_at(DAY, "15:52:00"))

    flat = _records(home, "close_1550")
    assert len(flat) == 1, flat
    assert str(flat[0].get("ts_et") or "").startswith(DAY), \
        "close_1550 carries no day stamp, so the backstop reads it as every day's: %r" % (flat[0],)

    conf = _records(home, "close_confirmed") + _records(home, "close_confirmation_failed")
    assert len(conf) == 1, conf
    assert str(conf[0].get("ts_et") or "").startswith(DAY), \
        "the confirmation carries no day stamp: %r" % (conf[0],)


def test_the_flatten_record_says_what_each_account_was_left_holding(tmp_path):
    """The payload `check()` now reads: per-account positions and working orders left behind."""
    home, eng = _engine(tmp_path)
    eng.close(_at(DAY, "15:50:00"))
    accounts = _records(home, "close_1550")[0]["accounts"]
    assert set(accounts) == {"A", "B"}, accounts
    for name, row in accounts.items():
        assert "positions_left" in row and "pending_left" in row, (name, row)


# ---------------------------------------------------------------- the reading rules
def test_an_unstamped_close_record_is_not_evidence_of_today(tmp_path):
    """The old shape, written with no date at all, used to silence the backstop forever."""
    home = _home(tmp_path, [{"kind": "close_1550", "at": "15:50"},
                            {"kind": "close_confirmed", "at": "15:52"}])
    alerts = backstop.check(home, _at(DAY, "15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_missing"], alerts
    alerts = backstop.check(home, _at(DAY, "15:53:05"), engine_holds_lock=False)
    assert "confirm_missing" in [a["kind"] for a in alerts], alerts


def test_a_position_left_on_the_flatten_record_alerts(tmp_path):
    home = _home(tmp_path, [_flat(positions_left=1), _confirmed()])
    alerts = backstop.check(home, _at(DAY, "15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_incomplete"], alerts
    assert alerts[0]["accounts"]["A"]["positions_left"] == 1, alerts[0]


def test_a_working_order_left_on_the_flatten_record_alerts(tmp_path):
    home = _home(tmp_path, [_flat(pending_left=2), _confirmed()])
    alerts = backstop.check(home, _at(DAY, "15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_incomplete"], alerts


def test_a_failed_confirmation_alerts(tmp_path):
    """`close_confirmation_failed` means the zero check ran and found something: that is the alarm."""
    failed = dict(_confirmed(), kind="close_confirmation_failed",
                  problems=[{"account": "A", "positions": ["S001"]}])
    home = _home(tmp_path, [_flat(), failed])
    alerts = backstop.check(home, _at(DAY, "15:53:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["confirm_failed"], alerts
    assert alerts[0]["problems"][0]["account"] == "A", alerts[0]


def test_the_real_sessions_records_do_not_silence_the_next_day(tmp_path):
    """Yesterday's clean close must not stand in for today's: the bug, end to end, from real output."""
    home, eng = _engine(tmp_path)
    eng.close(_at(DAY, "15:50:00"))
    eng.confirm(_at(DAY, "15:52:00"))
    assert backstop.check(home, _at(DAY, "15:53:05"), engine_holds_lock=False) == []

    # the next day: same home, the pre-open has written its own day, nothing has closed yet
    with open(os.path.join(home, "state.json"), "w") as f:
        json.dump({"session_date": NEXT, "preopen_done": True, "flat_by": "15:50",
                   "confirm_by": "15:52"}, f)
    alerts = backstop.check(home, _at(NEXT, "15:51:05"), engine_holds_lock=False)
    assert [a["kind"] for a in alerts] == ["flat_missing"], alerts
    alerts = backstop.check(home, _at(NEXT, "15:53:05"), engine_holds_lock=False)
    assert "confirm_missing" in [a["kind"] for a in alerts], alerts
