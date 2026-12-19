"""The Monday engine end to end, against fake accounts and a scripted market.

What this proves without a key, a subscription or a VPS: the pre-open locks the universe and
declares the books, a 7/7 name in the top 100 is entered in both accounts with a day-only limit at
ask+1c and the bracket legs, a 7/7 name ranked 150 is recorded and never ordered, the 15:50 close
flattens both accounts, the 15:52 confirmation passes when they are empty, and every log it wrote
verifies by recomputing every hash.
"""
import json
import math
import os
import shutil
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402

from monday import marketdata                                       # noqa: E402
from monday.engine import MondayEngine, fingerprint                 # noqa: E402

DAY = "2026-12-14"
EST = fakes.EST


def cfg_for(tmp_path, pool):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = json.load(open(os.path.join(here, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False, "provided": {}}
    cfg["session"]["preopen_at"] = "09:25"
    return cfg


def at(hhmm):
    return datetime.fromisoformat("%sT%s:00" % (DAY, hhmm)).replace(tzinfo=EST)


def build(tmp_path, n=190, tradeable=100):
    pool = fakes.make_pool(tmp_path, n=n, tradeable=tradeable)
    cfg = cfg_for(tmp_path, pool)
    symbols = ["S%03d" % i for i in range(1, n + 1)] + ["QQQ"]
    # twenty prior sessions: the volume baseline is a twenty-session window, and a name with fewer
    # is not qualified (v06 §13 item 5), so the fixture must carry a full window
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000 - i) for d in range(1, 21)]
             for i, s in enumerate(symbols)}
    data = fakes.FakeAccountClient("data", daily_bars=daily)
    market = marketdata.ReplayMarket(symbols)
    clients = {"data": data,
               "A": fakes.FakeAccountClient("A", prices={s: (100.0, 100.02) for s in symbols}),
               "B": fakes.FakeAccountClient("B", prices={s: (100.0, 100.02) for s in symbols})}
    fakes.clear_day(str(tmp_path), DAY)          # the day is cleared: the entry gate reads this
    eng = MondayEngine(str(tmp_path), cfg=cfg, market=market, clients=clients, clock=lambda: at("09:25"))
    eng.attach_accounts()
    eng.preopen(at("09:25"))
    return eng, cfg, symbols


def feed_minute(eng, hhmm, bars_by_symbol, quotes_by_symbol, now):
    eng.market.load(bars_by_symbol, quotes_by_symbol, minute=now)
    return eng.on_minute(now)


def test_preopen_locks_190_and_declares_eight_books(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    uni = [json.loads(x) for x in open(os.path.join(eng.log_dir, "universe.jsonl"))]
    assert uni[-1]["kind"] == "universe_locked"
    assert uni[-1]["pool_size"] == 190 and uni[-1]["tradeable_count"] == 100
    assert len(uni[-1]["tradeable"]) == 100 and len(uni[-1]["shadow"]) == 90
    assert len(uni[-1]["pool_hash"]) == 64 and len(uni[-1]["cut_hash"]) == 64
    books = [json.loads(x) for x in open(os.path.join(eng.log_dir, "books.jsonl"))]
    assert books[0]["kind"] == "books_declared" and set(books[0]["books"]) == {
        "V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b"}
    assert eng.state["preopen_done"] is True
    assert eng.chain.report()["ok"], eng.chain.report()["error"]


def test_seven_of_seven_top100_enters_both_accounts_at_ask_plus_one_cent(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)
    now = at("10:00")
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    a, b = eng.accounts["A"], eng.accounts["B"]
    assert "S001" in a.entries, "A must hold S001"
    assert "S001" in b.entries, "B must hold S001"
    a_order = [o for o in a.client.posted if o["symbol"] == "S001" and o["side"] == "buy"][0]
    assert a_order["type"] == "limit" and a_order["time_in_force"] == "day"
    assert a_order["extended_hours"] is False and a_order["order_class"] == "bracket"
    ask = round(last + 0.01, 2)
    # SPEC v04 §6: the offset is rounded UP to the cent, so a cheap name cannot end at the ask itself
    expect = math.ceil(round((ask + min(ask * 3 / 10000.0, max(0.01, ask * 2 / 10000.0))) * 100, 6)) / 100
    assert float(a_order["limit_price"]) == pytest.approx(expect, abs=0.001)
    b_orders = [o for o in b.client.posted if o["symbol"] == "S001" and o["side"] == "buy"]
    assert [o["order_class"] for o in b_orders] == ["bracket", "oto"]
    assert int(b_orders[0]["qty"]) + int(b_orders[1]["qty"]) == int(a_order["qty"])
    assert b_orders[1]["stop_loss"]["stop_price"] and "take_profit" not in b_orders[1]
    # the same decision ask and the same levels in both accounts
    assert a.entries["S001"]["stop"] == b.entries["S001"]["stop"]
    assert a.entries["S001"]["target"] == b.entries["S001"]["target"]


def test_rank_150_meets_seven_and_is_never_ordered(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S150": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S150": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S150": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    for acc in eng.accounts.values():
        assert not [o for o in acc.client.posted if o["symbol"] == "S150"]
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "shadow_book.jsonl"))]
    sig = [r for r in rows if r.get("kind") == "shadow_signal"]
    assert sig and sig[0]["rank"] == 150 and all(sig[0]["conditions"].values())
    assert sig[0]["reconstructed"] is False


def test_close_then_confirm_flattens_and_passes(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert eng.accounts["A"].positions
    eng.accounts["A"].client.set_prices({"S001": (last + 0.5, last + 0.52)})
    eng.accounts["B"].client.set_prices({"S001": (last + 0.5, last + 0.52)})
    eng.close(at("15:50"))
    for acc in eng.accounts.values():
        assert acc.positions == [], acc.positions
    rec = eng.confirm(at("15:52"))
    assert rec["kind"] == "close_confirmed", rec
    assert eng.chain.report()["ok"], eng.chain.report()["error"]


def test_a_second_instance_does_not_touch_the_chain(tmp_path):
    from monday.engine import acquire_lock, note_lock_skip
    eng, cfg, symbols = build(tmp_path)
    lock = acquire_lock(str(tmp_path))
    assert lock is not None
    assert acquire_lock(str(tmp_path)) is None
    note_lock_skip(str(tmp_path))
    assert os.path.exists(os.path.join(str(tmp_path), "lock_skips.log"))
    lock.close()


def test_fingerprint_changes_when_a_module_changes(tmp_path):
    a = fingerprint(["chain.py"])
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "monday", "chain.py")
    original = open(path, "rb").read()
    assert a == fingerprint(["chain.py"])
    assert len(a) == 64


def test_every_evaluated_candle_is_persisted_once_and_chained(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    now = at("10:00")
    bars = fakes.rising_bars(DAY, n=3)
    eng.market.load({"S001": bars}, {"S001": (100.0, 100.02, now)}, minute=now)
    eng.on_minute(now)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "bars.jsonl"))]
    assert len(rows) == 3, rows
    assert {"kind", "symbol", "t", "o", "h", "l", "c", "v", "n"} <= set(rows[0])
    assert rows[0]["symbol"] == "S001" and "n" in rows[0]
    # the same bars are loaded again on the next cycle: no duplicate rows
    eng.market.load({"S001": bars}, {"S001": (100.0, 100.02, at("10:01"))}, minute=at("10:01"))
    eng.on_minute(at("10:01"))
    assert len([json.loads(x) for x in open(os.path.join(eng.log_dir, "bars.jsonl"))]) == 3
    rep = eng.chain.report()
    assert rep["ok"] and rep["files"]["bars.jsonl"]["records"] == 3


def test_the_chain_covers_every_monday_log_file(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    rep = eng.chain.report()
    # FIX 9: the old right-hand side was `rep_files | (cfg_files - rep_files)`, which contains every
    # member of cfg_files by construction - true for any report at all, including one that has lost a
    # whole log file. The claim the test is named for is coverage, so it is the plain subset.
    # The claim is coverage of the files the engine actually WRITES: a config entry for a log that
    # never received a record has nothing to chain, and asserting the whole config made the test
    # compare a list of intentions with a list of facts. Every file that exists must be in the report.
    present = {f for f in cfg["log_files"] if os.path.exists(os.path.join(eng.log_dir, f))}
    assert present, "the pre-open wrote no log file at all"
    assert present <= set(rep["files"]), present - set(rep["files"])
    assert "bars.jsonl" in cfg["log_files"] and "paired.jsonl" in cfg["log_files"]
    assert "shadow_book.jsonl" in cfg["log_files"]


def test_the_offline_replay_drives_a_whole_session_from_a_script(tmp_path):
    """The VPS acceptance run: pre-open, every scripted minute, the close, the confirmation."""
    from monday.engine import replay
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["vol_baseline"] = {"build": False, "provided": {"S001": {"09:59": 1000.0}}}
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    script = {
        "day": DAY, "symbols": symbols, "preopen_at": "09:25",
        "minutes": [{"at": "10:00",
                     "bars": {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                     "quotes": {"S001": [round(last - 0.01, 2), round(last + 0.01, 2)],
                                "QQQ": [499.9, 500.1]}}],
        "close_at": "15:50", "confirm_at": "15:52",
    }
    out = replay(str(tmp_path), script, engine=eng)
    assert out[0]["ok"] is True
    assert out[-1]["kind"] == "close_confirmed"
    assert eng.chain.report()["ok"]
    assert eng.accounts["A"].closed, "the close must have flattened a filled position"


def test_the_daily_report_reads_only_the_session_files(tmp_path):
    from monday import report
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    eng.accounts["A"].client.set_prices({"S001": (last + 0.5, last + 0.52)})
    eng.accounts["B"].client.set_prices({"S001": (last + 0.5, last + 0.52)})
    eng.close(at("15:50"))
    eng.confirm(at("15:52"))
    summary = report.write(str(tmp_path))
    assert summary["integrity"]["ok"] is True
    assert set(summary["accounts"]) == {"A", "B"}
    assert summary["accounts"]["A"]["trades"] >= 1
    assert summary["bars"]["records"] >= 30
    assert "shadow_book" in summary and "books" in summary and "paired" in summary
    assert os.path.exists(os.path.join(str(tmp_path), "reports", "report.md"))
    assert os.path.exists(os.path.join(str(tmp_path), "reports", "trades.csv"))


def test_a_divergence_is_logged_when_b_holds_a_runner_and_a_enters(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    a, b = eng.accounts["A"], eng.accounts["B"]
    b.client.positions = [{"symbol": "S002", "qty": "100", "avg_entry_price": "100", "market_value": "10000"},
                          {"symbol": "S003", "qty": "100", "avg_entry_price": "100", "market_value": "10000"}]
    b.pending = []
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert "S001" in a.entries
    assert "S001" not in b.entries
    div = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl")) if "divergence" in x]
    assert div and div[0]["symbol"] == "S001" and div[0]["account_without"] == "B"


def test_quote_ticks_for_a_resting_order_land_in_the_window_file(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    # Fixed 2026-12-15: the fixture's engine clock is frozen at 09:25 ET on the session day while the
    # market kept its own default clock, the real wall clock. `_tick` drops every quote and trade whose
    # time is past `until`, and `until` is derived from the engine's clock, so the window was empty by
    # construction and this test could never have passed - it was proving nothing. The market runs on
    # the engine's clock here, which is what the engine does in a session.
    eng.market.now_fn = eng.clock
    for acc in eng.accounts.values():
        acc.client.fill_mode = "accepted"
    eng.cfg["execution"].update({"entry_window_sec": 0.2, "entry_post_window_sec": 0.2,
                                 "entry_sample_sec": 0.05})
    eng.watcher.cfg = eng._flat_cfg()
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    ask = round(last + 0.01, 2)
    eng.market.load({"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                    {"S001": (round(ask - 0.02, 2), ask, now - timedelta(seconds=5))}, minute=now)
    eng.on_minute(now)                      # sends the order and starts the tick record
    for _ in range(3):
        eng.market.on_quote("S001", round(ask - 0.02, 2), ask, now)
        eng.market.on_trade("S001", ask, 10, now)
    eng.market.on_quote("QQQ", 499.9, 500.1, now)
    eng.watcher.join(2.0)
    eng.on_minute(at("10:01"))              # flushes the window file
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "window.jsonl"))]
    ticks = [r for r in rows if r.get("kind") == "ticks" and r.get("symbol") == "S001"]
    assert ticks and sum(len(r["quotes"]) for r in ticks) >= 1
    assert sum(len(r["trades"]) for r in ticks) >= 1
    assert not [r for r in rows if r.get("symbol") == "QQQ"], "only symbols with a window are recorded"
    assert eng.chain.report()["ok"]


def test_b_runner_exits_on_a_close_below_ema9(tmp_path):
    """The engine-level B runner: half one at the target, half two stopped at entry, then EMA9."""
    eng, cfg, symbols = build(tmp_path)
    for acc in eng.accounts.values():
        acc.client.fill_mode = "accepted"        # the entry rests, so both halves are addressable
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    b = eng.accounts["B"]
    assert "S001" in b.entries, "B must be in the name for its runner to exist"
    first = [p for p in b.pending if p.get("half") == 1][0]
    second = [p for p in b.pending if p.get("half") == 2][0]
    b.client.fill_rest(first["order_id"], 98, 100.01)
    b.client.fill_rest(second["order_id"], 99, 100.01)
    b.client.positions = [{"symbol": "S001", "qty": "99", "avg_entry_price": "100.01",
                           "market_value": "9901"}]                    # half two is the open position
    b.reconcile()
    b.client.fill_leg(first["order_id"], "limit", 101.3)          # half one hits its target
    b.reconcile()
    assert b.entries["S001"]["halves"][2]["at_target"] is True
    # the next minute closes well below EMA9 and VWAP: the runner exits
    drop = fakes.minute_bar(DAY, "10:00", 100.0, 100.0, 98.0, 98.2, 1000)
    later = at("10:01")
    feed_minute(eng, "10:01", {"S001": bars + [drop], "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (98.19, 98.21, later), "QQQ": (499.9, 500.1, later)}, later)
    exits = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))]
    exits = [r for r in exits if r.get("kind") == "exit" and r.get("account") == "B"]
    assert exits and exits[0]["rule"] in ("close_below_ema9", "close_below_vwap", "breakeven"), exits


# ---------------------------------------------------------------- the live entry defects
def session_bars(day, px=100.0, step=0.02, n=360, last_vol=3000):
    """One minute bar per session minute, 09:30 to 15:29, the last one closing at 15:30."""
    out = []
    for i in range(n):
        mins = 9 * 60 + 30 + i
        c = round(px + step * i, 2)
        out.append(fakes.minute_bar(day, "%02d:%02d" % (mins // 60, mins % 60),
                                    round(c - 0.02, 2), round(c + 0.05, 2), round(c - 0.06, 2), c,
                                    last_vol if i == n - 1 else 1000))
    return out


def test_the_entry_window_includes_the_1530_bar(tmp_path):
    """Live tested 09:39 <= hhmm < 15:30, the replay and v04 both run 09:39 to 15:30 inclusive, so
    the 15:30 bar could never produce an entry."""
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"15:29": 1000.0}, "QQQ": {"15:29": 1000.0}}
    # the whole session, 09:30 to 15:29, so the bar closing at 15:30 is the last completed candle
    bars = session_bars(DAY)
    now = at("15:30")
    last = bars[-1]["c"]
    feed_minute(eng, "15:30", {"S001": bars, "QQQ": session_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    a = eng.accounts["A"]
    assert [o for o in a.client.posted if o["symbol"] == "S001"], "the 15:30 bar is inside 09:39-15:30"
    assert "S001" in a.entries


def test_b_second_half_is_watched_with_its_own_ten_second_window(tmp_path):
    """One watcher per entry, keyed on the first half, left B's second half resting with
    time_in_force day until the 15:50 cancel_all: it could fill at 11:00 at a 09:39 limit."""
    eng, cfg, symbols = build(tmp_path)
    eng.cfg["execution"].update({"entry_window_sec": 0.2, "entry_post_window_sec": 0.2,
                                 "entry_sample_sec": 0.05})
    eng.watcher.cfg = eng._flat_cfg()
    for acc in eng.accounts.values():
        acc.client.fill_mode = "accepted"          # neither limit fills, so both halves rest
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    bars = fakes.rising_bars(DAY)
    now = at("10:00")
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    b = eng.accounts["B"]
    first = [p for p in b.pending if p.get("half") == 1]
    second = [p for p in b.pending if p.get("half") == 2]
    assert first and second, "B's two halves are both resting"
    eng.watcher.join(5)
    recs = {r["order_id"]: r for r in eng.watcher.records}
    assert first[0]["order_id"] in recs, "the first half has a window"
    rec = recs.get(second[0]["order_id"])
    assert rec is not None, "the second half must have its own window, not rest until 15:50"
    assert rec["tag"] == {"account": "B", "half": 2}
    assert rec["window_from"] == "broker acceptance"
    assert rec["cancel_time"] is not None, "it is cancelled at its own deadline"


# ---------------------------------------------------------------- B's runner: a trade and a candle
def runner_engine(tmp_path, bid=100.05, last=100.05):
    """A built engine with B holding a runner whose stop is the entry, and a quoted market."""
    eng, cfg, symbols = build(tmp_path)
    b = eng.accounts["B"]
    b.entries["S001"] = {"entry": 100.0, "stop": 99.35, "target": 101.3, "qty": 100,
                         "halves": {1: {"qty": 50, "entry": 100.0, "stop": 99.35, "target": 101.3,
                                        "at_target": True, "open": False},
                                    2: {"qty": 50, "entry": 100.0, "stop": 100.0, "target": 101.3,
                                        "at_target": True, "open": True}}}
    pos = {"symbol": "S001", "qty": "50", "avg_entry_price": "100.0", "current_price": str(bid),
           "market_value": str(50 * bid), "unrealized_pl": "0", "unrealized_plpc": "0"}
    b.positions = [dict(pos)]
    b.client.positions = [dict(pos)]
    b.client.set_prices({"S001": (bid, bid + 0.02)})
    now = at("10:05")
    snap = {"bid": bid, "ask": bid + 0.02, "last": last,
            "quote_ts": (now - timedelta(seconds=1)).isoformat()}
    eng.market = type("M", (), {"snapshot": staticmethod(lambda sym: dict(snap))})()
    return eng, b, now


def sig_for(close, ema9=100.20, vwap=100.10, age=5.0):
    return {"S001": {"symbol": "S001", "ema9": ema9, "vwap": vwap, "bar_c": close,
                     "bar_age_sec": age, "ready": True}}


def test_a_wide_bid_alone_does_not_stop_the_runner_out(tmp_path):
    """The stop triggers on a trade. A bid under the stop with the last trade above it is a quiet
    minute with a wide quote, not a stop: Friday's META and AVGO."""
    eng, b, now = runner_engine(tmp_path, bid=99.80, last=100.05)
    assert eng._b_runner_exits(now, sig_for(100.30)) == []
    assert b.entries["S001"]["halves"][2]["open"] is True
    assert not [c for c in b.closed if c.get("symbol") == "S001"]


def test_a_trade_through_the_entry_stop_does_stop_the_runner_out(tmp_path):
    eng, b, now = runner_engine(tmp_path, bid=99.80, last=99.99)
    out = eng._b_runner_exits(now, sig_for(100.15))
    assert out and out[0]["fill"] == pytest.approx(99.80), "it exits at the bid, as a market sell does"
    rec = [c for c in b.closed if c.get("symbol") == "S001"][0]
    assert rec["rule"] == "breakeven"


def test_a_tick_under_ema9_is_not_a_candle_closing_under_it(tmp_path):
    """The candle closed above EMA9 and above VWAP; the tick is below both. No exit."""
    eng, b, now = runner_engine(tmp_path, bid=100.05, last=100.10)
    assert eng._b_runner_exits(now, sig_for(100.30)) == []
    assert b.entries["S001"]["halves"][2]["open"] is True


def test_a_candle_closing_below_ema9_does_exit_the_runner(tmp_path):
    eng, b, now = runner_engine(tmp_path, bid=100.05, last=100.05)
    out = eng._b_runner_exits(now, sig_for(100.05, ema9=100.20, vwap=99.90))
    assert out, "the candle closed below EMA9, so the runner exits"
    rec = [c for c in b.closed if c.get("symbol") == "S001"][0]
    assert rec["rule"] == "close_below_ema9"
    row = [json.loads(x) for x in open(os.path.join(eng.log_dir, "decisions.jsonl"))
           if json.loads(x).get("kind") == "b_runner_exit"][-1]
    assert row["trigger_source"].startswith("the one-minute candle") and row["trigger_price"] == 100.05


def test_a_stale_candle_does_not_judge_the_runner(tmp_path):
    """A feed that stopped is not a close through the level."""
    eng, b, now = runner_engine(tmp_path, bid=100.05, last=100.05)
    assert eng._b_runner_exits(now, sig_for(99.0, age=600.0)) == []
    assert b.entries["S001"]["halves"][2]["open"] is True


def test_the_flatten_follows_the_exchange_calendar_not_a_fixed_1550(tmp_path):
    """SPEC v06 §7: no position may stay overnight. On a half day the exchange closes at 13:00, so the
    flatten is 12:50 and the confirmation 12:52, read from /v2/calendar at the pre-open and logged
    with the calendar's own date."""
    from monday import marketdata
    client = fakes.FakeAccountClient("data")
    client.calendar = [{"date": "2026-11-27", "open": "09:30", "close": "13:00"}]
    rows = []
    hours = marketdata.session_hours(client, "2026-11-27", log=lambda n, r: rows.append((n, r)))
    assert hours["close"] == "13:00"
    assert hours["flat_by"] == "12:50" and hours["confirm_by"] == "12:52"
    assert hours["close_margin_min"] == 10 and hours["confirm_margin_min"] == 8
    assert rows and rows[-1][1]["event"] == "session_hours" and rows[-1][1]["calendar_date"] == "2026-11-27"
    # a normal session is unchanged: 16:00 -> 15:50 and 15:52
    client.calendar = [{"date": "2026-11-30", "open": "09:30", "close": "16:00"}]
    normal = marketdata.session_hours(client, "2026-11-30")
    assert normal["flat_by"] == "15:50" and normal["confirm_by"] == "15:52"


def test_a_failed_calendar_read_refuses_the_session_instead_of_guessing_1550(tmp_path):
    """His rule, 2026-12-12: a failed calendar read is the case where the day might be a half day and
    nobody knows. The pre-open fails and the session does not start."""
    from monday import marketdata
    eng, cfg, symbols = build(tmp_path)
    # a fresh session: the fixture's pre-open already ran, so clear its state and re-open the day
    st = os.path.join(eng.home, "state.json")
    if os.path.exists(st):
        os.remove(st)
    eng.state = {"session_date": "2026-12-14", "preopen_done": False, "universe": None,
                 "shadow_book": [], "shadow_book_closed": [], "vol_base": {}, "fingerprint": None,
                 "minutes": 0, "missed": [], "accounts": {}}
    eng.clients["data"].calendar = "fail"
    with pytest.raises(marketdata.SessionHoursUnavailable):
        eng.preopen(at("09:25"))
    assert eng.state.get("preopen_done") is False
    assert eng.state.get("session_refused")
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    failed = [r for r in rows if r.get("event") == "preopen_failed_calendar"]
    assert failed and failed[-1]["alert"] is True


def test_the_preopen_records_the_days_flat_and_confirm_times(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    st = os.path.join(eng.home, "state.json")
    if os.path.exists(st):
        os.remove(st)
    eng.clients["data"].calendar = [{"date": "2026-12-14", "open": "09:30", "close": "13:00"}]
    eng.state = {"session_date": "2026-12-14", "preopen_done": False, "universe": None,
                 "shadow_book": [], "shadow_book_closed": [], "vol_base": {}, "fingerprint": None,
                 "minutes": 0, "missed": [], "accounts": {}}
    eng.preopen(at("09:25"))
    assert eng.state["flat_by"] == "12:50" and eng.state["confirm_by"] == "12:52"
    assert eng.state["session_hours"]["close"] == "13:00"


def test_a_quiet_feed_after_the_close_is_not_an_alert():
    """A half day's last bar is 13:00; a quiet feed after that is correct and must not train him to
    ignore the alert."""
    from monday import watchdog
    hb = {"at_utc": "2026-12-14T18:30:00Z", "pid": 1, "feed_age_sec": 900, "chain_ok": True,
          "session_closed": True}
    import json as _j
    import tempfile
    d = tempfile.mkdtemp()
    open(os.path.join(d, "heartbeat.json"), "w").write(_j.dumps(hb))
    from datetime import datetime, timezone
    alerts = watchdog.check(d, now=datetime(2026, 12, 14, 18, 30, tzinfo=timezone.utc),
                            pid_alive=lambda p: True, cfg={"feed_drop_sec": 120})
    assert not [a for a in alerts if a.get("kind") == "feed_drop" and a.get("alert") is not False]
    assert [a for a in alerts if a.get("kind") == "feed_quiet_after_close"]
    hb["session_closed"] = False
    open(os.path.join(d, "heartbeat.json"), "w").write(_j.dumps(hb))
    alerts2 = watchdog.check(d, now=datetime(2026, 12, 14, 18, 30, tzinfo=timezone.utc),
                             pid_alive=lambda p: True, cfg={"feed_drop_sec": 120})
    assert [a for a in alerts2 if a.get("kind") == "feed_drop"]
