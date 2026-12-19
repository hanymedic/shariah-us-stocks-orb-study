"""GR-22: the live page shows the accounts it is running.

`MondayEngine.save_state` wrote `entries`, `pending`, `blocked`, `stopped`, `halted`, `realized`,
`closed` and the legs - and no `equity`, `cash` or `positions`. `portal.build_payload` reads exactly
that dict for the accounts block, so `portal_live.json` carried `equity: null`, `positions: []` and
no costs for the whole session, and the page showed equity and net as missing and zero open
positions all day while the engine held both accounts and `heartbeat.json` carried the equity.

The equity and cash are the broker's own figures (`Account.refresh`), the positions are the
broker's, and the costs are the modelled cost of the account's closed trades - the same two lines
the books charge, through the same function, so the page's net is comparable with a book's net.
"""
import json
import os
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                        # noqa: E402
from test_monday_engine import DAY, at, build, feed_minute          # noqa: E402

from monday import portal                                           # noqa: E402


def payload_after_a_fill(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    eng.state["vol_base"] = {"S001": {"09:59": 1000.0}, "QQQ": {"09:59": 1000.0}}
    now = at("10:00")
    bars = fakes.rising_bars(DAY)
    last = bars[-1]["c"]
    feed_minute(eng, "10:00",
                {"S001": bars, "QQQ": fakes.rising_bars(DAY, px=500.0, step=0.0, last_vol=1000)},
                {"S001": (round(last - 0.01, 2), round(last + 0.01, 2), now - timedelta(seconds=5)),
                 "QQQ": (499.9, 500.1, now - timedelta(seconds=5))}, now)
    assert eng.accounts["A"].positions, "the fixture did not fill the position this test is about"
    payload = portal.build_payload(str(tmp_path), files=cfg["log_files"])
    return eng, cfg, payload


def test_after_one_fill_the_page_shows_that_accounts_equity_and_one_position(tmp_path):
    eng, cfg, payload = payload_after_a_fill(tmp_path)
    acc = payload["accounts"]["A"]
    assert acc["equity"] is not None, "the page still shows the account's equity as missing"
    assert acc["equity"] == pytest.approx(round(float(eng.accounts["A"].equity), 2), abs=0.01)
    assert acc["cash"] is not None
    assert acc["cash"] == pytest.approx(round(float(eng.accounts["A"].cash), 2), abs=0.01)
    held = [p["symbol"] for p in acc["positions"]]
    assert held == ["S001"], "the page shows %r where the account holds one position" % (held,)


def test_the_page_carries_the_costs_and_the_net_they_leave(tmp_path):
    eng, cfg, symbols = build(tmp_path)
    acc = eng.accounts["A"]
    # one closed trade, exactly as Account records it: gross pnl, no cost line of its own
    acc.closed = [{"symbol": "S001", "qty": 100, "entry": 100.0, "exit": 101.0, "pnl": 100.0,
                   "rule": "target"}]
    acc.realized = 100.0
    eng.save_state(at("11:00"))
    payload = portal.build_payload(str(tmp_path), files=cfg["log_files"])
    got = payload["accounts"]["A"]
    commission = 2.0 * 100 * 0.005
    slippage = 0.0002 * (100.0 + 101.0) * 100
    assert got["costs"] == pytest.approx(round(commission + slippage, 2), abs=0.01), (
        "the page's costs are %r where the books charge %.2f" % (got["costs"], commission + slippage))
    assert got["net_realized"] == pytest.approx(round(100.0 - commission - slippage, 2), abs=0.01)
    assert got["realized"] == pytest.approx(100.0, abs=0.01)


def test_the_accounts_block_is_written_into_the_state_file_the_page_reads(tmp_path):
    """The page reads state.json and nothing else for the accounts; this is that contract."""
    eng, cfg, symbols = build(tmp_path)
    eng.save_state(at("11:00"))
    st = json.load(open(os.path.join(str(tmp_path), "state.json")))
    a = st["accounts"]["A"]
    for key in ("equity", "cash", "positions", "costs"):
        assert key in a, "state.json's account record has no %r for the page to read" % key
    assert a["equity"] == pytest.approx(round(float(eng.accounts["A"].equity), 2), abs=0.01)
