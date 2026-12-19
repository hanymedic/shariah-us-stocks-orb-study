"""The multi-symbol bars request must page through Alpaca's results.

Found in the Friday 11 Dec 2026 log: /v2/stocks/bars returns at most `limit` bars in total across
all requested symbols, sorted by symbol, and hands back a next_page_token for the rest. The engine
asked for limit=1000 and never followed the token. As the session aged, the symbols late in the
alphabet got no bars at all: TSLA from 11:22 ET, NVDA from 11:36, NFLX from 11:57, GOOGL from
13:43, AVGO from 15:08. Their signals read "no completed bars yet" for the rest of the day.
"""
import json
import os
from collections import Counter

from conftest import SESSION_FRI, at, bar
from conftest import needs_friday


class PagingApi:
    """Behaves like Alpaca's multi-symbol bars endpoint: a global limit and a page token."""

    def __init__(self, bars_by_symbol, page_limit=1000):
        self.bars = bars_by_symbol
        self.page_limit = page_limit
        self.calls = []

    def get(self, path, params=None, data=False):
        params = dict(params or {})
        self.calls.append((path, params))
        assert path == "/v2/stocks/bars"
        syms = params["symbols"].split(",")
        flat = [(s, b) for s in sorted(syms) for b in self.bars.get(s, [])]
        start = int(params.get("page_token") or 0)
        limit = min(int(params.get("limit") or 1000), self.page_limit)
        page = flat[start:start + limit]
        out = {}
        for s, b in page:
            out.setdefault(s, []).append(b)
        nxt = start + limit if start + limit < len(flat) else None
        return 200, {"bars": out, "next_page_token": str(nxt) if nxt is not None else None}


def minute_bars(n):
    out = []
    for i in range(n):
        h, m = divmod(9 * 60 + 30 + i, 60)
        out.append(bar(f"{h:02d}:{m:02d}", 100, 101, 99, 100.5, 1000))
    return out


def test_every_symbol_gets_every_bar_past_the_page_limit(eng):
    syms = ["AAPL", "AMD", "AMZN", "AVGO", "GOOGL", "META", "MSFT", "NFLX", "NVDA", "TSLA"]
    data = {s: minute_bars(200) for s in syms}                 # 11:50 ET: 2000 bars in total
    api = PagingApi(data)
    got = eng.get_bars(api, syms, "2026-12-11T09:30:00-05:00")
    assert {s: len(got.get(s, [])) for s in syms} == {s: 200 for s in syms}
    assert len(api.calls) >= 2, "the second page must be requested"


def test_hundred_symbols_full_day(eng):
    syms = [f"S{i:03d}" for i in range(100)]
    data = {s: minute_bars(390) for s in syms}                 # 39,000 bars: Monday's scale
    got = eng.get_bars(PagingApi(data), syms, "2026-12-11T09:30:00-05:00")
    assert all(len(got[s]) == 390 for s in syms)


def test_a_page_error_returns_what_was_collected_and_is_logged(eng):
    class Broken(PagingApi):
        def get(self, path, params=None, data=False):
            if params.get("page_token"):
                return 500, {"message": "boom"}
            return super().get(path, params, data)
    syms = ["AAA", "BBB"]
    got = eng.get_bars(Broken({s: minute_bars(600) for s in syms}), syms, "2026-12-11T09:30:00-05:00")
    assert len(got.get("AAA", [])) == 600 and len(got.get("BBB", [])) == 400
    sysrows = [json.loads(x) for x in open(os.path.join(eng.LOG, "system.jsonl"))]
    assert any(r.get("event") == "bars_page_failed" for r in sysrows)


@needs_friday
def test_friday_log_shows_the_truncation():
    """Evidence, not a code test: the recorded rejections prove which symbols went blind and when."""
    rows = [json.loads(x) for x in open(os.path.join(SESSION_FRI, "log", "rejections.jsonl")) if x.strip()]
    blind = Counter(r["symbol"] for r in rows if not r.get("failed"))
    first = {}
    for r in rows:
        if not r.get("failed"):
            first.setdefault(r["symbol"], r["ts_et"][11:16])
    assert blind["TSLA"] == 68 and first["TSLA"] == "11:22"
    assert blind["NVDA"] == 63 and first["NVDA"] == "11:36"
    assert blind["NFLX"] == 54 and first["NFLX"] == "11:57"
    assert first["GOOGL"] == "13:43" and first["AVGO"] == "15:08"
