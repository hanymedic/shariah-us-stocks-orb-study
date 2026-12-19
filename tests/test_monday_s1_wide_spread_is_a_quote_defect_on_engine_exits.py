"""S1 (SPEC v10 §7.12, §7.9): a spread wider than 0.30% is a defective quote on the engine's own exits.

§7.12 defines a defective quote as missing, crossed, older than 5 s, or wider than 0.30%, and says
what each exit does with one: B's candle exits wait for a valid quote for at most 3 completed candles
(or the flatten), then sell at market classed `quote_defect`; the daily stop and the flatten never
wait. The live runner and the flatten both read `spread_wide` as a valid quote, so a runner sold
straight into a wide market as an ordinary candle exit, and a flatten into one recorded no defect.
"""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import monday_fakes as fakes                                     # noqa: E402
import test_monday_engine as base                                # noqa: E402

from monday.accounts import Account                              # noqa: E402


CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3,
       "time_in_force": "day", "commission_per_share": 0.005, "slippage_pct": 0.02,
       "cooldown_minutes": 30, "max_spread_pct": 0.3, "max_quote_age_sec": 5}


def rows(eng, name):
    path = os.path.join(eng.log_dir, name)
    if not os.path.exists(path):
        return []
    return [json.loads(x) for x in open(path) if x.strip()]


def wide_runner(tmp_path, now):
    eng, b, _now = base.runner_engine(tmp_path, bid=100.05, last=100.05)
    snap = {"bid": 100.05, "ask": 100.50, "last": 100.05,          # 0.45% wide, fresh, not crossed
            "quote_ts": (now - timedelta(seconds=1)).isoformat()}
    eng.market = type("M", (), {"snapshot": staticmethod(lambda sym: dict(snap))})()
    b.market = eng.market
    return eng, b, snap


def fresh(snap, t):
    snap["quote_ts"] = (t - timedelta(seconds=1)).isoformat()      # the wide quote stays fresh
    return t


def test_a_runner_candle_exit_waits_on_a_wide_spread_and_then_sells_as_quote_defect(tmp_path):
    now = base.at("10:05")
    eng, b, snap = wide_runner(tmp_path, now)
    sig = base.sig_for(100.05, ema9=100.20, vwap=99.90)          # closed below EMA9

    assert eng._b_runner_exits(fresh(snap, now), sig) == [], \
        "a candle exit sold into a 0.45% spread without waiting"
    assert eng._b_runner_exits(fresh(snap, now + timedelta(minutes=1)), sig) == []
    assert b.entries["S001"]["halves"][2]["open"] is True
    waits = [r for r in rows(eng, "quotes.jsonl") if r.get("reason") == "spread_wide"]
    assert len(waits) == 2, "the waits on the wide quote are not in quotes.jsonl"

    out = eng._b_runner_exits(fresh(snap, now + timedelta(minutes=2)), sig)
    assert out, "after three candles the runner sells"
    rec = [c for c in b.closed if c.get("symbol") == "S001"][0]
    assert rec["rule"] == "quote_defect"


def test_the_flatten_never_waits_on_a_wide_spread_and_records_the_defect():
    now = datetime(2026, 12, 14, 15, 50, tzinfo=fakes.EST)
    log = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    a = Account("A", client, dict(CFG), None, lambda n, r: log.append((n, r)) or r, clock=lambda: now,
                sleep=lambda s: None)
    a.enter("AAA", 100.0, {}, qty=10)
    a.refresh()
    snap = {"bid": 100.00, "ask": 100.45, "last": 100.01, "quote_ts": (now - timedelta(seconds=1)).isoformat()}
    a.market = type("M", (), {"snapshot": staticmethod(lambda sym: dict(snap))})()

    out = a.exit_position("AAA", "flat_by_1550", "flat_by_1550", force=True)
    assert out and out.get("status") == "filled", "the flatten waited or did not sell"
    rec = [c for c in a.closed if c["symbol"] == "AAA"][0]
    assert rec["quote_defect"] is True, "a flatten into a 0.45% spread recorded no quote defect"
    assert rec["quote_reason"] == "spread_wide"
    assert [r for n, r in log if n == "quotes.jsonl" and r.get("reason") == "spread_wide"]
