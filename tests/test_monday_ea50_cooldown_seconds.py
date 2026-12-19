"""EA-50: the 30-minute cooldown counts seconds, and takes the broker's fill time when it says one."""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
import monday_fakes as fakes               # noqa: E402
from monday.accounts import Account        # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}
ET = timezone(timedelta(hours=-5))
DAY = "2026-12-14"


def _at(hhmmss):
    return datetime.fromisoformat("%sT%s" % (DAY, hhmmss)).replace(tzinfo=ET)


def test_the_cooldown_counts_the_seconds_it_was_short(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    # an exit at 10:00:59 used to block until 10:30:00, which is 29m01s
    assert eng._mins_since("%sT10:00:59-05:00" % DAY, _at("10:30:00")) < 30.0
    assert eng._mins_since("%sT10:00:59-05:00" % DAY, _at("10:31:00")) >= 30.0
    # a stamp from an older state file is still read the way it was written
    assert eng._mins_since("10:00", _at("10:30:00")) == 30


def test_the_stamp_carries_seconds_and_prefers_the_brokers_fill_time():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: None, clock=lambda: _at("10:00:59"))
    a._block_exit("AAA")
    assert a.blocked["AAA"] == "%sT10:00:59-05:00" % DAY, a.blocked["AAA"]
    # the broker's own fill time wins over the engine's notice time
    a._block_exit("BBB", {"filled_at": "%sT10:00:31-05:00" % DAY})
    assert a.blocked["BBB"] == "%sT10:00:31-05:00" % DAY, a.blocked["BBB"]
