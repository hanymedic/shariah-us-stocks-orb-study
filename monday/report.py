"""The daily report, generated from the session's files: both accounts side by side, the books,
the shadow book, the paired ledger, and the integrity result.

Every number here comes from a log record or from state.json; nothing is typed in by hand and
nothing is fetched. That is the rule the report is judged on: no assumed number appears unlabelled.
"""
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# No sys.path insert: the imports below are relative, and a permanent `monday/` entry on the import
# path shadows the legacy harness's modules for the rest of the process.

from . import chain as chainmod                                  # noqa: E402
from . import shadow as shadowmod                                # noqa: E402


def rows(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for line in f:
            if line.strip():
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    return out


def max_drawdown(values):
    peak, dd = None, 0.0
    for v in values:
        peak = v if peak is None else max(peak, v)
        if peak:
            dd = min(dd, v / peak - 1)
    return round(dd * 100, 3)


def classify_exit(rule):
    return {"target": "real target", "stop": "real stop", "time": "15:50 time exit",
            "daily_stop": "daily stop", "breakeven": "B runner: breakeven at the entry stop",
            "close_below_ema9": "B runner: close below EMA9",
            "close_below_vwap": "B runner: close below VWAP",
            # SPEC v06 §7 lists "quote defect" as an exit class. v06 names the class and defines no
            # trigger for it; see docs/MONDAY-ENGINE.md for the definition this engine applies.
            "quote_defect": "quote defect"}.get(rule, rule or "unclassified")


def _entry_key(r):
    """The send an entry row belongs to: (symbol, arrival). Rows written before the arrival was
    logged fall back to their minute, which is the most an older log can say."""
    arrival = (r.get("window") or {}).get("arrival") or r.get("arrival")
    return (r.get("symbol"), arrival) if arrival else (r.get("symbol"), "t:%s" % r.get("t"))


def _secs(a, b):
    from datetime import datetime
    try:
        return round((datetime.fromisoformat(str(a)) - datetime.fromisoformat(str(b))).total_seconds(), 3)
    except Exception:                       # noqa: BLE001 - an unreadable time is not a difference
        return None


def v5_overlap(book_rows):
    """V0 and V5 on the same sends: what each filled, at what price and at which second.

    V5O (§8.1, §8.2): from v10 V5 is not V0 at a different price. It rests its own limit (5 bps, cap
    6 bps) against the same recorded ask path as V0 (the §6 offset), so of one send either book can
    fill, on arrival or later in the window, or not at all. The pairs are the sends both books made
    (the same name, the same arrival), and each is counted under what happened to it.
    """
    out = {"V0": {}, "V5": {}}
    sent = {"V0": set(), "V5": set()}
    for r in book_rows:
        book = r.get("book")
        if book not in out:
            continue
        k, kind = _entry_key(r), r.get("kind")
        if kind == "book_entry_sent":
            sent[book].add(k)
        elif kind == "book_entry":
            out[book][k] = r
            sent[book].add(k)
        elif kind == "book_entry_unfilled":
            out[book].setdefault(k, None)
            sent[book].add(k)
    together = sorted(sent["V0"] & sent["V5"], key=lambda k: (str(k[1]), str(k[0])))
    pairs, v5_only, v0_only, neither, unsettled = [], 0, 0, 0, 0
    for k in together:
        o, f = out["V0"].get(k), out["V5"].get(k)
        if k not in out["V0"] or k not in out["V5"]:
            unsettled += 1
            continue
        if o and f:
            ow, fw = o.get("window") or {}, f.get("window") or {}
            pairs.append({"symbol": f["symbol"], "t": f.get("t"), "arrival": fw.get("arrival"),
                          "v0_entry": o.get("entry"), "v5_entry": f.get("entry"),
                          "v0_fill_how": ow.get("fill_how"), "v5_fill_how": fw.get("fill_how"),
                          "diff_cents": round((float(f["entry"]) - float(o["entry"])) * 100, 3),
                          "diff_bps": round((float(f["entry"]) / float(o["entry"]) - 1) * 10000, 3)
                          if o.get("entry") else None,
                          # V5's fill second minus V0's: negative when the wider limit filled sooner
                          "fill_seconds_diff": (_secs(fw.get("fill_t"), ow.get("fill_t"))
                                                if fw.get("fill_t") and ow.get("fill_t") else None)})
        elif f:
            v5_only += 1
        elif o:
            v0_only += 1
        else:
            neither += 1
    n = len(pairs)
    bps = [p["diff_bps"] for p in pairs if p["diff_bps"] is not None]
    secs = [p["fill_seconds_diff"] for p in pairs if p["fill_seconds_diff"] is not None]
    return {"sent_together": len(together), "overlapping_entries": n,
            "v5_only": v5_only, "v0_only": v0_only, "neither": neither, "unsettled": unsettled,
            "mean_diff_cents": round(sum(p["diff_cents"] for p in pairs) / n, 3) if n else None,
            "mean_diff_bps": round(sum(bps) / len(bps), 3) if bps else None,
            "mean_fill_seconds_diff": round(sum(secs) / len(secs), 3) if secs else None,
            "fill_time_difference": "measured on the recorded ask path: each book's limit rests from "
                                    "its arrival for the entry window and fills at the first ask at "
                                    "or under it, so the wider limit can fill sooner or alone; the "
                                    "difference is V5's fill second minus V0's",
            "pairs": pairs[:50],
            "honest_limit": "V5 is virtual: it rests its own limit (5 bps, cap 6 bps) against the same "
                            "recorded asks as V0, with no queue position and no market impact, so it "
                            "measures what the wider limit would have met on the path, not how a real "
                            "order is filled; only a real session with the wider offset in the real "
                            "account measures that."}


def v5_overlap_lines(v5):
    """The report's lines for the V5 overlap."""
    return ["- sends made by both V0 and V5 %s: both filled %s, V5 only %s, V0 only %s, neither %s, "
            "not yet settled %s" % (v5.get("sent_together"), v5["overlapping_entries"],
                                    v5.get("v5_only"), v5.get("v0_only"), v5.get("neither"),
                                    v5.get("unsettled")),
            "- where both filled: mean fill difference %s cents (%s bps); mean fill second difference "
            "%s s (V5 minus V0)" % (v5["mean_diff_cents"], v5["mean_diff_bps"],
                                     v5.get("mean_fill_seconds_diff")),
            "- fill time: " + v5["fill_time_difference"],
            "- " + v5["honest_limit"]]


def entry_windows(windows, missed_rows, latency=None):
    """Mechanism readings from the ten-second window, kept apart from the missed book's verdict."""
    by_id = {r.get("order_id"): r for r in missed_rows if r.get("order_id")}
    def counts(key):
        out = {}
        for w in windows:
            k = (w.get("mechanism") or {}).get(key)
            out[str(k)] = out.get(str(k), 0) + 1
        return out
    over = set((latency or {}).get("minutes_over_warn") or [])
    rows = []
    for w in windows:
        m = w.get("mechanism") or {}
        miss = by_id.get(w.get("order_id"))
        rows.append({"order_id": w.get("order_id"), "symbol": w.get("symbol"),
                     "limit_price": w.get("limit_price"), "ask_at_send": w.get("ask_at_send"),
                     "filled": m.get("filled"), "fill_seconds": m.get("fill_seconds"),
                     "ask_high": m.get("ask_high"), "ask_low": m.get("ask_low"),
                     "last_high": m.get("last_high"), "last_low": m.get("last_low"),
                     "quote_updates": m.get("quote_updates"),
                     "returned_to_limit": m.get("returned_to_limit"),
                     "returned_at_seconds": m.get("returned_at_seconds"),
                     "ask_never_approached": m.get("ask_never_approached"),
                     "spread_widening_suspected": m.get("spread_widening_suspected"),
                     "minute": w.get("minute"),
                     "trustworthy": (w.get("minute") not in over) if w.get("minute") else None,
                     "mechanism_classification": w.get("mechanism_classification"),
                     "missed_result_pct": (miss or {}).get("pct"),
                     # a null here is named, never silent: either the missed book has no row for
                     # this order id, or it has one that has not produced a result yet
                     "missed_result_source": ("missed book" if miss and miss.get("pct") is not None else
                                              ("missed row without a result yet" if miss else
                                               "no missed row for this order id")),
                     "verdict": "from the missed book's result, not from the mechanism readings"})
    return {"orders": len(windows), "classifications": counts("mechanism_classification") if False else
            {k: len([w for w in windows if w.get("mechanism_classification") == k])
             for k in sorted({w.get("mechanism_classification") for w in windows})},
            "returned_to_limit": len([w for w in windows if (w.get("mechanism") or {}).get("returned_to_limit")]),
            "ask_never_approached": len([w for w in windows if (w.get("mechanism") or {}).get("ask_never_approached")]),
            "rows": rows,
            "reading": "mechanism readings and the missed book's result are reported side by side; "
                       "'it came back' is not 'we should have waited'"}


def cfg_window(lat):
    return lat.get("entry_window") or "09:39-15:30"


def stage_times(entries, measures, filled):
    """The six stage times of SPEC v06 §6, as medians in seconds across the session.

    candle close -> snapshot returned -> order sent -> accepted by the broker -> fill -> legs
    replaced. The medians are readings, not verdicts: a stage with no pair to subtract is null,
    never zero.
    """
    from datetime import datetime

    def secs(a, b):
        if not a or not b:
            return None
        try:
            t0 = datetime.fromisoformat(str(a).replace(" ET", ""))
            t1 = datetime.fromisoformat(str(b).replace(" ET", ""))
            return round((t1 - t0).total_seconds(), 3)
        except Exception:
            return None

    def med(vals):
        vals = sorted(v for v in vals if v is not None)
        if not vals:
            return None
        n = len(vals)
        return round(vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0, 3)

    by_order = {m.get("order_id"): m for m in measures if m.get("order_id")}
    fill_by_order = {f.get("order_id"): f for f in filled if f.get("order_id")}
    rows = []
    for e in entries:
        oid = e.get("order_id")
        m = by_order.get(oid) or {}
        f = fill_by_order.get(oid) or {}
        rows.append({
            "symbol": e.get("symbol"), "order_id": oid,
            "close_to_snapshot": secs(e.get("signal_close_ts"), e.get("snapshot_ts")),
            "snapshot_to_sent": secs(e.get("snapshot_ts"), e.get("sent_ts")),
            "sent_to_accepted": secs(e.get("sent_ts"), e.get("accepted_ts")),
            "accepted_to_fill": secs(e.get("accepted_ts"), f.get("fill_ts")),
            "fill_to_legs_replaced": secs(f.get("fill_ts"), f.get("legs_replaced_ts")),
            "seconds_to_fill": m.get("seconds_to_fill")})
    return {"entries": len(entries),
            "median": {k: med([r[k] for r in rows]) for k in
                       ("close_to_snapshot", "snapshot_to_sent", "sent_to_accepted", "accepted_to_fill",
                        "fill_to_legs_replaced", "seconds_to_fill")},
            "stage_times": "SPEC v06 §6: candle close -> snapshot returned -> order sent -> order accepted "
                           "by the broker -> fill -> legs replaced",
            "rows": rows[:50]}


def slippage_record(measures):
    """The actual slippage against the NBBO beside the modelled cost line (SPEC v06 §6)."""
    actual = [float(m["slippage_actual_bps"]) for m in measures
              if m.get("slippage_actual_bps") is not None and m.get("filled")]
    modelled = [float(m["slippage_modelled_bps"]) for m in measures if m.get("slippage_modelled_bps") is not None]
    n = len(actual)
    return {"fills": n,
            "actual_mean_bps": round(sum(actual) / n, 3) if n else None,
            "actual_median_bps": (sorted(actual)[n // 2] if n else None),
            "actual_worst_bps": max(actual) if n else None,
            "modelled_bps": (modelled[0] if modelled else None),
            "difference_bps": (round(sum(actual) / n - modelled[0], 3) if n and modelled else None),
            "nbbo": "the ask at send; actual = (fill / ask - 1) x 10000",
            "note": "the modelled figure is a cost line and never moves the execution price"}


def quote_defect_exits(closed, exits, halts=None):
    """His rule 5, 2026-12-12: every quote_defect exit and every post-halt exit on its own line, with
    its count and its result, never merged into the averages."""
    def row(c, kind):
        return {"symbol": c.get("symbol"), "kind": kind, "rule": c.get("rule"),
                "entry": c.get("entry"), "exit": c.get("exit"), "qty": c.get("qty"),
                "pnl": c.get("pnl"), "ts_et": c.get("ts_et"),
                "quote_reason": c.get("quote_reason"), "waited_candles": c.get("waited_candles")}
    qd = [row(c, "quote defect") for c in closed if c.get("quote_defect") or c.get("rule") == "quote_defect"]
    post_halt = [row(c, "post halt") for c in closed if c.get("after_halt")]
    pnl = round(sum(float(r["pnl"] or 0) for r in qd), 2)
    return {"quote_defect": {"count": len(qd), "pnl": pnl, "rows": qd},
            "post_halt": {"count": len(post_halt),
                          "pnl": round(sum(float(r["pnl"] or 0) for r in post_halt), 2), "rows": post_halt},
            "excluded_from_averages": True,
            "replay_note": "in a replay the exit price of a quote-defect or post-halt exit is an "
                           "assumption, not a measurement",
            "rule": "each of these is listed on its own line with its count and its result; none of them "
                    "is folded into the averages"}


def tick_rounding(entries):
    """What the one-cent tick cost, split below and above $33.33 (SPEC v06 §6, acceptance 15c).

    Below $33.33 the 3 bps cap is under a cent, so the tick wins and the offset is larger than the
    percentage rule asked for. This is the record of that, in cents, in bps and as a fraction of R.
    """
    cheap = [e for e in entries if e.get("below_33_33")]
    dear = [e for e in entries if e.get("below_33_33") is False]
    def mean(rows, key):
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    return {"entries": len(entries), "below_33_33": len(cheap),
            "share_pct": round(len(cheap) / len(entries) * 100, 1) if entries else None,
            "mean_offset_bps_below": mean(cheap, "effective_offset_bps"),
            "mean_offset_bps_above": mean(dear, "effective_offset_bps"),
            "mean_fraction_of_R_below": mean(cheap, "offset_fraction_of_R"),
            "mean_fraction_of_R_above": mean(dear, "offset_fraction_of_R"),
            "tick_rounded_entries": sum(1 for e in entries if e.get("tick_rounded")),
            "why": "below $33.33 the 3 bps cap is under one cent, so the one-cent tick wins: the order "
                   "still gets an entry advantage, and the offset is a larger share of price and of R"}


def build(home):
    home = os.path.abspath(home)
    log_dir = os.path.join(home, "log")
    state = json.load(open(os.path.join(home, "state.json"))) if os.path.exists(os.path.join(home, "state.json")) else {}
    cfgp = os.path.join(home, "config.json")
    cfg = json.load(open(cfgp)) if os.path.exists(cfgp) else {}
    files = state.get("log_files")
    if not files:
        files = (cfg.get("log_files") if cfg else {}) or []
    ch = chainmod.Chain(log_dir, files)
    rep = ch.report()
    eq = rows(os.path.join(log_dir, "equity.jsonl"))
    fills = rows(os.path.join(log_dir, "fills.jsonl"))
    rej = rows(os.path.join(log_dir, "rejections.jsonl"))
    quotes = rows(os.path.join(log_dir, "quotes.jsonl"))
    decisions = rows(os.path.join(log_dir, "decisions.jsonl"))
    data_gap = rows(os.path.join(log_dir, "data_gap.jsonl"))
    bars = rows(os.path.join(log_dir, "bars.jsonl"))
    accounts = {}
    for name in (state.get("accounts") or {}):
        acc_rows = [r for r in eq if r.get("account") == name]
        values = [float(r["equity"]) for r in acc_rows if r.get("equity") is not None]
        trades = [r for r in decisions if r.get("account") == name and r.get("kind") == "exit"]
        # EA-16: the 09:30:30 readiness check's trade is excluded from the strategy's numbers - it is a
        # write-path proof, not a trade the engine decided
        closed = [c for c in (state["accounts"][name].get("closed") or []) if not c.get("readiness_check")]
        wins = [c for c in closed if float(c.get("pnl") or 0) > 0]
        losses = [c for c in closed if float(c.get("pnl") or 0) <= 0]
        sa = state["accounts"][name]
        # F8 (SPEC v10 §6.8): gross and net are two keys with one meaning each. `realized_gross` is
        # the strategy's P&L before costs; `realized_net` is after commission and slippage. A snapshot
        # written before `realized_gross` existed wrote its gross under `realized_net`, so there the
        # gross is that figure and the net is computed from it and the costs.
        if sa.get("realized_gross") is not None:
            r_gross = sa.get("realized_gross")
            r_net = sa.get("realized_net")
        else:
            r_gross = sa.get("realized_net") if sa.get("realized_net") is not None else sa.get("realized")
            r_net = (round(float(r_gross) - float(sa.get("costs") or 0), 2)
                     if r_gross is not None and sa.get("costs") is not None else None)
        accounts[name] = {
            "equity": sa.get("equity"),
            # A2B-42: the published gross is the one the closed list below reconciles to - the total
            # over every close, readiness check excluded. `realized` is that same gross, kept under
            # its old name for the readers that have it.
            "realized": r_gross,
            "realized_gross": r_gross,
            "costs": sa.get("costs"),
            "realized_net": r_net,
            "trades": len(closed),
            "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
            "avg_win": round(sum(float(c["pnl"]) for c in wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(float(c["pnl"]) for c in losses) / len(losses), 2) if losses else None,
            "max_drawdown_pct": max_drawdown(values) if values else None,
            "exits": [{"symbol": c.get("symbol"), "rule": c.get("rule"), "class": classify_exit(c.get("rule")),
                       "pnl": c.get("pnl"), "ts_et": c.get("ts_et")} for c in closed],
            "divergences": len((state["accounts"][name].get("divergences") or [])),
        }
    per_condition = {}
    for r in rej:
        for k in r.get("failed") or []:
            per_condition[k] = per_condition.get(k, 0) + 1
    spreads = sorted(float(r["spread_pct"]) for r in decisions + rej if r.get("spread_pct") is not None)
    def pct(p):
        return round(spreads[min(len(spreads) - 1, int(len(spreads) * p))], 3) if spreads else None
    books_log = rows(os.path.join(log_dir, "books.jsonl"))
    # A2B-41: a reused PT_HOME keeps yesterday's rows in this file. The session's own date is in
    # state.json; a row that carries a different day is not part of this report. Rows written before
    # the date was recorded carry none and are kept - a log that cannot say which day it belongs to
    # cannot be filtered honestly.
    _day = str((state or {}).get("session_date") or "")
    if _day:
        books_log = [r for r in books_log if str(r.get("day") or _day) == _day]
    stops = {}
    for b in books_log:
        if b.get("kind") == "book_exit" and b.get("rule") == "stop":
            key = b.get("trigger_source") or "unknown"
            stops[key] = stops.get(key, 0) + 1
    cal_rows = [r for r in books_log if r.get("kind") == "book_parameter_calibrated"]
    book_rows = {}
    for b in books_log:
        if b.get("kind") == "book_exit":
            d = book_rows.setdefault(b["book"], {"trades": 0, "pnl": 0.0, "wins": 0})
            d["trades"] += 1
            d["pnl"] += float(b.get("pnl") or 0)
            d["wins"] += 1 if float(b.get("pnl") or 0) > 0 else 0
    for d in book_rows.values():
        d["pnl"] = round(d["pnl"], 2)
        d["win_rate"] = round(d["wins"] / d["trades"] * 100, 1) if d["trades"] else None
    lat_rows = [r for r in rows(os.path.join(log_dir, "system.jsonl")) if r.get("event") == "latency"]
    latency = {"per_minute": {r["minute"]: {"n": r.get("n"), "p50": r.get("p50_ms"),
                                            "p95": r.get("p95_ms"), "max": r.get("max_ms")}
                              for r in lat_rows},
               "worst_minute": (max(lat_rows, key=lambda r: r.get("p95_ms") or -1)["minute"] if lat_rows else None),
               "minutes_over_warn": sorted({m for r in lat_rows for m in (r.get("over_warn") or [])}),
               "warn_ms": (lat_rows[-1].get("warn_ms") if lat_rows else None)}
    latency["trustworthy"] = not latency["minutes_over_warn"]
    # A2B-44: the engine writes the latency on `entry_decision` (engine.py:1619-1627); `entry_sent` is
    # the account's own posting row and carries none of these fields, so reading them there reported
    # "not recorded" for every live session while the decisions log had them all.
    entries = [r for r in decisions if r.get("kind") == "entry_decision"]
    # SPEC v06 §4, §10: the decision quote is the last quote at or before the candle's close plus a
    # latency, declared 2 s until a measured median exists. The report says which figure it used.
    lat_used = sorted({(r.get("decision_latency_source") or "not recorded") for r in entries})
    decision_latency = {"figure": lat_used[0] if lat_used else "no entries this session",
                        "values_sec": sorted({r.get("decision_latency_sec") for r in entries
                                              if r.get("decision_latency_sec") is not None}),
                        "measured_median": (state.get("decision_latency") or {}),
                        "quote_ages_sec": [r.get("decision_quote_age_sec") for r in entries][:20],
                        "rule": "the decision time is the candle's close plus this latency; the quote is "
                                "the last one at or before it",
                        "replay_note": "a replay sends no orders, so it can never have a measured median: the "
                                       "historical figures use the DECLARED 2.0 s, not a measured value. It errs "
                                       "against us; a live session's median replaces it from the second session on."}
    windows = [r for r in decisions if r.get("kind") == "entry_window"]
    missed_log = [r for r in books_log if r.get("book") == "M" and r.get("kind") == "book_exit"]
    from .books import summarise_missed, summarise_missed_groups
    filled_closed = [c for a in (state.get("accounts") or {}).values() for c in (a.get("closed") or [])]
    def pct_after_costs(c):
        entry, exit_px = float(c.get("entry") or 0), float(c.get("exit") or 0)
        qty = float(c.get("qty") or 0)
        notional = entry * qty
        if not notional:
            return None
        commission = 2.0 * qty * float((state.get("commission_per_share") or 0.005))
        slip = float((state.get("slippage_pct") or 0.02)) / 100.0 * (entry + exit_px) * qty
        return round((float(c.get("pnl") or 0) - commission - slip) / notional * 100, 4)
    filled_pcts = [pct_after_costs(c) for c in filled_closed if c.get("pnl") is not None]
    displaced = {}
    for c in filled_closed:
        p = pct_after_costs(c)
        if p is not None:
            displaced.setdefault(c.get("symbol"), p)
    missed = summarise_missed(missed_log, filled_pcts, displaced, cfg)
    missed["groups"] = summarise_missed_groups(missed_log, filled_pcts, cfg)
    paired = [r for r in rows(os.path.join(log_dir, "paired.jsonl")) if r.get("kind") == "paired_result"]
    # A2B-38 follow-up: a pair whose exits were priced from a fallback rather than a quote publishes a
    # difference that is not agreement. Counted beside the replay's unresolved_exits so the two are read
    # together, and printed, not left in the record for someone to open.
    paired_unpriced = [r for r in paired if int(r.get("unpriced_exits") or 0)]
    paired_unpriced_exits = sum(int(r.get("unpriced_exits") or 0) for r in paired)
    qqq_bars = [b for b in bars if b.get("symbol") == "QQQ"]
    qqq_return = None
    if qqq_bars:
        # the benchmark's open by its own 09:30 timestamp, not by its position in the list: a name with
        # no trade in the 09:30 minute has no 09:30 candle, and bars[0] would be a later open
        from .signals import session_open as _session_open
        first, _late = _session_open(qqq_bars)
        last = float(qqq_bars[-1]["c"])
        qqq_return = round((last / first - 1) * 100, 3) if first else None
    summary = {
        "session": state.get("session_date"),
        "accounts": accounts,
        "books": book_rows,
        "stop_triggers": stops,
        "atr_calibration": (cal_rows[-1] if cal_rows else {}),
        "v5_overlap": v5_overlap(books_log),
        "latency": latency,
        "decision_latency": decision_latency,
        # SPEC v06 §6: the six stage times, as medians; §6: actual slippage beside the modelled line
        "stage_times": stage_times([r for r in decisions if r.get("kind") == "entry_sent"],
                                   [r for r in decisions if r.get("kind") == "entry_fill_measure"],
                                   [r for r in decisions if r.get("kind") == "entry_filled"]),
        "slippage": slippage_record([r for r in decisions if r.get("kind") == "entry_fill_measure"]),
        # SPEC v06 §2 and §12: every name-day that could not be evaluated, counted by reason
        "data_gap": {"records": len(data_gap),
                     "names": len({g.get("symbol") for g in data_gap}),
                     "by_reason": {k: sum(1 for g in data_gap if g.get("reason") == k)
                                   for k in sorted({g.get("reason") for g in data_gap if g.get("reason")})},
                     "rows": data_gap[-40:]},
        # his rule 5: quote-defect and post-halt exits on their own lines, never in the averages
        "quote_defect_exits": quote_defect_exits(filled_closed, decisions),
        # CL-9: trades whose bracket legs could not be moved to the fill price, flagged for this report
        "levels_unadjusted": {"count": len([r for r in decisions if r.get("kind") == "levels_adjustment_failed"]),
                              "trades": [{"symbol": r.get("symbol"), "account": r.get("account"),
                                          "leg": r.get("leg"), "kept_level": r.get("kept_level"),
                                          "wanted_level": r.get("wanted_level"), "http": r.get("http"),
                                          "at": r.get("at")}
                                         for r in decisions if r.get("kind") == "levels_adjustment_failed"]},
        "missed_entries": missed,
        "entry_windows": entry_windows(windows, missed_log, latency),
        "shadow_book": shadowmod.summary_from_log(log_dir),
        "paired": {"entries": len(paired),
                   "a_pnl": round(sum(float(r["a"]["pnl"]) for r in paired), 2),
                   "b_pnl": round(sum(float(r["b"]["pnl"]) for r in paired), 2),
                   "b_minus_a": round(sum(float(r["difference_b_minus_a"]) for r in paired), 2),
                   "unpriced": {"pairs": len(paired_unpriced), "exits": paired_unpriced_exits,
                                "note": "pairs whose exit price came from a fallback rather than a quote "
                                        "(the level, the bar's open, or the entry when no quote was ever "
                                        "seen). Their difference is not the two paths agreeing, and it is "
                                        "counted here rather than read off the record."}},
        "qqq_return_pct": qqq_return,
        "position_size_result": {p: round(sum(float(c.get("pnl") or 0) for a in (state.get("accounts") or {}).values()
                                              for c in (a.get("closed") or [])) * p / 20.0, 2) for p in (20, 50, 100)},
        "spread_distribution": {"n": len(spreads), "p10": pct(0.10), "median": pct(0.50), "p90": pct(0.90)},
        "tick_rounding": tick_rounding(entries),
        "rejections_by_condition": per_condition,
        "refused_quotes": len(quotes),
        "reliability": {"minutes_evaluated": state.get("minutes"),
                        "missed": state.get("missed") or [],
                        "connection_drops": len([r for r in rows(os.path.join(log_dir, "system.jsonl"))
                                                 if r.get("event") == "stream_disconnected"]),
                        "code_changes": len([r for r in rows(os.path.join(log_dir, "system.jsonl"))
                                             if r.get("event") == "code_changed_in_session"])},
        "integrity": {"ok": rep["ok"], "head": rep["head"], "records": rep["total_records"],
                      "files": {k: v["records"] for k, v in rep["files"].items()},
                      "error": rep["error"]},
        "bars": {"records": len(bars), "symbols": len({b.get("symbol") for b in bars})},
        "costs": {"commission_per_share": (state.get("commission_per_share") or 0.005)},
    }
    return summary


def write(home, out_dir=None):
    out_dir = out_dir or os.path.join(home, "reports")
    os.makedirs(out_dir, exist_ok=True)
    summary = build(home)
    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    with open(os.path.join(out_dir, "trades.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["account", "symbol", "rule", "classification", "pnl", "ts_et"])
        for name, a in summary["accounts"].items():
            for e in a["exits"]:
                w.writerow([name, e["symbol"], e["rule"], e["class"], e["pnl"], e["ts_et"]])
    lines = ["# Session report %s" % summary["session"], "",
             "Chain: %s, %d records, verified by recomputing every hash" %
             ("VERIFIED" if summary["integrity"]["ok"] else "BROKEN", summary["integrity"]["records"]),
             "Data: Alpaca SIP for bars, trades and quotes, one stream connection. The volume baseline "
             "and the ATR inputs are SIP and split-adjusted; condition 7 is the live SIP NBBO.", ""]
    for name, a in summary["accounts"].items():
        lines += ["## Account %s" % name,
                  "- equity %s, realized gross %s, costs %s, realized net %s, trades %s, win rate %s%%" % (
                      a["equity"], a["realized_gross"], a["costs"], a["realized_net"], a["trades"], a["win_rate"]),
                  "- average win %s, average loss %s, max drawdown %s%%" % (a["avg_win"], a["avg_loss"], a["max_drawdown_pct"]),
                  "- divergences %s" % a["divergences"], ""]
    me = summary["missed_entries"]
    ew = summary["entry_windows"]
    lines.append("## Missed entries (counterfactual)")
    lines.append("- missed %s trades; missed mean pct %s (n=%s, stderr %s); filled mean pct %s (n=%s)" % (
        me["count"], me["missed"]["mean"], me["missed"]["n"], me["missed"]["stderr"],
        me["filled"]["mean"], me["filled"]["n"]))
    lines.append("- net of the displaced trade: mean pct %s (n=%s)" % (
        me["missed_net_of_displacement"]["mean"], me["missed_net_of_displacement"]["n"]))
    lines.append("- candidate offsets: " + ", ".join(
        "%s bps would have filled %s of %s" % (k, v["would_have_filled"], v["of"])
        for k, v in me["candidates"].items()))
    for g in ("returned", "ran", "unclear"):
        gg = me["groups"][g]
        lines.append("- group %s: n=%s mean=%s stderr=%s evaluable=%s lever=%s" % (
            g, gg["n"], gg["mean"], gg["stderr"], gg["evaluable"], gg["lever"]))
    lines.append("- " + me["groups"]["reading"])
    lines.append("- DECISION RULE, " + me["decision_rule"])
    lines.append("")
    lines.append("## Entry windows (mechanism)")
    lines.append("- %s orders observed; classifications %s; returned to the limit %s; ask never approached %s" % (
        ew["orders"], ew["classifications"], ew["returned_to_limit"], ew["ask_never_approached"]))
    lines.append("- " + ew["reading"])
    untrusted = [r for r in ew["rows"] if r["trustworthy"] is False]
    if untrusted:
        lines.append("- WARNING: the window figures for minutes %s are not trustworthy: stream latency p95 "
                     "was over the warning threshold, so the quote readings in those minutes are stale" %
                     sorted({r["minute"] for r in untrusted}))
    lines.append("")
    lines.append("## V5, the wider offset as a whole account")
    v5 = summary["v5_overlap"]
    lines += v5_overlap_lines(v5)
    lines.append("")
    lines.append("## Stream latency")
    lat = summary["latency"]
    lines.append("- minutes with latency data %s; worst minute %s; p95 over the %s ms warning in %s minutes" %
                 (len(lat["per_minute"]), lat["worst_minute"], lat["warn_ms"],
                  len(lat.get("untrustworthy_minutes") or lat["minutes_over_warn"])))
    lines.append("- untrustworthy minutes, entry window only (%s-%s): %s" %
                 (cfg_window(lat), "", (lat.get("untrustworthy_minutes") or [])))
    lines.append("- pre-market minutes logged as a check and never used to decide: %s" %
                 len(lat.get("premarket_minutes") or []))
    if lat["per_minute"]:
        wm = lat["worst_minute"]
        lines.append("- worst minute detail: %s -> %s" % (wm, lat["per_minute"].get(wm)))
    tr = summary["tick_rounding"]
    lines += ["", "## Tick rounding and the cheap names",
              "- entries %s; below $33.33: %s (%s%%); of those, %s were rounded up to the cent" %
              (tr["entries"], tr["below_33_33"], tr["share_pct"], tr["tick_rounded_entries"]),
              "- mean effective offset: %s bps below $33.33, %s bps above" %
              (tr["mean_offset_bps_below"], tr["mean_offset_bps_above"]),
              "- mean offset as a fraction of R: %s below, %s above" %
              (tr["mean_fraction_of_R_below"], tr["mean_fraction_of_R_above"]),
              "- " + tr["why"]]
    st = summary["stage_times"]["median"]
    sl = summary["slippage"]
    dg = summary["data_gap"]
    lu = summary["levels_unadjusted"]
    qd_x = summary["quote_defect_exits"]
    dl = summary["decision_latency"]
    lines += ["", "## Stage times (v06 §6)",
              "- medians in seconds: close->snapshot %s, snapshot->sent %s, sent->accepted %s, "
              "accepted->fill %s, fill->legs replaced %s, total to fill %s" %
              (st["close_to_snapshot"], st["snapshot_to_sent"], st["sent_to_accepted"],
               st["accepted_to_fill"], st["fill_to_legs_replaced"], st["seconds_to_fill"]),
              "", "## Slippage: actual beside modelled",
              "- fills %s; actual mean %s bps (median %s, worst %s) against the NBBO; modelled %s bps; "
              "difference %s bps" % (sl["fills"], sl["actual_mean_bps"], sl["actual_median_bps"],
                                     sl["actual_worst_bps"], sl["modelled_bps"], sl["difference_bps"]),
              "- " + sl["note"],
              "", "## Decision latency",
              "- figure used: %s (declared or measured, named); values %s s; measured median %s" %
              (dl["figure"], dl["values_sec"], dl["measured_median"]),
              "- " + dl["replay_note"],
              "", "## Data gaps (names that could not be evaluated)",
              "- records %s across %s names; by reason %s" % (dg["records"], dg["names"], dg["by_reason"]),
              "", "## Exits outside the averages (quote defect, post halt)",
              "- quote defect: %s exit(s), result %s %s" % (qd_x["quote_defect"]["count"], qd_x["quote_defect"]["pnl"],
                                                            [(r["symbol"], r["exit"], r["pnl"]) for r in qd_x["quote_defect"]["rows"]]),
              "- post halt: %s exit(s), result %s %s" % (qd_x["post_halt"]["count"], qd_x["post_halt"]["pnl"],
                                                         [(r["symbol"], r["exit"], r["pnl"]) for r in qd_x["post_halt"]["rows"]]),
              "- " + qd_x["replay_note"],
              "", "## Bracket legs that could not be moved to the fill price",
              "- %s trade(s) %s" % (lu["count"], [(t["symbol"], t["kept_level"], t["wanted_level"]) for t in lu["trades"]]),
              "", "## Stop mechanics",
              "- stop triggers by price source: %s (the broker triggers on a trade; the virtual books do too, "
              "and the bid is only the sale price after the trigger)" % summary["stop_triggers"],
              "- V2 calibration: %s" % summary["atr_calibration"]]
    lines += ["", "## Books"] + ["- %s: %s trades, %s realized, win rate %s%%" % (k, v["trades"], v["pnl"], v["win_rate"])
                             for k, v in sorted(summary["books"].items())]
    sb = summary["shadow_book"]
    lines += ["", "## Could have been taken (ranks 101-190)",
              "- signals %s, would have won a slot %s, blocked %s" % (sb["signals"], sb["would_have_won"], sb["blocked"]),
              "- virtual A %s before costs / %s after; virtual B %s / %s" %
              (sb["a_pnl_before_costs"], sb["a_pnl_after_costs"], sb["b_pnl_before_costs"], sb["b_pnl_after_costs"]),
              "", "## Paired ledger",
              "- entries %s, A %s, B %s, B minus A %s" % (summary["paired"]["entries"], summary["paired"]["a_pnl"],
                                                         summary["paired"]["b_pnl"], summary["paired"]["b_minus_a"]),
              "- never priced from a quote: %s pairs, %s exits - their difference is not agreement" %
              (summary["paired"]["unpriced"]["pairs"], summary["paired"]["unpriced"]["exits"]),
              "", "## Reliability",
              "- minutes evaluated %s, connection drops %s, in-session code changes %s" %
              (summary["reliability"]["minutes_evaluated"], summary["reliability"]["connection_drops"],
               summary["reliability"]["code_changes"]),
              "- bars persisted: %s rows across %s symbols" % (summary["bars"]["records"], summary["bars"]["symbols"]), ""]
    with open(os.path.join(out_dir, "report.md"), "w") as f:
        f.write("\n".join(lines) + "\n")
    return summary


if __name__ == "__main__":
    home = sys.argv[1] if len(sys.argv) > 1 else "."
    s = write(home)
    print(json.dumps({"ok": s["integrity"]["ok"], "records": s["integrity"]["records"]}))
