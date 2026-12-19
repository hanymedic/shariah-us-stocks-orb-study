"""Near misses: a name at six of seven, the condition that stopped it, and the cap that bounds it."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

DAY = "2026-12-14"


def at(hhmm):
    return fakes.datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=fakes.EST)


def rows(eng, kind):
    path = os.path.join(eng.log_dir, "decisions.jsonl")
    if not os.path.exists(path):
        return []
    return [r for r in (json.loads(x) for x in open(path)) if r.get("kind") == kind]


def test_a_name_at_six_of_seven_is_logged_with_the_condition_that_stopped_it(tmp_path):
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    # the 7/7 recipe from test_monday_engine, with the volume baseline raised so c5 alone fails
    eng.state["vol_base"] = {"S001": {"09:59": 3000.0}, "QQQ": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)                        # 3000 shares against a 3000 baseline: below 1.5x
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"S001": (round(bars[-1]["c"] - 0.01, 2), round(bars[-1]["c"] + 0.01, 2), now),
                 "QQQ": (499.9, 500.1, now)}, now)
    near = rows(eng, "near_miss")
    assert near and near[0]["symbol"] == "S001"
    assert near[0]["failed"] == "c5", "the volume condition is the one that stopped it"
    assert near[0]["minute"] == "10:00" and near[0]["score"] == 6
    minute = rows(eng, "near_miss_minute")
    assert minute and minute[0]["total"] >= 1
    assert minute[0]["capped"] is False and minute[0]["dropped"] == 0
    assert sum(minute[0]["by_condition"].values()) == minute[0]["total"]


def test_the_cap_bounds_the_detail_rows_and_the_count_still_records_what_was_dropped(tmp_path):
    from test_monday_engine import build
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["session"]["near_miss_per_minute"] = 2
    eng.cfg["session"]["near_miss_per_session"] = 100
    sigs = {"S%03d" % i: {"symbol": "S%03d" % i, "rank": i, "score": 6, "fail": ["c5"], "ask": 100.0,
                          "bid": 99.99, "spread_pct": 0.02, "stock_gain": 1.0, "qqq_gain": 0.2}
            for i in range(1, 8)}
    eng._near_misses(at("10:00"), sigs)
    detail = rows(eng, "near_miss")
    assert len(detail) == 2, "the per-minute cap holds the detail rows"
    minute = rows(eng, "near_miss_minute")[-1]
    assert minute["total"] == 7 and minute["logged"] == 2 and minute["dropped"] == 5
    assert minute["capped"] is True and minute["by_condition"] == {"c5": 7}
    assert minute["cap_per_minute"] == 2 and minute["cap_per_session"] == 100


def test_the_session_cap_stops_the_detail_rows_and_says_so(tmp_path):
    from test_monday_engine import build
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["session"]["near_miss_per_minute"] = 5
    eng.cfg["session"]["near_miss_per_session"] = 0
    sigs = {"S001": {"symbol": "S001", "rank": 1, "score": 6, "fail": ["c6"], "ask": 100.0, "bid": 99.99}}
    eng._near_misses(at("10:00"), sigs)
    assert rows(eng, "near_miss") == [], "the session cap is already spent"
    minute = rows(eng, "near_miss_minute")[-1]
    assert minute["total"] == 1 and minute["logged"] == 0 and minute["capped"] is True
