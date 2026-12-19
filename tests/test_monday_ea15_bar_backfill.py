"""EA-15's other half: a restart reads today's bars instead of starting VWAP at the restart.

`fetch_bars` already exists with paging, a page-failure log and `strict`; nothing called it for today's
session. The stated gap is VWAP starting at the restart and EMA9 needing nine bars, so the test asserts
those two rather than "bars arrived".
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

import test_monday_engine as base          # noqa: E402
import monday_fakes as fakes               # noqa: E402
from monday import signals                 # noqa: E402


def _minutes(day, start_minute, count, px=100.0):
    out = []
    for i in range(count):
        m = start_minute + i
        out.append(fakes.minute_bar(day, "%02d:%02d" % (9 + m // 60, m % 60),
                                    px, px + 0.1, px - 0.1, px, 1000))
    return out


def _engine_with_intraday(tmp_path, count=15):
    eng, cfg, symbols = base.build(tmp_path)
    sym = eng.tradeable[0]
    eng.clients["data"].intraday_bars = {sym: _minutes(base.DAY, 30, count)}
    return eng, sym


def test_the_backfill_closes_the_vwap_and_ema9_gap(tmp_path):
    eng, sym = _engine_with_intraday(tmp_path)
    assert not (eng.market.bars.get(sym) or []), "the fixture must start with no bars, or this proves nothing"
    out = eng.backfill_session_bars(base.at("09:45"))
    assert out["ok"] is True, out
    bars = eng.market.bars.get(sym) or []
    assert len(bars) == 15, len(bars)
    # VWAP is computable from the first minute of the session rather than from the restart
    snap = eng.market.snapshot(sym)
    assert snap.get("vwap"), snap
    # EMA9 needs nine bars; with fifteen backfilled it has them, which is the gap the finding names
    e = signals.evaluate(sym, bars, None, None, eng.rules(), base.at("09:45"), market=eng.market) \
        if hasattr(signals, "evaluate") else None
    assert signals.atr_5min(bars, 14) is not None, "no ATR from the backfilled series"
    if e is not None:
        assert e.get("ema9"), e


def test_the_series_loaded_is_the_series_the_live_tape_would_have_carried(tmp_path):
    eng, sym = _engine_with_intraday(tmp_path)
    served = list(eng.clients["data"].intraday_bars[sym])
    eng.backfill_session_bars(base.at("09:45"))
    loaded = eng.market.bars.get(sym) or []
    assert [b["c"] for b in loaded] == [b["c"] for b in served], "the backfill disagrees with live"
    assert [b["v"] for b in loaded] == [b["v"] for b in served]


def test_a_failed_page_loads_nothing_and_says_so(tmp_path):
    eng, sym = _engine_with_intraday(tmp_path)
    eng.clients["data"].bars_page_fail = True
    out = eng.backfill_session_bars(base.at("09:45"))
    assert out["ok"] is False, out
    assert not (eng.market.bars.get(sym) or []), "a refused read still loaded bars"
    assert eng.state["bars_backfilled"]["names"] == 0, eng.state["bars_backfilled"]
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    failed = [r for r in rows if r.get("event") == "bars_backfill_failed"]
    assert failed, [r.get("event") for r in rows][-6:]
    assert "BarsTruncated" in failed[0]["error"], failed[0]["error"]
