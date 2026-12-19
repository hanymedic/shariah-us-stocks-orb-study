"""The measurements the rulings asked for: entry fill behaviour, in-play inputs, ATR calibration."""
import json
import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
from test_monday_engine import build, at, feed_minute, DAY       # noqa: E402

from monday import entrywatch, signals                           # noqa: E402
from monday.accounts import Account                              # noqa: E402

CFG = {"start_capital": 100000.0, "daily_stop_pct": 2.0, "position_pct": 20.0,
       "max_positions": 2, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "entry_limit_floor_cents": 1,
       "entry_limit_offset_bps": 2, "entry_limit_cap_bps": 3,
       "time_in_force": "day"}


class Log:
    def __init__(self):
        self.rows = []

    def __call__(self, name, rec):
        self.rows.append((name, rec))
        return rec


def account(client, name="A"):
    log = Log()
    return Account(name, client, dict(CFG), None, log, clock=lambda: at("10:00")), client, log


def test_a_filled_entry_records_its_delay_and_its_distance_from_the_decision_ask():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)})
    a, ca, log = account(client)
    a.enter("AAA", 100.0, {}, qty=10)
    measure = [r for n, r in log.rows if r.get("kind") == "entry_fill_measure"][0]
    assert measure["filled"] is True and measure["decision_ask"] == 100.0
    assert measure["limit_price"] == 100.02 and measure["fill"] == pytest.approx(100.02)
    assert measure["diff_cents"] == pytest.approx(2.0)


def test_an_unfilled_entry_is_recorded_as_unfilled():
    client = fakes.FakeAccountClient("A", prices={"AAA": (100.0, 100.02)}, fill_mode="accepted")
    a, ca, log = account(client)
    a.enter("AAA", 100.0, {}, qty=10)
    order = a.pending[0]["order_id"]
    ca.orders[order]["status"] = "canceled"
    a.reconcile()
    measure = [r for n, r in log.rows if r.get("kind") == "entry_fill_measure"][0]
    assert measure["filled"] is False and measure["reason"] == "unfilled_canceled"


def test_the_0935_measurement_covers_every_pool_name(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["open5_history"] = {s: {"mean_open5_volume": 1000.0, "sessions": 14} for s in symbols}
    now = at("09:35")
    bars = fakes.rising_bars(DAY, n=5)
    eng.market.load({s: bars for s in symbols},
                    {s: (99.9, 100.0, now) for s in symbols}, minute=now)
    eng.on_minute(now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]
    measured = [r for r in rows if r.get("kind") == "inplay_measure"]
    assert len(measured) == 190
    assert all(r["open5_volume"] > 0 and r["open5_ratio"] is not None for r in measured)
    assert eng.state["inplay_measured"] is True
    # the next minute does not write them again
    eng.market.load({s: bars for s in symbols}, {x: (99.9, 100.0, at("09:36")) for x in symbols}, minute=at("09:36"))
    eng.on_minute(at("09:36"))
    rows2 = [json.loads(x) for x in open(os.path.join(eng.log_dir, "preopen.jsonl"))]
    assert len([r for r in rows2 if r.get("kind") == "inplay_measure"]) == 190


def test_the_atr_multiplier_is_calibrated_from_history_and_applied_to_the_books():
    rows = {}
    for i in range(190):
        sym = "S%03d" % (i + 1)
        bars = []
        for d in range(1, 15):
            day = "2026-11-%02d" % d
            for m in range(30):
                hhmm = "09:%02d" % (30 + m) if m < 30 else "10:%02d" % (m - 30)
                bars.append(fakes.minute_bar(day, hhmm, 100.0, 100.5, 99.5, 100.0, 1000))
        rows[sym] = bars
    cal = signals.calibrate_atr(rows)
    assert cal["k"] and cal["n"] > 0
    assert cal["stop_width_pct"]["median"] == pytest.approx(0.65, abs=0.05)
    assert "calibrated" in cal["source"]


def test_an_unfilled_entry_is_followed_in_the_virtual_book_and_reported(tmp_path):
    """The missed set is not neutral: it is followed to an exit under A's rules and compared with
    what the filled set produced."""
    from monday import report
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["execution"].update({"entry_window_sec": 0.2, "entry_post_window_sec": 0.2,
                                 "entry_sample_sec": 0.05})
    # The window must not read the wall clock: under a loaded box the thread's cancel can land
    # after the next cycle and the report is then built without the missed row. A clock that
    # advances only when the watcher sleeps makes the window deterministic and instant.
    class _Clock:
        def __init__(self):
            self.t = eng.watcher.clock()

        def __call__(self):
            return self.t

        def sleep(self, sec):
            self.t += float(sec)

    clk = _Clock()
    eng.watcher = entrywatch.EntryWatcher(eng._flat_cfg(), eng.chain.append,
                                          sleep=clk.sleep, clock=clk)
    eng.watcher.cfg = eng._flat_cfg()
    for acc in eng.accounts.values():
        acc.client.fill_mode = "accepted"          # the limit never fills
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    ask = round(last + 0.01, 2)
    now = at("10:00")
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(ask - 0.02, 2), ask, now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert eng.accounts["A"].pending, "the entry must be working after its cycle"
    eng.watcher.join(2.0)                       # the ten-second window elapses and cancels it
    # the next cycle reads the cancel and records the miss
    feed_minute(eng, "10:01", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(ask - 0.02, 2), ask, at("10:01"))}, at("10:01"))
    measures = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    assert any(r.get("kind") == "entry_fill_measure" and r.get("filled") is False for r in measures)
    assert "S001" in eng.missed.positions
    # price reaches the target: A and B's first half exit; the runner needs its own exit
    pos = eng.missed.positions["S001"]
    assert pos["group"] in ("returned", "ran", "unclear")
    if pos["group"] == "returned":
        assert pos["entry"] == pytest.approx(float(pos["limit_price"] if "limit_price" in pos else ask), abs=0.05)
    else:
        assert pos["entry"] > 0
    assert pos["candidates"]["3"]["filled"] is True
    target = pos["target"]
    feed_minute(eng, "10:02", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (target + 0.05, target + 0.07, at("10:02"))}, at("10:02"))
    assert eng.missed.positions["S001"]["b"]["second_open"] is True, "the runner holds after the target"
    feed_minute(eng, "10:03", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(ask - 0.20, 2), round(ask - 0.18, 2), at("10:03"))}, at("10:03"))
    assert "S001" not in eng.missed.positions
    summary = report.write(str(tmp_path))
    me = summary["missed_entries"]
    assert me["count"] == 1 and me["missed"]["n"] == 1
    assert me["missed"]["mean"] > 0
    assert me["candidates"]["3"]["would_have_filled"] == 1
    assert "DECLARED BEFORE THE FIRST SESSION" in me["decision_rule"]
    windows = summary["entry_windows"]
    assert windows["orders"] >= 1
    row = [r for r in windows["rows"] if r["order_id"]][0]
    assert row["ask_at_send"] and row["ask_high"] and row["quote_updates"] is not None
    assert row["mechanism_classification"] in ("cancel_too_early", "limit_too_tight", "both", "unclear")
    assert row["missed_result_pct"] is not None, "the mechanism row and the missed result sit together"
    text = open(os.path.join(str(tmp_path), "reports", "report.md")).read()
    assert "Missed entries (counterfactual)" in text
    assert "DECISION RULE, DECLARED BEFORE THE FIRST SESSION" in text
    assert "Entry windows (mechanism)" in text
    assert "it came back" in text
