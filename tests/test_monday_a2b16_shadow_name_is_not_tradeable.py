"""A2B-16: the gate is membership of the locked tradable set, not the rank number.

`universe.lock` ranks every name in the pool, the shadow ones included, and `engine.ranks` therefore
carries a number for names the lock has excluded. On a day that cannot fill 100 qualified names the
shadow names' numbers start right after the qualified ones: with a single measured name the shadow
begins at rank 2. The entry path, the books' candidate list and the shadow book's "real" list all asked
`(ranks.get(sym) or 999) <= 100`, so a name §3 excludes - one without the full history - was a candidate
whenever the day was short of 100 qualified names.

The lock's own `tradeable` list is the record of which names may be traded; the gate now reads it.
"""
import json
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import universe                                      # noqa: E402
from monday.engine import MondayEngine                           # noqa: E402

EST = fakes.EST
DAY = "2026-12-14"


def _pool(n=190):
    return [{"rank": i, "ticker": "S%03d" % i, "company": "c", "adtv_usd_20d": 1.0, "source": "x"}
            for i in range(1, n + 1)]


def test_the_lock_can_put_a_shadow_name_inside_the_top_hundred_by_number():
    """The trap itself: a shadow name whose NUMBER is inside 100, which is why the number was unsafe."""
    class Chain:
        def __init__(self):
            self.rows = []

        def append(self, name, doc):
            self.rows.append((name, doc))

    chain = Chain()
    locked = universe.lock(chain, _pool(), {"S001": 1e6}, at="2026-12-14 09:25:00 ET",
                           cfg={"tradeable_count": 100, "pool_size": 190})
    assert locked["tradeable"] == ["S001"], locked["tradeable"]
    assert "S002" in locked["shadow"]
    assert locked["ranks"]["S002"] == 2, (
        "the fixture is pointless unless a shadow name's number is inside 100: %r"
        % (locked["ranks"]["S002"],))
    assert locked["record"]["qualified_count"] == 1


def _engine(tmp_path, tradeable, ranks):
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    clients = {"A": fakes.FakeAccountClient("A", prices={"S001": (100.30, 100.31),
                                                        "S002": (100.30, 100.31)}),
               "B": fakes.FakeAccountClient("B", prices={"S001": (100.30, 100.31),
                                                        "S002": (100.30, 100.31)})}
    eng = MondayEngine(str(tmp_path), cfg=cfg, clients=clients,
                       clock=lambda: datetime(2026, 12, 14, 10, 5, 1, tzinfo=EST))
    eng.attach_accounts()
    eng.tradeable = list(tradeable)
    eng.ranks = dict(ranks)
    eng.assets = {s: {"symbol": s, "tradable": True, "status": "active"} for s in ranks}
    eng.state["session_date"] = DAY
    with open(os.path.join(str(tmp_path), "paper_check_%s.json" % DAY), "w") as f:
        json.dump({"date": DAY, "pass": True, "account_id": "PA-test"}, f)
    return eng


def _sig(sym, rank):
    return {"symbol": sym, "ready": True, "rank": rank, "orh": 100.25,
            "cond": {k: True for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7")},
            "bar_ts": "2026-12-14T10:03:00-05:00", "ask": 100.31}


DQ = {"ask": 100.31, "bid": 100.30, "quote_ts": "2026-12-14T10:05:00-05:00", "age_sec": 1.0,
      "latency_sec": 0.0, "latency_source": "declared_2s", "refused": False}


def test_a_shadow_name_with_a_number_inside_100_takes_no_entry(tmp_path):
    eng = _engine(tmp_path, tradeable=["S001"], ranks={"S001": 1, "S002": 2})
    eng._decision_quote = lambda sym, s, now: dict(DQ)
    eng._entries(eng.clock(), {"S002": _sig("S002", 2)})
    buys = [o for acc in eng.accounts.values() for o in acc.client.posted
            if o.get("side") == "buy" and o.get("symbol") == "S002"]
    assert not buys, (
        "S002 is in the shadow set - the lock had one qualified name - and its rank number is 2, so the "
        "numeric gate let it through: %r" % ([(o.get("symbol"), o.get("qty")) for o in buys],))


def test_a_tradeable_name_still_takes_its_entry(tmp_path):
    eng = _engine(tmp_path, tradeable=["S001"], ranks={"S001": 1, "S002": 2})
    eng._decision_quote = lambda sym, s, now: dict(DQ)
    eng._entries(eng.clock(), {"S001": _sig("S001", 1)})
    buys = [o for acc in eng.accounts.values() for o in acc.client.posted
            if o.get("side") == "buy" and o.get("symbol") == "S001"]
    assert buys, "a qualifying entry was refused: the new gate is too strict"


def test_the_books_and_the_shadow_book_use_the_same_gate(tmp_path):
    eng = _engine(tmp_path, tradeable=["S001"], ranks={"S001": 1, "S002": 2})
    assert eng._tradeable("S001") is True
    assert eng._tradeable("S002") is False
