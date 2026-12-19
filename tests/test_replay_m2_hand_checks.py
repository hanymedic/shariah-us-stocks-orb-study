"""M2 hand checks: the replay's date, ranking, reset and ceiling computations on cases worked by hand.

These pin computations the methodology review found CORRECT, so each has a number worked out by hand
below. The defects the review found have their own red-before tests (test_replay_m2c*).

1. The calendar's close (§2.7): "13:00" -> 13*60 - (9*60+30) - 1 = 209; "16:00" -> 389; an int is kept.

2. The 20-session ranking (§3.1, §11.1): 22 sessions d00 .. d21, ranking day D = d21.
   The window is days[21-20 : 21] = d01 .. d20. AAA trades one bar at 10.00 x 100 = 1,000 on each of
   d01 .. d20 and 999,999 shares on d00 (outside the window) and on D itself (today): its value is
   (20 x 1,000) / 20 = 1,000.00 exactly. BBB trades on 19 of the 20 window sessions: not ranked (None).

3. The per-day reset (§11.9): every book of every day starts at 100,000.00, whatever the day before did.

4. QQQ close to close (§11.9): opens/closes d1 99/100, d2 -/102, d3 -/101 ->
   d1 = 100/99 - 1 = 0.0101010..., d2 = 102/100 - 1 = 0.02, d3 = 101/102 - 1 = -0.0098039...

5. The blank ceilings (§11.11), aggregated by the gate's run() from check_day's counts:
   1,000 required minutes and 5 blank -> 5/1000 = 0.005, not ABOVE 0.5%: pass;
   6 blank -> 0.006 > 0.005: fail.
   200 trades and 2 touching a blank -> 0.01, not above 1%: pass; 3 -> 0.015: fail.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli                    # noqa: E402
from monday.replay import corporate              # noqa: E402
from monday.replay import engine as E            # noqa: E402
from monday.replay import tape_coverage as TC    # noqa: E402


# ------------------------------------------------------------------ 1. the calendar's close
def test_the_calendar_close_index(tmp_path):
    json.dump({"2025-11-28": "13:00", "2025-12-01": "16:00", "2025-12-02": 389},
              open(str(tmp_path / cli.SESSION_OVERRIDES), "w"))

    class S:
        root = str(tmp_path)
    assert cli.load_session_ends(S()) == {"2025-11-28": 209, "2025-12-01": 389, "2025-12-02": 389}


# ------------------------------------------------------------------ 2. the ranking window
def _bar(i, v):
    return {"i": i, "o": 10.0, "h": 10.0, "l": 10.0, "c": 10.0, "v": v}


class _Store:
    def __init__(self):
        self.days = ["2024-01-%02d" % (d + 1) for d in range(22)]      # d00 .. d21

    def bars(self, day):
        k = self.days.index(day)
        rows = {"AAA": [_bar(0, 999999 if k in (0, 21) else 100)]}
        if k not in (0, 5):                     # BBB misses d05, inside the window
            rows["BBB"] = [_bar(0, 100)]
        return rows


def test_the_ranking_reads_the_twenty_sessions_before_the_day_only():
    store = _Store()
    _bars, _hist, rank, _atr, _k, _cal = cli.per_day_inputs(store, store.days[21],
                                                            corporate.Splits({}))
    assert rank["values"]["AAA"] == 1000.0
    assert rank["values"]["BBB"] is None
    assert rank["tradable"] == {"AAA"}


# ------------------------------------------------------------------ 3. the per-day reset
def test_every_book_starts_every_day_at_one_hundred_thousand():
    res = E.simulate_day("2024-03-04", {"AAA": [_bar(i, 100) for i in range(30)]}, {}, tape={})
    assert res.accounts and all(acc.start == 100000.0 for acc in res.accounts.values())


# ------------------------------------------------------------------ 4. QQQ close to close
def test_qqq_is_close_to_close_from_the_first_open():
    meta = {"qqq_opens": {"d1": 99.0}, "qqq_closes": {"d1": 100.0, "d2": 102.0, "d3": 101.0}}
    cli.derive_qqq_returns(meta)
    r = meta["qqq_daily_returns"]
    assert r["d1"] == pytest.approx(100 / 99 - 1)
    assert r["d2"] == pytest.approx(0.02)
    assert r["d3"] == pytest.approx(101 / 102 - 1)


# ------------------------------------------------------------------ 5. the blank ceilings
def _gate(tmp_path, monkeypatch, blank, trades_blank):
    store = tmp_path / "store"
    os.makedirs(str(store / "bars"))
    day = "2024-03-04"
    json.dump([day], open(str(store / "days.json"), "w"))
    json.dump({}, open(str(store / "bars" / ("%s.json" % day)), "w"))
    monkeypatch.setattr(TC, "day_inputs",
                        lambda s, d, sp: ({"AAA": [_bar(0, 1)]}, {}, None, {}, None))
    rows = [{"day": day, "symbol": "AAA", "minute": m, "role": TC.DECISION} for m in range(1000)]
    monkeypatch.setattr(TC, "check_day", lambda *a, **k: {
        "day": day, "qualifying_minutes": 1, "reads": 1000, "rows": rows, "gaps": [],
        "blank": rows[:blank], "pending": 0, "pending_blank": 0, "trades": 200,
        "trades_blank": trades_blank, "untrusted_empty": 0, "unanswered_empty": 0})
    return TC.run(str(store), days=[day], holdout_start="2025-12-12", allow_no_calendar=True)


def test_the_minutes_ceiling_is_blank_over_required_minutes(tmp_path, monkeypatch):
    doc = _gate(tmp_path / "a", monkeypatch, blank=5, trades_blank=0)
    assert doc["empty"]["minutes_share"] == pytest.approx(0.005) and doc["verdict"] == "pass"
    doc = _gate(tmp_path / "b", monkeypatch, blank=6, trades_blank=0)
    assert doc["empty"]["minutes_share"] == pytest.approx(0.006) and doc["verdict"] == "fail"


def test_the_trades_ceiling_is_blank_trades_over_trades(tmp_path, monkeypatch):
    doc = _gate(tmp_path / "a", monkeypatch, blank=0, trades_blank=2)
    assert doc["empty"]["trades_share"] == pytest.approx(0.01) and doc["verdict"] == "pass"
    doc = _gate(tmp_path / "b", monkeypatch, blank=0, trades_blank=3)
    assert doc["empty"]["trades_share"] == pytest.approx(0.015) and doc["verdict"] == "fail"
