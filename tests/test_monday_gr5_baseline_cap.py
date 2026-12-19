"""GR-5: the volume baseline is read in full or the session is refused, never half-built.

The baseline asks for one-minute bars for 190 names over 30 calendar days, about 1.5 million bars.
Alpaca applies `limit` across the whole request and sorts by symbol, so one read ended on its page
cap after roughly a third of the pool: every name after the cut had no baseline, condition 5 could
never pass for it, and it never traded; the name at the cut was judged against a partial window. The
ATR calibration `k` and the opening-five history were built from the same truncated rows.

A read that ends on the cap with a token still present is now a failure: no baseline, an alert, and
the session refused.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata                                    # noqa: E402
from monday.engine import MondayEngine                           # noqa: E402


class PagingClient:
    """A data client that always has another page: 51 pages of a read capped at 50."""

    def __init__(self, pages=51):
        self.pages = pages
        self.calls = []

    def get(self, path, params=None, data=False):
        params = params or {}
        self.calls.append(dict(params))
        if len(self.calls) > self.pages:
            return 200, {"bars": {}, "next_page_token": None}
        n = len(self.calls)
        syms = [s for s in str(params.get("symbols", "")).split(",") if s]
        return 200, {"bars": {syms[0] if syms else "AAA": [{"t": "2026-12-01T15:00:00Z", "v": n}]},
                     "next_page_token": "tok-%d" % n}


class BatchClient:
    """Records every bars request, and serves a full window for whatever it is asked for."""

    def __init__(self, days=20, token_forever=False):
        self.days = days
        self.calls = []
        self.token_forever = token_forever

    def get(self, path, params=None, data=False):
        params = params or {}
        if path == "/v2/calendar":
            return 200, [{"date": params.get("start"), "open": "09:30", "close": "16:00"}]
        if path == "/v2/assets":
            syms = [s for s in str(params.get("symbols", "")).split(",") if s]
            return 200, [{"symbol": s, "tradable": True, "status": "active"} for s in syms]
        self.calls.append(dict(params))
        syms = [s for s in str(params.get("symbols", "")).split(",") if s]
        bars = {s: [{"t": "2026-11-%02dT15:00:00Z" % d, "o": 100.0, "h": 100.0, "l": 100.0,
                     "c": 100.0, "v": 1000.0} for d in range(1, self.days + 1)] for s in syms}
        return 200, {"bars": bars, "next_page_token": ("tok" if self.token_forever else None)}


def bars_requests(client):
    """The baseline's own reads: one-minute bars. The liquidity ranking reads daily bars."""
    return [c for c in client.calls if "symbols" in c and str(c.get("timeframe")) == "1Min"]


def test_a_bars_read_that_hits_the_page_cap_is_refused_not_truncated():
    client = PagingClient()
    with pytest.raises(marketdata.BarsTruncated):
        marketdata.fetch_bars(client, ["AAA"], "2026-11-01T00:00:00Z", strict=True, max_pages=50)
    assert len(client.calls) == 50


def test_a_bars_read_that_finishes_is_returned_even_in_strict_mode():
    client = BatchClient()
    out = marketdata.fetch_bars(client, ["AAA", "BBB"], "2026-11-01T00:00:00Z", strict=True)
    assert set(out) == {"AAA", "BBB"} and len(out["AAA"]) == 20


def _engine(tmp_path, n=190):
    pool = fakes.make_pool(tmp_path, n=n, tradeable=100)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = json.load(open(os.path.join(here, "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["session"]["preopen_at"] = "09:25"
    cfg["vol_baseline"] = {"build": True, "days": 30, "symbol_batch": 25}
    symbols = ["S%03d" % i for i in range(1, n + 1)] + ["QQQ"]
    daily = {s: [fakes.day_bar("2026-11-%02d" % d, 100.0, 100000) for d in range(1, 21)]
             for s in symbols}
    data = BatchClient()
    data.daily_bars = daily
    market = marketdata.ReplayMarket(symbols)
    clients = {"data": data}
    from datetime import datetime
    eng = MondayEngine(str(tmp_path), cfg=cfg, market=market, clients=clients,
                       clock=lambda: datetime(2026, 12, 14, 9, 25, tzinfo=fakes.EST))
    return eng, cfg, symbols, data


def test_the_baseline_is_read_in_batches_small_enough_to_finish(tmp_path):
    eng, cfg, symbols, data = _engine(tmp_path)
    eng.preopen()
    requests = bars_requests(data)
    assert requests, "the baseline never read anything"
    sizes = [len(str(r["symbols"]).split(",")) for r in requests]
    assert max(sizes) <= 25, "a request carried more names than the batch allows: %s" % sizes
    assert len(requests) == 8, "190 names at 25 a request is 8 requests, not %d" % len(requests)
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    built = [r for r in rows if r.get("event") == "vol_baseline_built"][-1]
    assert built["names_in_pool"] == 190, built
    assert built["names_with_full_baseline"] == 190, built
    assert built["lookback_sessions"] == 20


def test_a_baseline_read_that_cannot_finish_refuses_the_session(tmp_path):
    eng, cfg, symbols, data = _engine(tmp_path)
    data.token_forever = True
    with pytest.raises(marketdata.BaselineUnavailable):
        eng.preopen()
    assert eng.state.get("vol_baseline_refused")
    assert str(eng.state.get("session_refused", "")).startswith("vol_baseline_incomplete")
    assert not eng.state.get("vol_base"), "a partial baseline was kept"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    failed = [r for r in rows if r.get("event") == "vol_baseline_failed"]
    assert failed and failed[-1].get("alert") is True and failed[-1].get("code") == "incomplete_read"
    assert eng.state.get("preopen_done") is not True


def test_no_data_client_refuses_the_session_instead_of_leaving_an_empty_baseline(tmp_path,
                                                                                monkeypatch):
    """The same defect through another door: no client is not a quiet empty baseline."""
    from monday import engine as engine_mod

    eng, cfg, symbols, data = _engine(tmp_path)
    eng.clients = {}
    # the liquidity ranking is not the subject: give it a value so the run reaches the baseline
    monkeypatch.setattr(engine_mod.marketdata, "daily_dollar_volume",
                        lambda *a, **k: ({s: 1e9 for s in symbols}, len(symbols)))
    hours = {"open": "09:30", "close": "16:00", "flat_by": "15:50", "confirm_by": "15:52",
             "source": "provided"}
    with pytest.raises(marketdata.BaselineUnavailable):
        eng.preopen(provided={"session_hours": hours})
    assert not eng.state.get("vol_base")
    assert eng.state.get("vol_baseline_refused") == "no_data_client"
    rows = [json.loads(x) for x in open(os.path.join(eng.log_dir, "system.jsonl"))]
    failed = [r for r in rows if r.get("event") == "vol_baseline_failed"]
    assert failed and failed[-1].get("code") == "no_data_client" and failed[-1].get("alert") is True
