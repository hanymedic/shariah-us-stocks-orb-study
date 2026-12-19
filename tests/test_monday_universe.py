"""The 190-name pool, the top-100 cut, the hashes, and the bars pagination that feeds the ranking."""
import csv
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import marketdata, universe                          # noqa: E402
from monday.chain import Chain                                   # noqa: E402


def test_rank_cuts_190_into_100_and_90():
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 191)]
    traded = {"T%03d" % i: float(1000 - i) for i in range(1, 191)}
    out = universe.rank_pool(pool, traded, 100, 190)
    assert len(out["tradeable"]) == 100 and len(out["shadow"]) == 90
    assert out["tradeable"][0]["ticker"] == "T001"
    assert out["shadow"][0]["liquidity_rank"] == 101


def test_the_cut_follows_the_measured_value_not_the_file_order():
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 191)]
    traded = {"T%03d" % i: float(i) for i in range(1, 191)}     # reversed: the last row is the biggest
    out = universe.rank_pool(pool, traded, 100, 190)
    assert out["tradeable"][0]["ticker"] == "T190"
    assert out["shadow"][-1]["ticker"] == "T001"


def test_a_partial_pool_refuses_to_lock():
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 100)]
    with pytest.raises(universe.UniverseError):
        universe.rank_pool(pool, {"T001": 1.0}, 100, 190)


def test_names_without_a_measurement_sink_and_are_reported(tmp_path):
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 191)]
    traded = {"T%03d" % i: float(1000 - i) for i in range(1, 186)}
    out = universe.rank_pool(pool, traded, 100, 190)
    assert len(out["missing_measurement"]) == 5
    assert {p["ticker"] for p in out["shadow"][-5:]} == set(out["missing_measurement"])


def test_lock_writes_both_hashes_before_the_open(tmp_path):
    ch = Chain(str(tmp_path), ("universe.jsonl", "system.jsonl"))
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 191)]
    traded = {"T%03d" % i: float(1000 - i) for i in range(1, 191)}
    res = universe.lock(ch, pool, traded, at="2026-12-14 09:20:00 ET",
                        cfg={"tradeable_count": 100, "pool_size": 190})
    row = json.loads(open(os.path.join(str(tmp_path), "universe.jsonl")).readline())
    assert row["kind"] == "universe_locked" and len(row["pool_hash"]) == 64 and len(row["cut_hash"]) == 64
    assert row["pool_hash"] != row["cut_hash"]
    assert len(res["ranks"]) == 190 and len(res["tradeable"]) == 100 and len(res["shadow"]) == 90


class PagingClient:
    def __init__(self, bars_by_symbol, page_limit):
        self.bars = bars_by_symbol
        self.page_limit = page_limit
        self.pages = 0

    def get(self, path, params=None, data=False):
        params = dict(params or {})
        assert path == "/v2/stocks/bars"
        self.pages += 1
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


def test_bars_pagination_at_190_names():
    syms = ["S%03d" % i for i in range(190)]
    bars = {s: [fakes.minute_bar("2026-12-14", "09:30", 1, 1, 1, 1, 1)] * 390 for s in syms}
    client = PagingClient(bars, page_limit=10000)
    got = marketdata.fetch_bars(client, syms, "2026-12-14T09:30:00-05:00")
    assert len(got) == 190 and all(len(got[s]) == 390 for s in syms)
    assert client.pages == 8            # 74,100 bars at 10,000 a page


def test_a_failed_page_is_logged_and_returns_what_was_collected(tmp_path):
    class Broken(PagingClient):
        def get(self, path, params=None, data=False):
            if params.get("page_token"):
                return 500, {"message": "boom"}
            return super().get(path, params, data)
    rows = []
    syms = ["AAA", "BBB"]
    got = marketdata.fetch_bars(Broken({s: [{"t": "x"}] * 600 for s in syms}, 1000), syms,
                                "2026-12-14T09:30:00-05:00", page_limit=1000,
                                log=lambda name, rec: rows.append((name, rec)))
    assert len(got["AAA"]) == 600 and len(got["BBB"]) == 400
    assert rows and rows[0][1]["event"] == "bars_page_failed"


def test_daily_dollar_volume_uses_twenty_sessions():
    client = fakes.FakeAccountClient("data", daily_bars={
        "AAA": [fakes.day_bar("2026-11-%02d" % d, 10.0, 1000) for d in range(1, 26)]})
    out, n = marketdata.daily_dollar_volume(client, ["AAA"], sessions=20)
    assert out["AAA"] == pytest.approx(10.0 * 1000)


def test_a_name_with_nineteen_prior_sessions_does_not_qualify():
    """v06 §13 item 5: the baseline is the 20 prior sessions. Nineteen is not twenty, and a name with
    nineteen is not qualified rather than quietly averaged over what there is."""
    bars19 = [fakes.day_bar("2026-11-%02d" % d, 10.0, 1000) for d in range(1, 20)]
    bars20 = [fakes.day_bar("2026-11-%02d" % d, 10.0, 1000) for d in range(1, 21)]
    client = fakes.FakeAccountClient("data", daily_bars={"AAA": bars19, "BBB": bars20})
    out, n = marketdata.daily_dollar_volume(client, ["AAA", "BBB"], sessions=20)
    assert "AAA" not in out, "nineteen sessions cannot fill a twenty-session window"
    assert out["BBB"] == pytest.approx(10.0 * 1000)


def test_an_unmeasured_name_can_never_be_tradable_even_when_the_cut_is_short():
    """His rule, 2026-12-12: the tradable set is the top 100 OF THE QUALIFIED ONLY. With only 60
    measured names, the cut holds 60 and the 40 unmeasured names rank below all of them, ordered by
    symbol so the order is deterministic rather than incidental."""
    pool = [{"rank": i, "ticker": "T%03d" % i, "company": "c", "adtv_usd_20d": 0.0, "source": "Both"}
            for i in range(1, 191)]
    traded = {"T%03d" % i: float(1000 - i) for i in range(1, 61)}      # 60 measured, the rest not
    out = universe.rank_pool(pool, traded, 100, 190)
    assert out["qualified_count"] == 60
    assert out["short_of_100"] == 40
    assert len(out["tradeable"]) == 60, "60 qualified names, not 100 padded with zeros"
    assert all(t["measured"] for t in out["tradeable"]), "no unmeasured name is ever tradable"
    assert {t["ticker"] for t in out["tradeable"]} == set(traded)
    tail = [q["ticker"] for q in out["ranked"][60:]]
    assert tail == sorted(tail), "the unmeasured tail is ordered by symbol"
    assert out["ranked"][0]["ticker"] == "T001" and out["ranked"][0]["liquidity_rank"] == 1
