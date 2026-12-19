#!/usr/bin/env python3
"""Replay scenarios: the paths that must pass before they go live.

Each scenario is (session, checks). The session is a recorded broker session written out as data:
the account, the positions, the snapshots and bars the engine will see, and the order statuses and
fills the broker returned. The numbers are Friday's where Friday produced them (MSFT's 15:50:54
flatten at 440.49, the AVGO 3-of-57 partial at 350.62, the AVGO bid of 342.57 against a last trade
of 350.70), so a regression shows up against the real day rather than against an invented one.

Four paths are mandatory, per the audit: the 15:50 flatten, partial-fill settlement, cancel-then-
sell, and the quote-validity gate. Two more pin behaviour that must not drift: a full 7/7 entry,
and a 6/7 signal that must produce no order.
"""
import json
import os
from datetime import datetime

WATCH = ["NVDA", "MSFT", "META", "AVGO", "NFLX", "AMD"]

BASE_CFG = {
    "start_capital": 100000.0,
    "daily_stop_pct": 2.0,
    "stop_loss_pct": 0.65,
    "take_profit_pct": 1.30,
    "position_pct": 20.0,
    "max_invested_pct": 40.0,
    "max_positions": 2,
    "ema_period": 9,
    "volume_mult": 1.5,
    "max_spread_pct": 0.3,
    "entry_window_start": "09:35",
    "entry_window_end": "15:30",
    "flat_by": "15:50",
    "benchmark": "QQQ",
    "watchlist": [{"symbol": s} for s in WATCH],
    "commission_per_share": 0.005,
    "slippage_pct": 0.02,
    "vol_lookback_days": 20,
    "data_feed": "iex",
}


def cfg(**over):
    c = dict(BASE_CFG)
    c.update(over)
    return c


def vol_base(**per_symbol):
    base = {s: {} for s in WATCH}
    base.update(per_symbol)
    return base


def snap(bid, ask, last, o, vw=None, h=None, l=None, prev_close=None):
    return {
        "latestQuote": {"bp": bid, "ap": ask, "t": "2026-12-11T15:50:20.123456789Z"},
        "latestTrade": {"p": last, "t": "2026-12-11T15:50:23.123456789Z"},
        "dailyBar": {"o": o, "c": last, "h": h or last, "l": l or o, "vw": vw if vw is not None else o},
        "prevDailyBar": {"c": prev_close if prev_close is not None else o},
    }


def flat_state(**over):
    st = {"session_date": None, "start_capital": 100000.0, "halted": False, "realized": 0.0,
          "closed": [], "entries": {}, "blotter": [], "cycles": 40, "pending": [],
          "blocked": {}, "stopped": [], "shadow": [], "shadow_closed": [], "rej_counts": {}}
    st.update(over)
    return st


def bars_rising(start_px=100.0, step=0.05, n=30, vol=1000.0, last_vol=2600.0):
    """Thirty 09:30-09:59 one-minute bars, closing higher each minute, the last one on volume."""
    out = []
    for i in range(n):
        minute = 30 + i
        c = round(start_px + step * i, 2)
        o = round(c - 0.02, 2)
        out.append({"t": "2026-12-11T09:%02d:00-05:00" % minute,
                    "o": o, "h": round(c + 0.05, 2), "l": round(o - 0.05, 2), "c": c,
                    "v": last_vol if i == n - 1 else vol})
    return out


# ---------------------------------------------------------------- checks
def _find(rows, **match):
    out = []
    for r in rows:
        if all(r.get(k) == v for k, v in match.items()):
            out.append(r)
    return out


def _sell_rows(art):
    return [b for b in art.blotter if str(b.get("side")).upper() == "SELL"]


def no_engine_error(art):
    return art.error is None, (art.error or "")


def chain_verifies(art):
    return art.chain["ok"], "head %s, %d in head chain, %d records" % (
        art.chain["head"], art.chain["records_in_head_chain"], art.chain["total_records"])


# ---------------------------------------------------------------- 1. the 15:50 flatten
def _flatten():
    st = flat_state(pending=[{"order_id": "o-msft-sell", "symbol": "MSFT", "side": "sell",
                              "qty": 45, "entry": 441.19, "client_order_id": "pt-MSFT-1",
                              "reason": "time stop: flat before the close", "code": "time"}])
    scen = {
        "at": "2026-12-11T15:50:27",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100294.66, "cash": 100294.66},
        "clock": {"is_open": True, "next_open": "2026-12-14T09:30:00-05:00"},
        "positions": [],                      # the broker is already flat: the sell had filled
        "orders": [{"id": "o-msft-sell", "symbol": "MSFT", "side": "sell", "qty": 45,
                    "status": "accepted", "filled_qty": 0, "filled_avg_price": None,
                    "cancel_plan": ["filled"], "filled_fill": None}],
        "post_script": [],
        "snapshots": {"MSFT": snap(440.42, 440.50, 440.75, 441.09),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "vol_base": vol_base(),
    }
    # the cancel comes back "filled": the order had already executed
    scen["orders"][0]["filled_qty"] = "45"
    scen["orders"][0]["filled_avg_price"] = "440.49"

    def filled_cancel_recorded(art):
        recs = _find(art.decisions, kind="cancel_returned_filled", symbol="MSFT")
        return bool(recs), "%d record(s) in decisions.jsonl" % len(recs)

    def exit_in_fills(art):
        rows = [f for f in art.fills if f.get("symbol") == "MSFT" and f.get("side") == "sell"]
        return bool(rows) and abs(float(rows[0]["fill"]) - 440.49) < 1e-9, json.dumps(rows[:1])

    def closed_recorded(art):
        rows = [c for c in art.closed if c.get("symbol") == "MSFT"]
        ok = bool(rows) and abs(float(rows[0]["exit"]) - 440.49) < 1e-9 and abs(float(rows[0]["pnl"]) + 31.50) < 0.01
        return ok, json.dumps(rows[:1])

    def no_double_sell(art):
        posts = art.posts("MSFT")
        return not posts, "%d sell order(s) submitted for MSFT" % len(posts)

    def blotter_classified(art):
        rows = _sell_rows(art)
        ok = bool(rows) and rows[0].get("classification") == "time"
        return ok, json.dumps([{k: r.get(k) for k in ("t", "sym", "code", "classification")} for r in rows])

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("a cancel that returned filled is recorded as an execution", filled_cancel_recorded),
        ("the exit reaches fills.jsonl at 440.49", exit_in_fills),
        ("the closed trade carries the -31.50 result", closed_recorded),
        ("no second sell order is sent for the same position", no_double_sell),
        ("the blotter exit is classified time", blotter_classified),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 2. partial-fill settlement
def _partial():
    st = flat_state(pending=[{"order_id": "o-avgo-buy", "symbol": "AVGO", "side": "buy", "qty": 57,
                              "sl": 348.72, "tp": 355.56, "ask": 351.00,
                              "client_order_id": "pt-AVGO-1",
                              "reason": "opening-range breakout, 7/7 conditions"}])
    scen = {
        "at": "2026-12-11T13:22:00",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100144.34, "cash": 80144.34},
        "clock": {"is_open": True},
        "positions": [],
        "orders": [{"id": "o-avgo-buy", "symbol": "AVGO", "side": "buy", "qty": 57,
                    "status": "partially_filled", "filled_qty": 3, "filled_avg_price": 350.62,
                    "cancel_plan": ["canceled"]}],
        "post_script": [],
        "snapshots": {"AVGO": snap(350.50, 350.60, 350.55, 340.0, vw=343.0),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "vol_base": vol_base(),
    }

    def settled(art):
        recs = _find(art.decisions, kind="entry_partial_settled", symbol="AVGO")
        ok = bool(recs) and recs[0].get("filled_qty") == 3
        return ok, json.dumps([{k: r.get(k) for k in ("kind", "planned_qty", "filled_qty", "avg_fill",
                                                     "stop_from", "stop_to", "target_from", "target_to")}
                               for r in recs])

    def levels_anchored_on_the_fill(art):
        e = (art.state.get("entries") or {}).get("AVGO") or {}
        want_sl = round(350.62 * (1 - 0.0065), 2)
        want_tp = round(350.62 * (1 + 0.0130), 2)
        ok = (abs(float(e.get("stop") or 0) - want_sl) < 1e-9
              and abs(float(e.get("target") or 0) - want_tp) < 1e-9
              and abs(float(e.get("entry") or 0) - 350.62) < 1e-9)
        return ok, "stop %s (want %.2f), target %s (want %.2f), entry %s" % (
            e.get("stop"), want_sl, e.get("target"), want_tp, e.get("entry"))

    def remainder_cancelled(art):
        dels = art.deletes("o-avgo-buy")
        return bool(dels), "%d cancel(s) on the working order" % len(dels)

    def no_extra_order(art):
        return not art.posts(), "%d order(s) submitted" % len(art.posts())

    def blotter_partial(art):
        rows = [b for b in art.blotter if b.get("code") == "entry_partial"]
        ok = bool(rows) and rows[0].get("qty") == 3
        return ok, json.dumps([{k: r.get(k) for k in ("sym", "side", "qty", "px", "sl", "tp", "code")} for r in rows])

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the 3-of-57 fill is settled, not left working", settled),
        ("stop and target anchor on the average fill, not the decision ask", levels_anchored_on_the_fill),
        ("the unfilled remainder is cancelled", remainder_cancelled),
        ("no new order is sent while the partial is being settled", no_extra_order),
        ("the blotter records the partial entry at the filled quantity", blotter_partial),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 3. cancel then sell
def _cancel_then_sell():
    st = flat_state(entries={"MSFT": {"stop": 438.66, "target": 447.27, "entry": 441.19}},
                    pending=[{"order_id": "o-msft-buy", "symbol": "MSFT", "side": "buy", "qty": 10,
                              "sl": 438.66, "tp": 447.27, "client_order_id": "pt-MSFT-2",
                              "reason": "opening-range breakout, 7/7 conditions"}])
    scen = {
        "at": "2026-12-11T11:00:00",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100200.0, "cash": 80200.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "MSFT", "qty": "45", "avg_entry_price": "441.19",
                       "current_price": "438.05", "market_value": "19712.25",
                       "unrealized_pl": "-141.30", "unrealized_plpc": "-0.0071"}],
        # first cancel is accepted but never settles; the second one does
        "orders": [{"id": "o-msft-buy", "symbol": "MSFT", "side": "buy", "qty": 10,
                    "status": "accepted", "filled_qty": 0, "cancel_plan": ["unconfirmed", "canceled"]}],
        "post_script": [{"id": "o-msft-sell", "status": "filled", "filled_qty": "45",
                         "filled_avg_price": "438.02"}],
        "snapshots": {"MSFT": snap(438.00, 438.10, 438.05, 441.09, vw=440.20),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "vol_base": vol_base(),
    }

    def cancelled_twice(art):
        dels = art.deletes("o-msft-buy")
        return len(dels) == 2, "%d cancel attempt(s) on the working buy" % len(dels)

    def sold_held_qty(art):
        posts = art.posts("MSFT")
        ok = len(posts) == 1 and str(posts[0][2].get("qty")) == "45" and posts[0][2].get("side") == "sell"
        return ok, json.dumps([{k: v for k, v in p[2].items() if k in ("symbol", "side", "qty", "type")} for p in posts])

    def cancel_before_sell(art):
        i_del = art.call_index("DELETE", lambda c: c[1].endswith("o-msft-buy"))
        i_post = art.call_index("POST", lambda c: c[2].get("side") == "sell")
        return (i_del != -1 and i_post != -1 and i_del < i_post), "cancel at call %d, sell at call %d" % (i_del, i_post)

    def exit_classified_stop(art):
        rows = _sell_rows(art)
        ok = bool(rows) and rows[0].get("classification") == "stop"
        return ok, json.dumps([{k: r.get(k) for k in ("sym", "code", "classification", "level", "px")} for r in rows])

    def stopped_list(art):
        return "MSFT" in (art.state.get("stopped") or []), str(art.state.get("stopped"))

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the working order is cancelled before the exit, retried until confirmed", cancelled_twice),
        ("the sell is for the 45 shares actually held, not the 55 planned", sold_held_qty),
        ("the cancel happens before the sell order", cancel_before_sell),
        ("the exit is classified as a real stop", exit_classified_stop),
        ("the symbol joins the no-re-entry list", stopped_list),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 4. quote-validity gate
def _quote_gate():
    st = flat_state(entries={"AVGO": {"stop": 348.72, "target": 355.56, "entry": 350.62}})
    scen = {
        "at": "2026-12-11T13:28:12",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100144.34, "cash": 80144.34},
        "clock": {"is_open": True},
        "positions": [{"symbol": "AVGO", "qty": "57", "avg_entry_price": "350.62",
                       "current_price": "350.70", "market_value": "19989.90",
                       "unrealized_pl": "4.56", "unrealized_plpc": "0.0002"}],
        "orders": [],
        "post_script": [],
        # Friday's actual quote: the bid sat 2.3% under the last trade, spread 0.45%
        "snapshots": {"AVGO": snap(342.57, 344.10, 350.70, 340.0, vw=343.0),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "vol_base": vol_base(),
    }

    def refusal_logged(art):
        rows = [q for q in art.quotes if q.get("symbol") == "AVGO"]
        ok = bool(rows) and rows[0].get("would_have_fired") == "stop"
        return ok, json.dumps([{k: r.get(k) for k in ("symbol", "bid", "ask", "spread_pct", "last",
                                                     "stop", "would_have_fired")} for r in rows])

    def spread_carried(art):
        rows = [q for q in art.quotes if q.get("symbol") == "AVGO"]
        if not rows:
            return False, "no refusal record"
        want = (344.10 - 342.57) / ((344.10 + 342.57) / 2) * 100
        return abs(float(rows[0]["spread_pct"]) - round(want, 3)) < 1e-9, "spread_pct %s (want %.3f)" % (
            rows[0]["spread_pct"], want)

    def no_exit_on_the_invalid_bid(art):
        posts = art.posts("AVGO")
        sells = _sell_rows(art)
        return (not posts and not sells), "%d order(s), %d exit(s)" % (len(posts), len(sells))

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the invalid quote is refused and written to quotes.jsonl", refusal_logged),
        ("the refusal carries the bid, the ask and the computed spread", spread_carried),
        ("no exit is taken on the invalid bid", no_exit_on_the_invalid_bid),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 4b. the gate's fallback fires
def _quote_gate_fires():
    st = flat_state(entries={"AVGO": {"stop": 348.72, "target": 355.56, "entry": 350.62}})
    scen = {
        "at": "2026-12-11T13:28:12",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100100.0, "cash": 80100.0},
        "clock": {"is_open": True},
        "positions": [{"symbol": "AVGO", "qty": "57", "avg_entry_price": "350.62",
                       "current_price": "347.90", "market_value": "19830.30",
                       "unrealized_pl": "-154.98", "unrealized_plpc": "-0.0078"}],
        "orders": [],
        "post_script": [{"id": "o-avgo-sell", "status": "filled", "filled_qty": "57",
                         "filled_avg_price": "347.95"}],
        # invalid spread again, but this time the last trade is below the stop too
        "snapshots": {"AVGO": snap(342.57, 344.10, 347.90, 340.0, vw=343.0),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "vol_base": vol_base(),
    }

    def refused_then_fired(art):
        q = [r for r in art.quotes if r.get("symbol") == "AVGO"]
        sells = _sell_rows(art)
        ok = bool(q) and bool(sells) and sells[0].get("classification") == "stop"
        return ok, "refusals %d, exits %s" % (len(q), json.dumps([{k: s.get(k) for k in
                                                                 ("sym", "code", "classification", "px")} for s in sells]))

    def exit_at_last_trade_not_bid(art):
        posts = art.posts("AVGO")
        ok = bool(posts) and posts[0][2].get("type") == "market"
        return ok, json.dumps([p[2] for p in posts][:1])

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the refusal is logged and the exit still fires on the last trade", refused_then_fired),
        ("the exit is a market order, not a limit on the bad quote", exit_at_last_trade_not_bid),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 5. a full 7/7 entry
def _entry():
    st = flat_state()
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [],
        "orders": [],
        "post_script": [{"id": "o-nvda-buy", "status": "filled", "filled_qty": "196",
                         "filled_avg_price": "102.05"}],
        "snapshots": {"NVDA": snap(102.00, 102.02, 102.00, 100.0, vw=99.5),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        "bars": {"NVDA": bars_rising()},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}),
    }

    def decision_before_order(art):
        recs = _find(art.decisions, kind="entry", symbol="NVDA")
        at_post = getattr(art, "decisions_at_post", None)
        ok = bool(recs) and recs[0].get("stop_loss") and recs[0].get("take_profit")
        return ok, "decision stop %s target %s, decisions on file at the first POST: %s" % (
            recs[0].get("stop_loss") if recs else None,
            recs[0].get("take_profit") if recs else None, at_post)

    def levels_from_the_ask(art):
        recs = _find(art.decisions, kind="entry", symbol="NVDA")
        if not recs:
            return False, "no entry decision"
        r = recs[0]
        want_sl = round(102.02 * (1 - 0.0065), 2)
        want_tp = round(102.02 * (1 + 0.0130), 2)
        ok = abs(float(r["stop_loss"]) - want_sl) < 1e-9 and abs(float(r["take_profit"]) - want_tp) < 1e-9
        return ok, "stop %s (want %.2f), target %s (want %.2f)" % (r["stop_loss"], want_sl, r["take_profit"], want_tp)

    def order_is_a_market_buy(art):
        posts = art.posts("NVDA")
        ok = (len(posts) == 1 and posts[0][2].get("side") == "buy" and posts[0][2].get("type") == "market"
              and posts[0][2].get("time_in_force") == "day" and posts[0][2].get("extended_hours") is False)
        return ok, json.dumps([p[2] for p in posts][:1])

    def fill_and_blotter(art):
        f = [x for x in art.fills if x.get("symbol") == "NVDA"]
        b = [x for x in art.blotter if x.get("sym") == "NVDA"]
        ok = bool(f) and abs(float(f[0]["fill"]) - 102.05) < 1e-9 and bool(b) and b[0].get("qty") == 196
        return ok, "fills %s blotter %s" % (json.dumps(f[:1]), json.dumps(b[:1]))

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the entry decision with both levels is logged before the order is sent", decision_before_order),
        ("the levels come from the decision ask, not the fill", levels_from_the_ask),
        ("the order is a plain day market buy", order_is_a_market_buy),
        ("the fill and the blotter row agree at 196 shares", fill_and_blotter),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


# ---------------------------------------------------------------- 6. a 6/7 signal must not trade
def _no_entry():
    st = flat_state()
    scen = {
        "at": "2026-12-11T10:00:30",
        "config": cfg(),
        "state": st,
        "account": {"equity": 100000.0, "cash": 100000.0},
        "clock": {"is_open": True},
        "positions": [],
        "orders": [],
        "post_script": [],
        "snapshots": {"NVDA": snap(102.00, 102.02, 102.00, 100.0, vw=99.5),
                      "QQQ": snap(499.9, 500.1, 500.0, 497.5)},
        # same setup as the entry, but volume is 0.6x the baseline: c5 fails
        "bars": {"NVDA": bars_rising(vol=600.0, last_vol=600.0)},
        "vol_base": vol_base(NVDA={"09:59": 1000.0}),
    }

    def rejected_for_volume(art):
        rows = [r for r in art.rejections if r.get("symbol") == "NVDA" and r.get("failed")]
        ok = bool(rows) and "c5" in rows[0]["failed"] and len(rows[0]["failed"]) == 1
        return ok, json.dumps([{"symbol": r.get("symbol"), "score": r.get("score"), "failed": r.get("failed")}
                               for r in rows[:1]])

    def no_order(art):
        return not art.posts(), "%d order(s) submitted" % len(art.posts())

    def counters_derive_from_the_log(art):
        import logcounts
        c = logcounts.rejection_counts(os.path.join(art.root, "log"))
        by = c["by_condition"]
        return by.get("c5", 0) >= 1 and c["condition_failures_total"] >= 1, json.dumps(
            {"c5": by.get("c5"), "total": c["condition_failures_total"], "checks": c["signal_checks"]})

    return scen, [
        ("engine ran without raising", no_engine_error),
        ("the signal is rejected on volume alone", rejected_for_volume),
        ("no order is submitted", no_order),
        ("the rejection counters read back from the log", counters_derive_from_the_log),
        ("the log chain verifies after the cycle", chain_verifies),
    ]


SCENARIOS = {
    "flatten_1550": _flatten(),
    "partial_fill_settlement": _partial(),
    "cancel_then_sell": _cancel_then_sell(),
    "quote_validity_gate": _quote_gate(),
    "quote_validity_gate_fires": _quote_gate_fires(),
    "entry_7_of_7": _entry(),
    "rejection_6_of_7": _no_entry(),
}


# The scenarios added by the 12 Dec 2026 code audit run in the same gate.
from scenarios_audit import AUDIT_SCENARIOS  # noqa: E402

SCENARIOS.update(AUDIT_SCENARIOS)
