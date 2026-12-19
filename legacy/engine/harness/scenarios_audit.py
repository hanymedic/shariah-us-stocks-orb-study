#!/usr/bin/env python3
"""Replay scenarios added by the 12 Dec 2026 code audit.

Each one pins a defect found by reading the engine and the Friday log, and fails on the code as it
was delivered (engine.py sha256 053263b74c1fe98c). They run in the same gate as the original seven:
`python3 harness/run_all.py`.

  bars_paginate_in_cycle          the multi-symbol bars request stopped at 1,000 bars in total
  slots_count_a_working_buy       a buy still working did not take a slot, so a third position opened
  daily_stop_cancels_working      the daily stop sold positions without cancelling working orders
  shadow_exit_quote_gate          shadow trades closed on the invalid bids the real book refuses
  cooldown_after_reconciled_exit  an exit recorded on the next cycle never started the 30-minute cooldown
  fills_record_filled_qty         a partial buy was logged as if the whole order had filled
  status_error_keeps_the_order    a failed status poll cancelled a working order
  flat_time_from_config           the 15:50 close ignored the flat_by value in config.json
  exit_records_quote_validity     the exit record did not say whether the quote it used was valid
"""
import json

from scenarios import (_find, _sell_rows, bars_rising, cfg, chain_verifies, flat_state,
                       no_engine_error, snap, vol_base)

QQQ = snap(499.9, 500.1, 500.0, 497.5)


def _ready(sym_px):
    """A 7/7 setup at 10:00:30 for one symbol: rising bars, heavy last candle, tight quote."""
    return snap(sym_px, sym_px + 0.02, sym_px, 100.0, vw=99.5)


# ---------------------------------------------------------------- 1. bars pagination
def _bars_paginate():
    watch = ["AMD", "AVGO", "META", "MSFT", "NFLX", "NVDA"]
    long_bars = {s: bars_rising(n=30) for s in watch}
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(watchlist=[{"symbol": s} for s in watch]),
        "state": flat_state(),
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [],
        "post_script": [{"id": "o-nvda", "status": "filled", "filled_qty": "196", "filled_avg_price": "102.05"}],
        # only NVDA is ready; the others sit under their VWAP
        "snapshots": dict({s: snap(101.0, 101.02, 101.0, 100.0, vw=150.0) for s in watch},
                          NVDA=_ready(102.0), QQQ=QQQ),
        "bars": long_bars,
        "bars_page_limit": 100,          # 6 x 30 = 180 bars: two pages, NVDA sorts last
        "vol_base": vol_base(**{s: {"09:59": 1000.0} for s in watch}),
    }

    def nvda_saw_all_its_bars(art):
        rows = [r for r in art.rejections if r.get("symbol") == "NVDA"]
        return not rows and len(art.posts("NVDA")) == 1, "NVDA rejections %s, orders %d" % (
            json.dumps(rows[:1]), len(art.posts("NVDA")))

    def two_pages_requested(art):
        pages = [c for c in art.calls if c[0] == "GET" and c[1] == "/v2/stocks/bars"]
        return len(pages) >= 2, "%d bars request(s)" % len(pages)

    return scen, [("engine ran without raising", no_engine_error),
                  ("the bars request follows next_page_token", two_pages_requested),
                  ("the symbol that sorts last still trades on a 7/7 signal", nvda_saw_all_its_bars),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 2. a working buy takes a slot
def _slots():
    watch = ["NVDA", "AMD", "MSFT"]
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(watchlist=[{"symbol": s} for s in watch]),
        "state": flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 441.19}}),
        "account": {"equity": 100000.0, "cash": 80000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "45", "avg_entry_price": "441.19", "current_price": "441.5",
                       "market_value": "19867.5", "unrealized_pl": "13.95", "unrealized_plpc": "0.0007"}],
        "orders": [],
        # the first buy comes back partially filled and stays working
        "post_script": [{"id": "o-first", "status": "partially_filled", "filled_qty": "3",
                         "filled_avg_price": "102.03", "poll": ["partially_filled"]},
                        {"id": "o-second", "status": "filled", "filled_qty": "196", "filled_avg_price": "103.05"}],
        "snapshots": {"NVDA": _ready(102.0), "AMD": _ready(103.0),
                      "MSFT": snap(441.4, 441.6, 441.5, 440.0, vw=440.5), "QQQ": QQQ},
        "bars": {"NVDA": bars_rising(), "AMD": bars_rising(start_px=101.0), "MSFT": bars_rising(start_px=440.0)},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}, AMD={"09:59": 1000.0}, MSFT={"09:59": 1000.0}),
    }

    def one_buy_only(art):
        buys = [c for c in art.posts() if c[2].get("side") == "buy"]
        return len(buys) == 1, "%d buy order(s): %s" % (len(buys), [c[2].get("symbol") for c in buys])

    def second_rejected_for_slots(art):
        rows = [r for r in art.rejections if "max_positions" in (r.get("failed") or [])]
        return bool(rows), json.dumps([r.get("symbol") for r in rows])

    return scen, [("engine ran without raising", no_engine_error),
                  ("a working buy takes the last slot: one buy, not two", one_buy_only),
                  ("the second signal is rejected as slots full", second_rejected_for_slots),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 3. the daily stop cancels first
def _daily_stop():
    st = flat_state(entries={"NVDA": {"stop": 90.0, "target": 110.0, "entry": 100.0}},
                    pending=[{"order_id": "o-amd-buy", "symbol": "AMD", "side": "buy", "qty": 100,
                              "sl": 99.35, "tp": 101.3, "client_order_id": "pt-AMD-1"}])
    scen = {
        "at": "2026-12-11T12:00:00",
        "config": cfg(),
        "state": st,
        "account": {"equity": 97900.0, "cash": 78000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "NVDA", "qty": "200", "avg_entry_price": "100.0", "current_price": "95.0",
                       "market_value": "19000", "unrealized_pl": "-1000", "unrealized_plpc": "-0.05"}],
        "orders": [{"id": "o-amd-buy", "symbol": "AMD", "side": "buy", "qty": 100, "status": "accepted",
                    "filled_qty": 0, "cancel_plan": ["unconfirmed", "canceled"]}],
        "post_script": [{"id": "o-nvda-sell", "status": "filled", "filled_qty": "200", "filled_avg_price": "94.9"}],
        "snapshots": {"NVDA": snap(94.9, 95.0, 95.0, 100.0, vw=97.0), "AMD": snap(99.0, 99.02, 99.0, 99.0),
                      "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def working_order_cancelled_before_the_sell(art):
        i_del = max([i for i, c in enumerate(art.calls) if c[0] == "DELETE" and c[1].endswith("o-amd-buy")] or [-1])
        i_post = art.call_index("POST", lambda c: c[2].get("side") == "sell")
        ok = len(art.deletes("o-amd-buy")) == 2 and -1 < i_del < i_post
        return ok, "deletes %d, last delete at call %d, sell at call %d" % (len(art.deletes("o-amd-buy")), i_del, i_post)

    def nothing_left_working(art):
        return not (art.state.get("pending") or []), json.dumps(art.state.get("pending"))

    def halted_and_classified(art):
        rows = _sell_rows(art)
        ok = art.state.get("halted") and rows and rows[0].get("classification") == "daily-stop"
        return bool(ok), json.dumps([{k: r.get(k) for k in ("sym", "code", "classification")} for r in rows])

    return scen, [("engine ran without raising", no_engine_error),
                  ("working orders are cancelled and confirmed before the liquidation", working_order_cancelled_before_the_sell),
                  ("no order is left working after the daily stop", nothing_left_working),
                  ("the day halts and the exit is classified daily-stop", halted_and_classified),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 4. shadow exits use the gate
def _shadow_gate():
    st = flat_state(shadow=[{"symbol": "AVGO", "qty": 57, "entry": 350.62, "stop": 348.72, "target": 355.56,
                             "t_in": "2026-12-11 13:20:00 ET"}])
    scen = {
        "at": "2026-12-11T13:28:12",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [], "post_script": [],
        "snapshots": {"AVGO": snap(342.57, 344.10, 350.70, 340.0, vw=343.0), "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def shadow_still_open(art):
        still = [r for r in (art.state.get("shadow") or []) if r["symbol"] == "AVGO"]
        closed = [r for r in (art.state.get("shadow_closed") or []) if r["symbol"] == "AVGO"]
        return bool(still) and not closed, "open %d, closed %s" % (len(still), json.dumps(closed))

    return scen, [("engine ran without raising", no_engine_error),
                  ("a shadow is not stopped out on a bid the real book would refuse", shadow_still_open),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 5. cooldown after a reconciled exit
def _cooldown_reconciled():
    st = flat_state(entries={"NVDA": {"stop": 99.35, "target": 103.3, "entry": 101.98}},
                    pending=[{"order_id": "o-nvda-sell", "symbol": "NVDA", "side": "sell", "qty": 196,
                              "entry": 101.98, "client_order_id": "pt-NVDA-9", "reason": "take-profit hit"}])
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100400.0, "cash": 100400.0},
        "clock": {"is_open": True},
        "positions": [],
        "orders": [{"id": "o-nvda-sell", "symbol": "NVDA", "side": "sell", "qty": 196, "status": "filled",
                    "filled_qty": 196, "filled_avg_price": "103.40"}],
        "post_script": [{"id": "o-again", "status": "filled", "filled_qty": "196", "filled_avg_price": "102.05"}],
        "snapshots": {"NVDA": _ready(102.0), "QQQ": QQQ},
        "bars": {"NVDA": bars_rising()},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}),
    }

    def no_re_entry(art):
        return not art.posts("NVDA"), "%d order(s) on NVDA" % len(art.posts("NVDA"))

    def cooldown_logged(art):
        rows = [r for r in art.rejections if r.get("symbol") == "NVDA" and "cooldown_30m" in (r.get("failed") or [])]
        return bool(rows), json.dumps(art.rejections[-2:])

    return scen, [("engine ran without raising", no_engine_error),
                  ("an exit recorded on reconciliation starts the cooldown", cooldown_logged),
                  ("no re-entry inside the cooldown", no_re_entry),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 6. a partial fill is logged as partial
def _fills_qty():
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(),
        "state": flat_state(),
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [],
        "post_script": [{"id": "o-part", "status": "partially_filled", "filled_qty": "3",
                         "filled_avg_price": "102.03", "poll": ["partially_filled"]}],
        "snapshots": {"NVDA": _ready(102.0), "QQQ": QQQ},
        "bars": {"NVDA": bars_rising()},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}),
    }

    def qty_is_what_filled(art):
        f = [x for x in art.fills if x.get("symbol") == "NVDA" and x.get("side") == "buy"]
        ok = bool(f) and float(f[0]["qty"]) == 3 and int(f[0].get("planned_qty") or 0) == 196
        return ok, json.dumps(f[:1])

    return scen, [("engine ran without raising", no_engine_error),
                  ("fills.jsonl records the 3 shares that filled, and the 196 planned", qty_is_what_filled),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 7. a failed poll keeps the order
def _status_error():
    st = flat_state(pending=[{"order_id": "o-ghost", "symbol": "AMD", "side": "buy", "qty": 10,
                              "sl": 99.35, "tp": 101.3, "client_order_id": "pt-AMD-2"}])
    scen = {
        "at": "2026-12-11T11:00:00",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [], "post_script": [],
        "get_errors": ["o-ghost"],
        "snapshots": {"AMD": snap(99.0, 99.02, 99.0, 99.0), "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def no_cancel(art):
        return not art.deletes("o-ghost"), "%d cancel(s)" % len(art.deletes("o-ghost"))

    def still_pending(art):
        return any(p["order_id"] == "o-ghost" for p in art.state.get("pending") or []), json.dumps(art.state.get("pending"))

    return scen, [("engine ran without raising", no_engine_error),
                  ("an order whose status could not be read is not cancelled", no_cancel),
                  ("it stays on the pending list for the next cycle", still_pending),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 8. flat time from config
def _flat_cfg():
    scen = {
        "at": "2026-12-11T15:46:00",
        "config": cfg(flat_by="15:45"),
        "state": flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 441.19}}),
        "account": {"equity": 100000.0, "cash": 80000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "45", "avg_entry_price": "441.19", "current_price": "441.5",
                       "market_value": "19867.5", "unrealized_pl": "13.95", "unrealized_plpc": "0.0007"}],
        "orders": [],
        "post_script": [{"id": "o-flat", "status": "filled", "filled_qty": "45", "filled_avg_price": "441.40"}],
        "snapshots": {"MSFT": snap(441.4, 441.6, 441.5, 440.0, vw=440.5), "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def flattened(art):
        rows = _sell_rows(art)
        return bool(rows) and rows[0].get("code") == "time", json.dumps([r.get("code") for r in rows])

    return scen, [("engine ran without raising", no_engine_error),
                  ("flat_by 15:45 in config closes the position at 15:46", flattened),
                  ("the log chain verifies after the cycle", chain_verifies)]


# ---------------------------------------------------------------- 9. exit records the quote's validity
def _exit_validity():
    scen = {
        "at": "2026-12-11T11:00:00",
        "config": cfg(),
        "state": flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 441.19}}),
        "account": {"equity": 100000.0, "cash": 80000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "45", "avg_entry_price": "441.19", "current_price": "438.5",
                       "market_value": "19732.5", "unrealized_pl": "-121", "unrealized_plpc": "-0.006"}],
        "orders": [],
        "post_script": [{"id": "o-stop", "status": "filled", "filled_qty": "45", "filled_avg_price": "438.45"}],
        "snapshots": {"MSFT": snap(438.50, 438.60, 438.55, 441.0, vw=440.0), "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def recorded(art):
        rows = _sell_rows(art)
        dec = _find(art.decisions, kind="exit", symbol="MSFT")
        ok = (rows and rows[0].get("exit_validity") == "valid" and rows[0].get("classification") == "stop"
              and dec and dec[0].get("exit_validity") == "valid" and dec[0].get("spread_pct") is not None)
        return bool(ok), json.dumps({"blotter": [{k: r.get(k) for k in ("code", "exit_validity", "classification")} for r in rows],
                                     "decision": [{k: d.get(k) for k in ("rule", "exit_validity", "spread_pct")} for d in dec]})

    return scen, [("engine ran without raising", no_engine_error),
                  ("the exit decision and the blotter carry the quote's validity and spread", recorded),
                  ("the log chain verifies after the cycle", chain_verifies)]


AUDIT_SCENARIOS = {
    "bars_paginate_in_cycle": _bars_paginate(),
    "slots_count_a_working_buy": _slots(),
    "daily_stop_cancels_working": _daily_stop(),
    "shadow_exit_quote_gate": _shadow_gate(),
    "cooldown_after_reconciled_exit": _cooldown_reconciled(),
    "fills_record_filled_qty": _fills_qty(),
    "status_error_keeps_the_order": _status_error(),
    "flat_time_from_config": _flat_cfg(),
    "exit_records_quote_validity": _exit_validity(),
}


# ---------------------------------------------------------------- second review (Antigravity), 11 Dec 2026
def _accepted_burst():
    """T18: five names ready at once and every buy comes back `accepted`, not yet filled (a busy
    open). The delivered code added a symbol to its open set only on an immediate fill, so it went
    on to buy all five: five x 20% = 100% of the account, past both the 2-slot and the 40% caps."""
    watch = ["AMD", "AVGO", "META", "MSFT", "NVDA"]
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(watchlist=[{"symbol": s} for s in watch]),
        "state": flat_state(),
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [],
        "post_script": [{"id": "o-acc-%d" % i, "status": "accepted", "poll": ["accepted"]} for i in range(5)],
        "snapshots": dict({s: _ready(102.0 + 0.1 * i) for i, s in enumerate(watch)}, QQQ=QQQ),
        "bars": {s: bars_rising() for s in watch},
        "vol_base": vol_base(**{s: {"09:59": 1000.0} for s in watch}),
    }

    def two_buys(art):
        buys = [c for c in art.posts() if c[2].get("side") == "buy"]
        return len(buys) == 2, "%d buy orders: %s" % (len(buys), [c[2].get("symbol") for c in buys])

    def rest_rejected(art):
        rows = [r for r in art.rejections if "max_positions" in (r.get("failed") or [])]
        return len(rows) == 3, "%d rejected for slots" % len(rows)

    return scen, [("engine ran without raising", no_engine_error),
                  ("unfilled buys hold their slots: 2 orders, not 5", two_buys),
                  ("the other three are rejected as slots full (and go to the shadow book)", rest_rejected),
                  ("the log chain verifies after the cycle", chain_verifies)]


def _deployment_cap():
    """T19: the 40% cap was min(..., 40% of equity) per order, which never binds below 20%. With
    one position grown to 30% of equity, the next order may only use the 10% left."""
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(watchlist=[{"symbol": "NVDA"}, {"symbol": "MSFT"}]),
        "state": flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 400.0}}),
        "account": {"equity": 100000.0, "cash": 70000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "68", "avg_entry_price": "400", "current_price": "441.5",
                       "market_value": "30000", "unrealized_pl": "2822", "unrealized_plpc": "0.10"}],
        "orders": [],
        "post_script": [{"id": "o-nvda", "status": "filled", "filled_qty": "98", "filled_avg_price": "102.02"}],
        "snapshots": {"NVDA": _ready(102.0), "MSFT": snap(441.4, 441.6, 441.5, 440.0, vw=440.5), "QQQ": QQQ},
        "bars": {"NVDA": bars_rising(), "MSFT": bars_rising(start_px=440.0)},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}, MSFT={"09:59": 1000.0}),
    }

    def sized_to_the_room(art):
        buys = [c for c in art.posts() if c[2].get("side") == "buy"]
        if len(buys) != 1:
            return False, "%d buys" % len(buys)
        notional = int(buys[0][2]["qty"]) * 102.02
        return notional <= 10000.0 + 1e-6, "notional %.2f (room 10,000)" % notional

    return scen, [("engine ran without raising", no_engine_error),
                  ("a 30% position leaves 10% for the next order", sized_to_the_room),
                  ("the log chain verifies after the cycle", chain_verifies)]


def _halted_quote():
    """T28: a halted name has no bid and no ask. quote_prices filled both with the last trade,
    the spread read 0.000%, c7 passed and a market order went out blind."""
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(),
        "state": flat_state(),
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [], "orders": [], "post_script": [],
        "snapshots": {"NVDA": dict(_ready(102.0), latestQuote={"bp": 0, "ap": 0, "t": "2026-12-11T15:00:20Z"}),
                      "QQQ": QQQ},
        "bars": {"NVDA": bars_rising()},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}),
    }

    def no_order(art):
        return not art.posts(), "%d orders" % len(art.posts())

    def refused_for_quote(art):
        rows = [r for r in art.rejections if r.get("symbol") == "NVDA"]
        return bool(rows) and "no_quote" in rows[0].get("failed", []), json.dumps(rows[:1])

    return scen, [("engine ran without raising", no_engine_error),
                  ("no order on a name with no quote", no_order),
                  ("the rejection says why: no_quote", refused_for_quote),
                  ("the log chain verifies after the cycle", chain_verifies)]


def _stop_ban_after_fill():
    """T25: the no-re-entry ban was written when the stop was decided, before the sell went out.
    It is now written when the stop executes."""
    scen = {
        "at": "2026-12-11T11:00:00",
        "config": cfg(),
        "state": flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 441.19}}),
        "account": {"equity": 100000.0, "cash": 80000.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "45", "avg_entry_price": "441.19", "current_price": "438.5",
                       "market_value": "19732.5", "unrealized_pl": "-121", "unrealized_plpc": "-0.006"}],
        "orders": [],
        "post_script": [{"id": "o-stop", "status": "accepted", "poll": ["accepted"]}],
        "snapshots": {"MSFT": snap(438.50, 438.60, 438.55, 441.0, vw=440.0), "QQQ": QQQ},
        "vol_base": vol_base(),
    }

    def not_banned_yet(art):
        return "MSFT" not in (art.state.get("stopped") or []), json.dumps(art.state.get("stopped"))

    def sell_working(art):
        return any(p["symbol"] == "MSFT" and p["side"] == "sell" and p.get("code") == "stop"
                   for p in art.state.get("pending") or []), json.dumps(art.state.get("pending"))

    return scen, [("engine ran without raising", no_engine_error),
                  ("an unexecuted stop does not ban the name yet", not_banned_yet),
                  ("the working sell carries its rule, so the ban lands when it fills", sell_working),
                  ("the log chain verifies after the cycle", chain_verifies)]


AUDIT_SCENARIOS.update({
    "accepted_buys_hold_slots": _accepted_burst(),
    "deployment_cap_is_total": _deployment_cap(),
    "halted_name_not_bought": _halted_quote(),
    "stop_ban_after_execution": _stop_ban_after_fill(),
})
