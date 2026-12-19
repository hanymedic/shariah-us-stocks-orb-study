"""EA-44: the decision latency is measurable, survives the session, and above 60 s it refuses.

`accounts.stamp()` writes "%Y-%m-%d %H:%M:%S ET" and `parse_iso` raised on it, so every entry_sent row
was skipped and the median was None for ever. `signal_close_ts` was the candle's OPEN, so a parsed
figure was 60 s too long. The median was kept only in state.json, which the next session discards. And
nothing refused a latency above 60 s.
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
from datetime import timedelta             # noqa: E402
from monday.accounts import Account        # noqa: E402
from monday import marketdata              # noqa: E402
from monday.engine import MondayEngine     # noqa: E402


def test_the_stamp_the_records_carry_is_parseable():
    t = marketdata.parse_iso("2026-12-14 09:46:02 ET")
    assert t.strftime("%Y-%m-%d %H:%M:%S") == "2026-12-14 09:46:02"
    assert t.utcoffset() is not None and t.utcoffset().total_seconds() == -5 * 3600


def test_the_median_is_measured_from_the_records_and_outlives_the_state(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    path = os.path.join(eng.log_dir, "decisions.jsonl")
    with open(path, "a") as f:
        for close, sent in (("10:00:00", "10:00:02"), ("10:05:00", "10:05:04")):
            f.write(json.dumps({"kind": "entry_sent", "symbol": "AAA",
                                "signal_close_ts": "2026-12-14 %s ET" % close,
                                "sent_ts": "2026-12-14 %s ET" % sent}) + "\n")
    got = eng._measure_decision_latency(base.at("15:50"))
    assert got and got["median"] == 3.0 and got["n"] == 2, got
    # a fresh engine on the same home, with no state, still has the median
    fresh = MondayEngine(eng.home, cfg=cfg, market=eng.market, clients=eng.clients,
                         clock=lambda: base.at("09:25"))
    median, source = fresh.decision_latency()
    assert median == 3.0, (median, source)
    assert "measured median" in source, source


def test_a_latency_above_sixty_seconds_refuses_the_decision_quote(tmp_path):
    eng, cfg, symbols = base.build(tmp_path)
    with open(os.path.join(eng.home, "decision_latency.json"), "w") as f:
        json.dump({"median": 90.0, "n": 40, "measured_at": "2026-12-14 15:50"}, f)
    out = eng._decision_quote("S001", {"symbol": "S001"}, base.at("10:00"))
    assert out.get("refused") is True and out["reason"] == "latency_above_60s", out


CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 2.0, "take_profit_pct": 4.0, "max_spread_pct": 0.30,
       "max_quote_age_sec": 5, "cooldown_minutes": 30, "time_in_force": "day"}


def test_the_record_enter_writes_carries_the_candles_close_not_its_open(tmp_path):
    """The other tests write the entry_sent row by hand; this one reads the row `enter` produces."""
    rows = []
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a = Account("A", client, dict(CFG), None, lambda n, r: rows.append((n, r)),
                clock=lambda: base.at("10:01"))
    bar_ts = "%sT10:00:00-05:00" % base.DAY
    sig = {"symbol": "AAA", "bar_ts": bar_ts,
           "decision_quote": {"bid": 100.0, "ask": 100.02, "quote_ts": "%sT10:00:58-05:00" % base.DAY,
                              "age_sec": 2.0, "refused": False}}
    assert a.enter("AAA", 100.02, sig, qty=10).get("ok") is not False
    sent = [r for n, r in rows if r.get("kind") == "entry_sent"][0]
    assert sent["bar_open_ts"] == bar_ts, sent["bar_open_ts"]
    delta = marketdata.parse_iso(sent["signal_close_ts"]) - marketdata.parse_iso(bar_ts)
    assert delta == timedelta(seconds=60), sent["signal_close_ts"]
