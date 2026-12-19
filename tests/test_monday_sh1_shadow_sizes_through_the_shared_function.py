"""SH1: the shadow book sizes its trades through the one shared sizing function.

SPEC v10 §5 (the deployment cap is a headroom: an order that does not fit is taken at the size that
fits, only an order with no headroom is refused) and README ("One sizing function, shared by the live
account and the replay", `monday/sizing.py`). The shadow book computed its own size:
`min(equity x position%, equity x 40%)`, with no deployed amount and no cash guard, so a shadow book
already holding 40% of its equity opened a third 20% position, and one holding 30% opened a full 20%
where the cap leaves 10%. It also read `position_pct` and `max_invested_pct` from the top of the
config it was given, which in the engine is the nested config: the engine's own `rules` were never read.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402

from monday import shadow as shadowbook                            # noqa: E402
from monday import sizing                                          # noqa: E402

EST = fakes.EST
CFG = {"position_pct": 20.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
       "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30,
       "commission_per_share": 0.005, "slippage_pct": 0.02, "start_capital": 100000.0}


def at(hhmm):
    return datetime.fromisoformat("2026-12-14T%s:00" % hhmm).replace(tzinfo=EST)


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def sig(sym, rel=2.0):
    return {"symbol": sym, "ready": True, "cond": {"c%d" % i: True for i in range(1, 8)},
            "orh": 99.0, "bar_t": "10:00", "bar_o": 99.5, "bar_c": 100.0, "bar_v": 3000,
            "vwap": 99.0, "ema9": 99.2, "stock_gain": 2.0, "qqq_gain": 0.2, "spread_pct": 0.02,
            "ask": 100.0, "bid": 99.99, "rel_strength": rel}


def open_trade(sym, qty, entry):
    return {"trade_id": "%s-open" % sym, "symbol": sym, "rank": 130, "qty": qty, "entry": entry,
            "stop": round(entry * 0.9935, 2), "target": round(entry * 1.013, 2),
            "leg_a": {"open": True, "qty": qty, "stop": 1, "target": 10 ** 6, "exits": []},
            "leg_b": {"open": True, "qty_first": qty // 2, "qty_second": qty - qty // 2, "stop": 1,
                      "target": 10 ** 6, "second_stop": 1, "at_target": False, "exits": []}}


def run(cfg, held, equity=100000.0):
    rows = []
    b = shadowbook.ShadowBook({"BBB": 120, "H1": 140, "H2": 150}, cfg, lambda n, r: rows.append(r),
                              lambda s: {"ask": 100.0, "bid": 99.99, "last": 100.0,
                                         "quote_ts": at("10:00").isoformat()}, stamp)
    b.equity = equity
    st = {"shadow_book": list(held), "shadow_book_closed": [], "blocked": {}, "stopped": []}
    b.cycle(at("10:00"), st, {"BBB": sig("BBB")}, {"BBB": {"symbol": "BBB"}},
            real_candidates=[], taken=[], slots_free_before=2, force_flat=False)
    opened = [t for t in st["shadow_book"] if t["symbol"] == "BBB"]
    return (opened[0] if opened else None), rows


def test_a_book_with_thirty_percent_deployed_takes_the_ten_percent_headroom():
    held = [open_trade("H1", 300, 100.0)]                     # 30,000 of 100,000 deployed
    trade, _ = run(CFG, held)
    want = sizing.size(100000.0, 30000.0, 70000.0, 100.0, position_pct=20.0, deployment_pct=40.0,
                       cash_guard_pct=98.0)[0]
    assert want == 100
    assert trade is not None and trade["qty"] == want, (
        "the shadow sized %s shares; the shared function sizes %d (the 40%% cap leaves 10%%)"
        % (trade and trade["qty"], want))


def test_a_book_at_the_cap_opens_nothing_and_says_why():
    held = [open_trade("H1", 200, 100.0), open_trade("H2", 200, 100.0)]   # 40,000: no headroom
    trade, rows = run(CFG, held)
    assert trade is None, "a shadow book at the 40% cap opened another position"
    refused = [r for r in rows if r.get("kind") == "shadow_entry_refused"]
    assert refused and refused[-1]["reason"] == "deployment", refused


@pytest.mark.parametrize("deployed_qty", [0, 100, 250, 399])
def test_the_shadow_size_equals_the_shared_function_for_the_same_inputs(deployed_qty):
    held = [open_trade("H1", deployed_qty, 100.0)] if deployed_qty else []
    trade, _ = run(CFG, held, equity=87000.0)
    deployed = deployed_qty * 100.0
    want = sizing.size(87000.0, deployed, 87000.0 - deployed, 100.0, position_pct=20.0,
                       deployment_pct=40.0, cash_guard_pct=98.0)[0]
    got = trade["qty"] if trade else 0
    assert got == want


def test_the_engines_nested_config_is_read_from_its_rules():
    nested = {"rules": {"position_pct": 10.0, "max_invested_pct": 40.0, "cash_guard_pct": 98.0,
                        "stop_loss_pct": 0.65, "take_profit_pct": 1.30, "max_spread_pct": 0.30},
              "execution": {"commission_per_share": 0.005, "slippage_pct": 0.02},
              "session": {"start_capital": 100000.0}}
    trade, _ = run(nested, [])
    assert trade is not None and trade["qty"] == 100, (
        "the rules say 10%% of 100,000 at 100.00 = 100 shares; the shadow sized %s"
        % (trade and trade["qty"]))
