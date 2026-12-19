"""Latency: 500 ms p95 over entry-window minutes only, and the 07:00 check that decides nothing."""
import json
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import marketdata                                       # noqa: E402

DAY = "2026-12-14"


def at(hhmm):
    return fakes.datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=fakes.EST)


def test_only_entry_window_minutes_can_be_untrustworthy():
    lat = {"07:05": [900, 950, 1000],          # pre-market, slow, and it decides nothing
           "09:45": [10, 20, 30],              # entry window, fast
           "10:05": [700, 800, 900],           # entry window, over 500 ms: untrustworthy
           "16:00": [800, 900, 1000]}          # after the window, outside the judgement
    rep = marketdata.latency_report(lat, 500)
    assert "10:05" in rep["minutes_over_warn"]
    cfg = {"entry_window_start": "09:39", "entry_window_end": "15:30"}
    entry = [m for m in rep["per_minute"] if cfg["entry_window_start"] <= m < cfg["entry_window_end"]]
    untrustworthy = [m for m in entry if (rep["per_minute"][m]["p95"] or 0) > 500]
    assert untrustworthy == ["10:05"], "pre-market and post-window minutes are not in the judgement"


def test_the_engine_counts_untrustworthy_minutes_over_the_entry_window_and_logs_the_phase(tmp_path):
    from test_monday_engine import build, feed_minute
    eng, cfg, symbols = build(tmp_path)
    assert eng.cfg["data"]["latency_p95_warn_ms"] == 500
    now = at("10:00")
    eng.market.latency["10:00"] = [10, 20, 900]          # p95 over 500 ms inside the entry window
    eng.market.latency["07:05"] = [900, 950, 1000]       # pre-market, must not count
    feed_minute(eng, "10:00", {}, {}, now)
    rep = eng.state["latency"]
    assert "10:00" in rep["untrustworthy_minutes"] and "07:05" not in rep["untrustworthy_minutes"]
    assert "07:05" in rep["premarket_minutes"]
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    lat = [r for r in rows if r.get("event") == "latency"]
    assert lat and lat[-1]["phase"] == "entry_window" and lat[-1]["counts_for_judgement"] is True


def test_the_seven_am_check_records_connectivity_and_clock_and_decides_nothing(tmp_path):
    from test_monday_engine import build
    eng, cfg, symbols = build(tmp_path)
    eng.market.last_message_at = at("07:01")
    eng.market.first_quote_ts = "2026-12-14T12:00:02Z"    # 07:00:02 ET
    eng.market.now_fn = lambda: fakes.datetime(2026, 12, 14, 12, 0, 5, tzinfo=fakes.timezone.utc)
    rep = eng.premarket_check(at("07:00"))
    assert rep["connected"] is True and rep["figures_decide_nothing"] is True
    assert rep["clock_skew_s"] == pytest.approx(3.0, abs=0.1)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    assert [r for r in rows if r.get("event") == "premarket_check"]
    assert (eng.cfg.get("session") or {}).get("premarket_check_at") == "07:00"
