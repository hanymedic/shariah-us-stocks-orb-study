"""RK (second part): the live ranking is computed from the same minutes, the same way, as the replay's.

SPEC §3.1 and §11.1: the hundred are the top names by the 20-session average traded value, over the
20 sessions before the session, each session counted only inside its own hours. The replay sums each
session's regular-hours minutes (`monday/replay/engine.compute_baseline`, through
`monday/replay/signals.tradable_value`). The live pre-open read Alpaca's daily bars instead
(`vw x v`), which may carry pre-market and after-hours prints, so live and replay could cut a
different hundred from the same market. The live pre-open now reads the prior sessions' minutes,
cuts them to each session's hours, and sums them with the replay's own function.
"""
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
from monday import marketdata, signals                             # noqa: E402
from monday.engine import MondayEngine                             # noqa: E402
from monday.replay import engine as replay_engine                  # noqa: E402

TODAY = "2026-12-14"
EST = fakes.EST
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sessions(n=20):
    days, d = [], 1
    while len(days) < n:
        days.append("2026-11-%02d" % d)
        d += 1
    return days


def _minutes(day, regular_volume, extended_volume=0, price=10.0):
    rows = [fakes.minute_bar(day, "09:30", price, price, price, price, regular_volume),
            fakes.minute_bar(day, "15:59", price, price, price, price, regular_volume)]
    if extended_volume:
        rows.insert(0, fakes.minute_bar(day, "08:00", price, price, price, price, extended_volume))
        rows.append(fakes.minute_bar(day, "17:30", price, price, price, price, extended_volume))
    return rows


def test_live_and_replay_give_the_same_figure_for_the_same_minutes():
    days = _sessions()
    rows = {"AAA": [b for d in days for b in _minutes(d, 1000, extended_volume=10 ** 6)],
            "BBB": [b for d in days for b in _minutes(d, 3000)]}
    live = signals.ranking_traded_value(signals.within_sessions(rows, {d: "16:00" for d in days}),
                                        days, TODAY, 20)
    # the replay's store: each session holds only its regular-hours minutes
    store = {d: {s: [b for b in signals.within_sessions({s: rows[s]}, {d: "16:00"})[s]
                     if b["t"].startswith(d)] for s in rows} for d in days}
    replay, _ = replay_engine.compute_baseline(store, TODAY)
    assert live == {k: v for k, v in replay.items() if v is not None}, (live, replay)
    assert live["AAA"] == 20000.0, "extended-hours prints were counted in the ranking: %r" % live
    assert live["BBB"] == 60000.0


def test_a_name_missing_one_of_the_twenty_sessions_does_not_rank():
    days = _sessions()
    rows = {"AAA": [b for d in days[1:] for b in _minutes(d, 1000)]}
    assert signals.ranking_traded_value(rows, days, TODAY, 20) == {}


def test_the_preopen_cuts_the_hundred_from_regular_hours_minutes_not_daily_bars(tmp_path):
    """Two names whose daily bars rank one way and whose regular-hours minutes rank the other."""
    days = _sessions()
    pool = fakes.make_pool(tmp_path, n=2, tradeable=1)
    names = ["S001", "S002"]
    hi_ext, hi_reg = names
    data = fakes.FakeAccountClient("data", daily_bars={
        # the daily bars, which carry the extended-hours prints: hi_ext looks ten times larger
        hi_ext: [fakes.day_bar(d, 10.0, 10 ** 6) for d in days],
        hi_reg: [fakes.day_bar(d, 10.0, 10 ** 5) for d in days]})
    data.intraday_bars = {
        hi_ext: [b for d in days for b in _minutes(d, 100, extended_volume=10 ** 6)],
        hi_reg: [b for d in days for b in _minutes(d, 50000)]}
    cfg = json.load(open(os.path.join(HERE, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False, "provided": {}}
    cfg["session"]["preopen_at"] = "09:25"
    now = datetime.fromisoformat("%sT09:25:00" % TODAY).replace(tzinfo=EST)
    market = marketdata.ReplayMarket(names + ["QQQ"])
    clients = {"data": data, "A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")}
    fakes.clear_day(str(tmp_path), TODAY)
    eng = MondayEngine(str(tmp_path), cfg=cfg, market=market, clients=clients, clock=lambda: now)
    eng.attach_accounts()
    eng.preopen(now, provided={"pool_size": 2, "tradeable_count": 1})
    assert eng.tradeable == [hi_reg], ("the live ranking read the daily bars: %r ranked first"
                                       % eng.tradeable)
