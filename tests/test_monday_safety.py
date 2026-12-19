"""Assets, the watchdog, the portal's file-only rule, and the code-freeze fingerprint."""
import json
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata, portal, watchdog                  # noqa: E402
from monday.chain import Chain                                   # noqa: E402


def test_asset_checks_refuse_what_is_not_tradeable():
    assert marketdata.asset_ok({"symbol": "AAA", "tradable": True, "status": "active"}) == (True, "ok")
    assert marketdata.asset_ok({"symbol": "AAA", "tradable": False, "status": "active"}) == (False, "not_tradable")
    assert marketdata.asset_ok({"symbol": "AAA", "tradable": True, "status": "inactive"})[0] is False
    assert marketdata.asset_ok({"symbol": "AAA", "tradable": True, "status": "active", "halted": True}) == (False, "halted")
    assert marketdata.asset_ok({"symbol": "AAA", "tradable": True, "status": "active",
                                "trading_status": "halted"}) == (False, "trading_status_halted")
    assert marketdata.asset_ok(None) == (False, "asset_unknown")


def test_a_halted_name_is_never_entered(tmp_path):
    from test_monday_engine import build, at, feed_minute, DAY
    eng, cfg, symbols = build(tmp_path)
    eng.assets = {"S001": {"symbol": "S001", "tradable": True, "status": "active", "halted": True}}
    eng.assets_at = at("10:00")
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert not [o for o in eng.accounts["A"].client.posted if o["symbol"] == "S001"]
    rej = [json.loads(x) for x in open(os.path.join(eng.log_dir, "rejections.jsonl"))]
    assert any("halted" in r.get("failed", []) for r in rej)


def heartbeat(home, **over):
    hb = {"pid": 999999, "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00"),
          "minute": "10:00", "feed_age_sec": 5, "chain_ok": True}
    hb.update(over)
    json.dump(hb, open(os.path.join(str(home), "heartbeat.json"), "w"))
    return hb


def test_the_watchdog_alerts_on_a_dead_process_and_a_dropped_feed(tmp_path):
    heartbeat(tmp_path, pid=999999, feed_age_sec=200)
    alerts = watchdog.check(str(tmp_path), now=datetime.now(timezone.utc), pid_alive=lambda pid: False)
    kinds = {a["kind"] for a in alerts}
    assert "process_stopped" in kinds and "feed_drop" in kinds


def test_the_watchdog_is_quiet_when_everything_is_alive(tmp_path):
    heartbeat(tmp_path)
    assert watchdog.check(str(tmp_path), now=datetime.now(timezone.utc), pid_alive=lambda pid: True) == []


def test_a_stale_heartbeat_is_an_alert(tmp_path):
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    heartbeat(tmp_path, at_utc=old)
    alerts = watchdog.check(str(tmp_path), now=datetime.now(timezone.utc), pid_alive=lambda pid: True)
    assert any(a["kind"] == "engine_stale" for a in alerts)


def test_a_broken_chain_is_an_alert(tmp_path):
    heartbeat(tmp_path, chain_ok=False, chain_error="edited record")
    alerts = watchdog.check(str(tmp_path), now=datetime.now(timezone.utc), pid_alive=lambda pid: True)
    assert any(a["kind"] == "chain_broken" for a in alerts)


def test_the_alert_address_is_never_in_the_package_and_the_watchdog_says_so(tmp_path):
    """His rule: his name does not appear in the repository. The address lives on the box.

    The package config must carry no address, and a watchdog started with no address must say
    "no alert address configured" and carry on rather than fall back to a literal one.
    """
    pkg_cfg = json.load(open(os.path.join(os.path.dirname(watchdog.__file__), "config.json")))
    assert "alert_email" not in (pkg_cfg.get("watchdog") or {})
    assert watchdog.alert_address(str(tmp_path)) is None
    heartbeat(tmp_path, pid=os.getpid(), feed_age_sec=1)
    doc = watchdog.state(str(tmp_path), now=time.time())
    assert doc["alert_email_configured"] is False
    assert "no alert address configured" in doc["alert_email_note"]
    watchdog.run(str(tmp_path), alerter=None, once=True)
    lines = [json.loads(l) for l in open(os.path.join(str(tmp_path), "watchdog_alerts.jsonl"))]
    assert [l["kind"] for l in lines] == ["no_alert_address"]
    assert lines[0]["alert"] is False and lines[0]["severity"] == "informational"


def test_a_configured_alert_address_is_reported_as_configured(tmp_path):
    json.dump({"watchdog": {"alert_email": "someone@example.com"}},
              open(os.path.join(str(tmp_path), "config.json"), "w"))
    assert watchdog.alert_address(str(tmp_path)) == "someone@example.com"
    heartbeat(tmp_path, pid=os.getpid(), feed_age_sec=1)
    assert watchdog.state(str(tmp_path), now=time.time())["alert_email_configured"] is True


def test_the_portal_builds_from_files_with_every_socket_disabled(tmp_path, monkeypatch):
    from test_monday_engine import build, at
    eng, cfg, symbols = build(tmp_path)
    eng._mark_and_publish(at("10:00"), {}, False)

    def no_network(*a, **k):
        raise AssertionError("the portal opened a connection")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    payload = portal.build_payload(str(tmp_path), files=cfg["log_files"])
    assert payload["system"]["chain"]["ok"] is True
    assert payload["system"]["engine_fingerprint"] == eng.state["fingerprint"]
    assert set(payload["accounts"]) == {"A", "B"}
    assert "books" in payload and "shadow" in payload and "paired" in payload


def test_a_halt_seen_on_the_status_stream_refuses_the_entry(tmp_path):
    from test_monday_engine import build, at, feed_minute, DAY
    eng, cfg, symbols = build(tmp_path)
    eng.market.on_status("S001", "H", "Trading Halt")
    eng.assets = {}
    eng.assets_at = at("10:00")
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00", {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert not [o for o in eng.accounts["A"].client.posted if o["symbol"] == "S001"]
    rej = [json.loads(x) for x in open(os.path.join(eng.log_dir, "rejections.jsonl"))]
    assert any(r.get("failed") == ["halted"] for r in rej)


def test_latency_is_reported_per_minute_with_the_worst_minute_and_a_trust_flag():
    from monday.marketdata import latency_report
    lat = {"09:40": [50, 60, 70, 3000], "09:41": [40, 45, 50], "09:42": [80, 90, 100, 5000]}
    rep = latency_report(lat, warn_ms=2000)
    assert rep["per_minute"]["09:40"]["p95"] == 3000
    assert rep["worst_minute"] == "09:42"
    assert set(rep["minutes_over_warn"]) == {"09:40", "09:42"}
    assert rep["trustworthy"] is False
    clean = latency_report({"09:40": [10, 20, 30]}, warn_ms=2000)
    assert clean["trustworthy"] is True


def test_a_latency_spike_marks_the_window_figures_untrustworthy_in_the_report(tmp_path):
    from test_monday_engine import build, at
    from monday import report
    eng, cfg, symbols = build(tmp_path)
    eng.chain.append("system.jsonl", {"event": "latency", "minute": "10:00", "p50_ms": 900,
                                      "p95_ms": 4000, "max_ms": 9000, "n": 10, "warn_ms": 2000,
                                      "over_warn": ["10:00"]})
    eng.chain.append("decisions.jsonl", {"kind": "entry_window", "order_id": "ord-x", "symbol": "S001",
                                         "minute": "10:00", "limit_price": 100.02, "ask_at_send": 100.0,
                                         "mechanism": {"filled": False, "ask_high": 100.3, "ask_low": 100.0,
                                                       "quote_updates": 4, "returned_to_limit": True,
                                                       "returned_at_seconds": 3.0, "ask_never_approached": False},
                                         "mechanism_classification": "cancel_too_early",
                                         "verdict": "from the missed book"})
    summary = report.write(str(tmp_path))
    row = summary["entry_windows"]["rows"][0]
    assert row["trustworthy"] is False
    assert "not trustworthy" in open(os.path.join(str(tmp_path), "reports", "report.md")).read()


def test_v5_overlap_reports_the_fill_price_difference_and_its_limit():
    from monday.report import v5_overlap
    rows = [{"book": "V0", "kind": "book_entry", "symbol": "AAA", "t": "10:00", "entry": 100.0},
            {"book": "V5", "kind": "book_entry", "symbol": "AAA", "t": "10:00", "entry": 100.05}]
    out = v5_overlap(rows)
    assert out["overlapping_entries"] == 1
    assert out["mean_diff_cents"] == 5.0
    assert "only a real session" in out["honest_limit"]
