"""A 30-calendar-day window holds 19 sessions, and the baseline needs 20.

`engine.py` defaulted `days` to 30 calendar days while `vol_lookback_days` is 20, and
`signals.baseline_over_sessions` opens with `if len(days) < sessions: return None`. Executed: 19
sessions gives 0 baseline minutes, 20 gives 3. So on a window that opens on a Monday after a holiday
condition 5 could not hold for any name, the session took no entries, and `_build_vol_baseline`
logged `names_with_full_baseline: 0` with no alert and no refusal.

Two things are tested here:
- the window is derived from the session requirement with margin, not from a constant that happens to
  be about right;
- an EMPTY baseline refuses, because fix 4 only refused when the read threw, and an empty result is
  not an exception.

And one thing is guarded: widening the window must not move the baseline for a name that already had
the lookback, or the five-year replay number changes for a reason nobody asked for.
"""
import json
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import engine as engine_mod, marketdata, signals      # noqa: E402
from test_monday_engine import at, cfg_for                        # noqa: E402


def _engine(tmp_path, n=190):
    pool = fakes.make_pool(tmp_path, n=n, tradeable=n)
    cfg = cfg_for(tmp_path, pool)
    symbols = ["S%03d" % i for i in range(1, n + 1)] + ["QQQ"]
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(symbols)}
    clients = {"data": fakes.FakeAccountClient("data", daily_bars=daily),
               "A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")}
    eng = engine_mod.MondayEngine(str(tmp_path), cfg=cfg, market=marketdata.ReplayMarket(symbols),
                                  clients=clients, clock=lambda: at("09:25"))
    eng.attach_accounts()
    eng.tradeable = ["S001"]
    eng.shadow_names = ["QQQ"]
    return eng


def _bars(day_count, per_day=6):
    """`day_count` sessions of one-minute bars, counting BACK from a fixed last session.

    Counting forward from a fixed first day would make a 40-day set share no day with a 20-day set,
    and the invariance test would compare two different windows instead of a window and a longer one.
    """
    rows = []
    last = datetime(2026, 11, 30)
    for d in range(day_count):
        day = (last - timedelta(days=day_count - 1 - d)).strftime("%Y-%m-%d")
        for m in range(per_day):
            # a real New York timestamp, not a hardcoded -05:00: a fixed offset is wrong for any
            # date before the November change, and `bar_dt` then reads 09:30 as 10:30 EDT
            t = datetime.fromisoformat("%sT09:%02d:00" % (day, 30 + m)).replace(
                tzinfo=ZoneInfo("America/New_York")).isoformat()
            rows.append({"t": t, "o": 100.0, "h": 100.1, "l": 99.9, "c": 100.0,
                         # volume by DATE, not by index: the same session must carry the same
                         # volume in a 20-day set and in a 40-day set, or the invariance test
                         # compares two different histories instead of a window and a longer one
                         "v": 1000 + int(day[-2:]), "vw": 100.0})
    return {"S001": rows, "QQQ": list(rows)}


# ---------------------------------------------------------------- the window
def test_the_default_window_holds_the_lookback_with_margin(tmp_path):
    eng = _engine(tmp_path)
    eng.cfg.pop("vol_baseline", None)
    seen = {}

    def fetch(client, names, start, **kw):
        seen["start"] = start
        return _bars(24)
    import monday.marketdata as md
    real = md.fetch_bars
    md.fetch_bars = fetch
    try:
        eng._build_vol_baseline(at("09:25"))
    finally:
        md.fetch_bars = real
    started = datetime.fromisoformat(seen["start"].replace("Z", "+00:00"))
    now = at("09:25")
    calendar_days = (now - started).days
    # 20 sessions needed, 5 of margin: at five sessions per seven calendar days that is 35, plus
    # slack for a holiday inside the window
    assert calendar_days >= 35, calendar_days
    assert calendar_days <= 45, calendar_days


def test_nineteen_sessions_refuses_instead_of_trading_nothing(tmp_path, monkeypatch):
    eng = _engine(tmp_path)
    eng.cfg["vol_baseline"] = {"build": True, "days": 30}
    eng.state.pop("vol_base", None)
    monkeypatch.setattr(marketdata, "fetch_bars", lambda *a, **k: _bars(19))
    with pytest.raises(marketdata.BaselineUnavailable):
        eng._build_vol_baseline(at("09:25"))
    assert eng.state["session_refused"].startswith("vol_baseline_empty"), eng.state["session_refused"]
    events = [json.loads(l) for l in open(os.path.join(eng.log_dir, "system.jsonl")) if l.strip()]
    assert [e for e in events if e.get("event") == "vol_baseline_failed" and e.get("code") == "empty"], \
        "the empty baseline was not alerted"


def test_twenty_sessions_builds_a_baseline(tmp_path, monkeypatch):
    eng = _engine(tmp_path)
    eng.cfg["vol_baseline"] = {"build": True, "days": 30}
    eng.state.pop("vol_base", None)
    monkeypatch.setattr(marketdata, "fetch_bars", lambda *a, **k: _bars(20))
    base = eng._build_vol_baseline(at("09:25"))
    assert base and base.get("S001"), "twenty sessions produced no baseline"


# ---------------------------------------------------------------- the invariance
def test_a_wider_window_does_not_move_an_existing_baseline():
    """The last `sessions` dates decide it, so more history before them changes nothing."""
    a = signals.build_vol_baseline({"S001": _bars(20)["S001"]}, 20)["S001"]
    b = signals.build_vol_baseline({"S001": _bars(40)["S001"]}, 20)["S001"]
    assert a and b, (sorted(a), sorted(b))
    common = sorted(set(a) & set(b))
    assert common, (sorted(a), sorted(b))
    differing = {m: (a[m], b[m]) for m in common if a[m] != b[m]}
    assert differing == {}, differing
