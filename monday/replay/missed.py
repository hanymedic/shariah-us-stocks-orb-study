"""The missed book and its decision rule (§9, item 22).

A cancelled entry opens a missed position at the first ask after the cancel. It follows A's and
B's exits, measured in % of notional, and the result of the trade that took the slot is netted
against it.

The split is by mechanism, and each group moves only its own lever:
    ran       the ask did not come back to the limit   -> the entry offset, one step, to 5 bps / 6 bps
    returned  the ask came back within 60 s            -> the window, one step, 10 s -> 20 s, and 20 s
                                                          is the last step
Each group is judged on its own: a step only if the group's mean % return beats the filled set's by
more than one standard error, with at least 20 trades.
"""
import math

from .signals import FLAT_I          # the bar closing at 15:50, index 379: one definition, not two

STOP_PCT = 0.0065
TARGET_PCT = 0.0130
TICK = 0.01                 # the target triggers at target + 1c and fills at the target (§7)
MIN_SESSIONS = 10           # §9: after 10 sessions, each group is judged on its own


def group_of(entry):
    if entry.get("returned_within_60s") is None:
        return None
    return "returned" if entry["returned_within_60s"] else "ran"


def last_traded(bars, last_i, floor_i=0):
    """(minute, bar) of the last minute at or before `last_i` that actually traded.

    A minute a name did not trade in has no bar, and no bar is not a price: reading
    bars[last_i] and treating its absence as the entry price closes the position at exactly 0.00%
    whatever the price did. The scan walks backwards to the last minute that did trade, and a
    non-positive close is refused rather than published as a -100% result.
    """
    top = min(int(last_i), len(bars or []) - 1)
    for j in range(top, max(int(floor_i), 0) - 1, -1):
        b = bars[j]
        if b is None:
            continue
        close = b.get("c")
        if close is None or not float(close) > 0:
            raise ValueError("missed position: minute %d of the tail closes at %r, which is not a "
                             "price; refusing rather than reporting a -100%% result" % (j, close))
        return j, b
    return None, None


def track_a(entry_px, bars, start_i, stop_pct=STOP_PCT, target_pct=TARGET_PCT, flat_i=None):
    """A's exits on a missed position, in % of notional: stop, target, or the session's flatten.

    GR-1: the flatten is the session's own, passed in from the day (`flat_i`), and only falls back to
    the normal-session index when the caller has none. A constant here was right for every session
    anyone had thought of and wrong for the first early close.
    """
    pct, kind, _amb = track_a_ambiguous(entry_px, bars, start_i, stop_pct, target_pct, flat_i)
    return pct, kind


def track_a_ambiguous(entry_px, bars, start_i, stop_pct=STOP_PCT, target_pct=TARGET_PCT, flat_i=None,
                      quotes=None):
    """track_a's (pct, kind) and whether the exit fell in an ambiguous minute.

    N3 (§7.8, §11.4): `start_i` is the missed position's fill minute, read through the replay's own
    fill-minute rule (books.fill_minute_view): no target on that bar, and a stop there counts among
    the ambiguous minutes.
    """
    from . import books as B
    flat_i = min(FLAT_I if flat_i is None else int(flat_i), len(bars) - 1)
    # MR5 (§6.4, §7.7, §9.1, §11.4): A's own exit rule, as B's side runs B's. The levels are the
    # shared half-up cents; a stop is a broker leg priced without a quote - at its level, or at the
    # open on a gap; a minute spanning both levels is settled by its open where it can be.
    stop = B.half_up_cent(entry_px * (1 - stop_pct))
    target = B.half_up_cent(entry_px * (1 + target_pct))
    pos = {"entry": entry_px, "entry_minute": start_i, "stop": stop, "target": target,
           "floor": None}
    for i in range(start_i, flat_i + 1):
        b = bars[i] if i < len(bars) else None
        if b is None:                     # the name has no bar in this minute: absent, not a price
            continue
        probe, on_fill_bar = B.fill_minute_view(pos, i)
        if quotes is not None:
            # MR10 (§8.2, §9.1): the day's recorded quotes, as M1 gives B's side - the stop sells at
            # the first usable bid at or under it in the trigger minute, as the books' stop does
            q = quotes(i) or {}
            out = B.exit_for_bar(dict(b, i=i), probe, "stop_first", bid=q.get("bid"),
                                 quote_defect=bool(q.get("quote_defect")), path=q.get("stop_path"))
        else:
            out = B.exit_for_bar(dict(b, i=i), probe, "stop_first", bid=None, quote_defect=True)
        if out:
            return ((float(out["price"]) / entry_px - 1) * 100.0, out["kind"],
                    bool(on_fill_bar or out.get("ambiguous")))
    # the flatten is the last minute that TRADED at or before 15:50, not bars[FLAT_I]: a name with
    # no bar in that minute used to close at its entry price, a result of exactly zero whatever the
    # price did. The scan stops at the entry minute: a price from before the entry is not an exit.
    _j, tail = last_traded(bars, flat_i, start_i)
    last = tail["c"] if tail is not None else entry_px
    return (float(last) / entry_px - 1) * 100.0, "time", False


def track_b(entry_px, bars, start_i, stop_pct=STOP_PCT, target_pct=TARGET_PCT, halted=None,
            flat_i=None, quotes=None):
    """B's exits on a missed position, in % of notional, through the account's own helper.

    §9 says the missed position follows A's and B's exits. B's exits are §7's: half the entry at the
    target, the runner's stop at the entry once that fills, then the first of that stop, a completed
    candle closing below EMA9, a candle closing below VWAP, or the 15:50 flatten. This used to be a
    second, reduced implementation with no candle exits at all, published under the name "B" - a row
    that says B while running a different rule is a number that will be read as B's and is not.

    M1 (§8.2, §9.1): the exits read the day's recorded quotes, as the main replay's B does.
    `quotes(i)` returns minute i's quote context for books.b_exits_for_bar - the leg bid and its
    §7.12 defect, the candle exit's bid and defect at the candle close plus the latency, the stop's
    recorded path, and whether the name was halted. The engine passes it (engine.simulate_day). A
    caller with no quotes at all gets §7.12's missing-quote case for every minute: the candle exits
    wait at most three completed candles and then sell at market as quote_defect, and halted minutes
    do not count toward the three.
    """
    from . import books as B
    from . import signals as sig
    stop = B.half_up_cent(entry_px * (1 - stop_pct))
    target = B.half_up_cent(entry_px * (1 + target_pct))
    pos = {"symbol": None, "entry": entry_px, "fill_price": entry_px, "shares": 2.0,
           "entry_slip": 0.0, "stop": stop, "target": target, "floor": None, "trail": None,
           "hwm": entry_px, "entry_minute": start_i, "entry_bar": start_i,
           "risk_ps": entry_px - stop, "risk": 2.0 * (entry_px - stop), "meta": {},
           "b": {"h1": 1.0, "h2": 1.0, "h1_open": True, "h2_open": True,
                 "runner_stop": None, "wait": None}}
    ser = sig.Series(bars)
    last_i = min(FLAT_I if flat_i is None else int(flat_i), len(bars) - 1)
    got = []
    ambiguous = False
    for i in range(start_i, last_i + 1):
        bar = bars[i] if i < len(bars) else None
        if bar is None:
            continue
        at = ser.at(i)
        ctx = {"bid": None, "quote_defect": "missing", "policy": "stop_first",
               "ema9": at.get("ema9"), "vwap": at.get("vwap"),
               "halted": bool(halted and i in halted)}
        if quotes is not None:
            ctx.update(quotes(i))
        # N3 (§7.8, §11.4): the first minute is the missed position's fill minute, read through the
        # replay's own rule - no target on that bar, and an exit there is an ambiguous minute
        probe, on_fill_bar = B.fill_minute_view(pos, i, ctx.get("policy", "stop_first"))
        outs = B.mark_fill_minute(B.b_exits_for_bar(bar, probe, i, ctx), on_fill_bar)
        for o in outs:
            # one record can take both halves at once (a stop before the target); the label says so
            # once per half, so "stop/stop" stays readable beside "target/quote-defect"
            halves = 2 if o["shares"] >= 2.0 - 1e-9 else 1
            for _ in range(halves):
                got.append((o["shares"] / halves, (o["price"] / entry_px - 1.0) * 100.0,
                            o["kind"]))
            if o.get("ambiguous"):
                ambiguous = True
        if not pos["b"]["h1_open"] and not pos["b"]["h2_open"]:
            break
    left = (pos["b"]["h1"] if pos["b"]["h1_open"] else 0.0) + (pos["b"]["h2"] if pos["b"]["h2_open"] else 0.0)
    if left > 0:
        halves = 2 if left >= 2.0 - 1e-9 else 1
        _j, tail = last_traded(bars, last_i)   # the last minute that actually traded
        exit_px = tail["c"] if tail is not None else entry_px
        for _ in range(halves):
            got.append((left / halves, (exit_px / entry_px - 1.0) * 100.0, "time"))
    if not got:
        return 0.0, "none", ambiguous
    total = sum(s for s, _p, _k in got) or 1.0
    b_pct = sum(s * p for s, p, _k in got) / total
    return b_pct, "/".join(k for _s, _p, k in got), ambiguous


def signal_key(t):
    """The entry signal a trade record belongs to (D1, the owner's decision of 15 December 2026,
    decision 34).

    The record's `entry_id`, which the book stamps at the entry, names it. A record without one
    (written before the id existed, or built by hand) is its own trade: records are combined only
    when an explicit id says they are one entry, never on a guess from the symbol and the minute.
    """
    eid = t.get("entry_id")
    if eid is not None:
        return (t.get("book"), t.get("day"), eid)
    return ("record", id(t))


def per_signal(trades):
    """One trade per entry signal, in the order each signal's first record appears.

    D1 (the owner's decision of 15 December 2026, decision 34): account B books a record per half
    when its halves exit apart and one record when both stop together, so counting records mixes
    units and favours winners. The records of one entry are combined into one trade: P&L, gross,
    costs, risk and shares are the sums of its records, R is the summed P&L over the summed risk,
    and win or loss is read on the summed P&L. The entry price is the share-weighted entry, so
    entry x shares is the signal's notional. A signal is a quote-defect trade if any of its exits
    is, and ambiguous if any of its exits is. A signal booked as one record is returned as it is.
    Daily and total P&L do not change: they are sums either way.
    """
    groups = {}
    order = []
    for t in trades or []:
        k = signal_key(t)
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(t)
    out = []
    for k in order:
        recs = groups[k]
        if len(recs) == 1:
            out.append(recs[0])
            continue
        shares = sum(float(t.get("shares") or 0.0) for t in recs)
        notional = sum(float(t.get("entry") or 0.0) * float(t.get("shares") or 0.0) for t in recs)
        pnl = sum(float(t.get("pnl") or 0.0) for t in recs)
        risk = sum(float(t.get("risk") or 0.0) for t in recs)
        comm = sum(float((t.get("costs") or {}).get("commission") or 0.0) for t in recs)
        slip = sum(float((t.get("costs") or {}).get("slippage") or 0.0) for t in recs)
        defect = [t for t in recs if t.get("kind") == "quote-defect"]
        last = max(recs, key=lambda t: (t.get("exit_minute") or 0))
        one = dict(recs[0])
        one.update({
            "shares": shares,
            "entry": (notional / shares) if shares else recs[0].get("entry"),
            "exit": last.get("exit"), "exit_minute": last.get("exit_minute"),
            "exit_bar": last.get("exit_bar"), "exit_i": last.get("exit_i"),
            "pnl": pnl, "risk": risk, "r": pnl / (risk or 1e-9),
            "gross": sum(float(t.get("gross", t.get("pnl")) or 0.0) for t in recs),
            "costs": {"commission": comm, "slippage": slip},
            "kind": "quote-defect" if defect else "/".join(str(t.get("kind")) for t in recs),
            "ambiguous": any(t.get("ambiguous") for t in recs),
            "records": len(recs),
        })
        if defect:
            one["quote_defect"] = True
        one.pop("half", None)
        out.append(one)
    return out


def attach_slot_trades(rows, trades, entries=None):
    """Net the result of the trade that took the slot against each missed position (§9).

    A wider limit would have filled and held a slot, so the trade that actually took that slot is
    displaced: its result is subtracted from the missed one and the comparison is portfolio against
    portfolio, never trade against trade. The displaced trade is the book's own next filled trade
    from the cancelled entry's minute on, on the same session.

    D5 (the owner's decision of 15 December 2026, decision 34): the search starts AT the cancelled
    entry's minute (>=), not after it. In the replay a cancelled order holds no slot, so a
    lower-ranked candidate that filled in the same minute took the slot the missed entry would have
    held. In that minute only a candidate ranked below the cancelled entry counts, the first of them
    in rank (`entries`, the session's entry attempts in rank order, gives the rank); one ranked
    above it would have filled anyway. A trade of the cancelled entry's own signal (its book,
    symbol and minute) is never its own displaced trade. Without `entries` the rank is unknown and
    every other fill in that minute counts, in entry-minute then exit-minute order.

    A row with no displaced trade is left with slot_trade_pct None and counted as unmatched. It is
    not netted against zero, which would credit the missed book with a trade that never happened.
    """
    by_book = {}
    # D1: the displaced trade is one entry signal, both of B's halves together
    for t in per_signal(trades):
        if t.get("entry_minute") is None:
            continue
        by_book.setdefault(t.get("book"), []).append(t)
    for v in by_book.values():
        v.sort(key=lambda t: (t["entry_minute"], t.get("exit_minute") or 0))
    rank = {}
    for n, e in enumerate(entries or []):
        rank.setdefault((e.get("book"), e.get("symbol"), e.get("minute", e.get("i", -2) + 1)), n)
    for r in rows:
        minute = r.get("minute", r["i"] + 1)
        own = rank.get((r.get("book"), r.get("symbol"), minute))
        same, later = [], []
        for t in by_book.get(r.get("book"), []):
            if t["entry_minute"] < minute:
                continue
            if t["entry_minute"] == minute:
                if t.get("symbol") == r.get("symbol"):
                    continue                    # the cancelled entry's own signal
                n = rank.get((t.get("book"), t.get("symbol"), minute))
                if own is not None and n is not None and n < own:
                    continue                    # ranked above the cancelled entry: not displaced
                same.append((n if n is not None else float("inf"), t))
            else:
                later.append(t)
        same.sort(key=lambda x: x[0])           # stable: exit-minute order within an unknown rank
        nxt = same[0][1] if same else (later[0] if later else None)
        if nxt is None:
            r.setdefault("slot_trade_pct", None)
            r.setdefault("slot_symbol", None)
            continue
        notional = float(nxt.get("entry") or 0) * float(nxt.get("shares") or 0)
        r["slot_trade_pct"] = (100.0 * float(nxt.get("pnl") or 0) / notional) if notional else None
        r["slot_symbol"] = nxt.get("symbol")
    for r in rows:
        if r.get("slot_trade_pct") is None:
            r["net_pct"] = None
            r["b_net_pct"] = None
        else:
            r["net_pct"] = r["return_pct"] - r["slot_trade_pct"]
            r["b_net_pct"] = r["b_pct"] - r["slot_trade_pct"]
    return rows


def filled_any(entry):
    """True when any part of the entry filled: the order itself, or B's second half (B5).

    M2 (§9.1, §9.2): B sends its halves as two orders. A first half that missed beside a second half
    that filled is a position holding the slot, not a miss.
    """
    return bool(entry.get("filled") or (entry.get("second_half") or {}).get("filled"))


def after_costs_pct(entry_px, pct):
    """A missed position's result in % of notional after §6.8's costs, as live counts them.

    MR4: commission $0.005 a share on both sides and 0.02% slippage on the entry's and the exit's
    notional (monday/books.py `net_of_costs`). In % of the entry's notional the share count drops out:
    commission 2 x 0.005 / entry, slippage 0.02% x (1 + exit / entry), and exit / entry is 1 + pct.
    The filled set and the displaced trade are both after costs, so a missed row is too.
    """
    from . import books as B
    entry_px = float(entry_px)
    if pct is None or not entry_px > 0:
        return pct
    commission = 2.0 * B.COMMISSION_PER_SHARE / entry_px * 100.0
    slippage = (B.SLIP_BPS / 1e4) * (2.0 + float(pct) / 100.0) * 100.0
    return float(pct) - commission - slippage


def build(entries, bars_by_symbol, day=None, trades=None, flat_i=None):
    """One row per cancelled entry that opened a missed position."""
    rows = []
    for n_entry, e in enumerate(entries):
        if filled_any(e):
            continue
        first = e.get("first_ask_after_cancel")
        g = group_of(e)
        if first is None or g is None:
            continue
        bars = bars_by_symbol.get(e["symbol"])
        if not bars:
            continue
        if e.get("missed_a") is not None:
            # MR10: priced by the engine against the day's recorded quotes, as missed_b is (M1)
            ret, kind, amb = e["missed_a"]
            a_with = "recorded quotes"
        else:
            ret, kind, amb = track_a_ambiguous(first, bars, e["i"] + 1, flat_i=flat_i)
            a_with = "no quotes"
        if e.get("missed_b") is not None:
            # M1: priced by the engine against the day's recorded quotes (§8.2)
            b_ret, b_kind, b_amb = e["missed_b"]
        else:
            b_ret, b_kind, b_amb = track_b(first, bars, e["i"] + 1, flat_i=flat_i)
        rows.append({"book": e["book"], "symbol": e["symbol"], "i": e["i"], "day": day,
                     "minute": e.get("minute", e["i"] + 1),
                     # D5: the entry's place in the session's rank order, for the displaced trade
                     "rank": n_entry,
                     "group": g, "entry": first,
                     # MR4 (§6.8, §9): after costs, as the filled set and the displaced trade are
                     "return_pct": after_costs_pct(first, ret), "return_pct_before_costs": ret,
                     "exit": kind, "ambiguous": amb, "a_priced_with": a_with,
                     "b_pct": after_costs_pct(first, b_ret), "b_pct_before_costs": b_ret,
                     "b_exit": b_kind, "b_ambiguous": b_amb,
                     "limit": e["limit"], "slot_trade_pct": e.get("slot_trade_pct")})
    return attach_slot_trades(rows, trades, entries=entries) if trades is not None else rows


def _stats(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None, None, 0
    m = sum(xs) / len(xs)
    if len(xs) < 2:
        return m, None, len(xs)
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    return m, math.sqrt(var / len(xs)), len(xs)


def decide(rows, filled_returns, window_s=10.0, offset_bps=2.0, cap_bps=3.0, widened=None,
           min_trades=20, steps=1.0, sessions_seen=None, min_sessions=MIN_SESSIONS,
           key="return_pct", basis="net"):
    """The §9 decision rule, per group, each on its own lever and its own current value.

    The engine's MissedBook declares the same two levers the same way: the `ran` group's lever is the
    entry offset (one step to V5's 5 bps with a 6 bps cap), the `returned` group's lever is the entry
    window (one step 10 s -> 20 s, and 20 s is the last step). There is no single combined flag: a
    group that has reached its final step does not move again, and the other group still can.
    `widened` is accepted only so a caller written against the older signature keeps working.
    """
    if widened and offset_bps < 5:
        offset_bps = 5.0
        cap_bps = 6.0
    # §9: the rule is read after 10 sessions, not after 10 trades. A session count that was never
    # given is not zero sessions and not ten either: the gate is unknown, and an unknown gate does
    # not move a lever.
    if sessions_seen is None:
        gate, gate_open = "unknown: no session count given", False
    elif int(sessions_seen) >= int(min_sessions):
        gate, gate_open = "open", True
    else:
        gate, gate_open = "closed: %d of %d sessions" % (int(sessions_seen), int(min_sessions)), False
    f_mean, f_se, f_n = _stats(filled_returns)
    out = {"filled": {"mean_pct": f_mean, "se": f_se, "n": f_n},
           "window_s": window_s, "offset_bps": offset_bps, "cap_bps": cap_bps,
           "sessions_seen": sessions_seen, "min_sessions": int(min_sessions), "gate": gate,
           "exit_rule": key, "basis": basis,
           "comparison": "portfolio against portfolio: the displaced trade's result is subtracted "
                         "from the missed one (§9); the gross mean is published, never decisive",
           "groups": {}, "moves": []}
    net_key = {"return_pct": "net_pct", "b_pct": "b_net_pct"}.get(key)
    for group, lever in (("ran", "offset"), ("returned", "window")):
        g_rows = [r for r in rows if r["group"] == group]
        gross = [r.get(key) for r in g_rows]
        netted = [r.get(net_key) for r in g_rows if net_key and r.get(net_key) is not None]
        unmatched = (len(g_rows) - len(netted)) if net_key else None
        g_m, g_se, g_n = _stats(gross)
        n_m, n_se, n_n = _stats(netted)
        m, se, n = (n_m, n_se, n_n) if basis == "net" else (g_m, g_se, g_n)
        gap = (m - f_mean) if (m is not None and f_mean is not None) else None
        diff_se = math.sqrt((se or 0) ** 2 + (f_se or 0) ** 2) if se is not None and f_se is not None else None
        fires = bool(gate_open and gap is not None and diff_se and gap > diff_se
                     and n >= min_trades)
        why = None
        if not gate_open:
            why = "gate " + gate
        elif basis == "net" and not netted:
            why = "no displaced trade matched: nothing to net the missed set against"
        elif gap is None:
            why = "no missed return in this group"
        elif n < min_trades:
            why = "%d netted trades, %d needed" % (n, min_trades)
        elif not (diff_se and gap > diff_se):
            why = "the gap does not clear one standard error"
        at_final = (offset_bps >= 5.0) if group == "ran" else (window_s >= 20.0)
        out["groups"][group] = {"lever": lever, "mean_pct": m, "se": se, "n": n,
                                "gap_vs_filled": gap, "gap_se": diff_se, "fires": fires,
                                "basis": basis, "why_not": why,
                                "gross": {"mean_pct": g_m, "se": g_se, "n": g_n},
                                "net": {"mean_pct": n_m, "se": n_se, "n": n_n},
                                "unmatched": unmatched,
                                "at_final_step": at_final}
        if not fires or at_final:
            continue
        if group == "ran":
            out["moves"].append({"lever": "offset", "from": "§6 (%g bps, %g bps cap)"
                                 % (offset_bps, cap_bps), "to": "V5 (5 bps, 6 bps cap)"})
            out["offset_bps"], out["cap_bps"] = 5.0, 6.0
            out["groups"][group]["at_final_step"] = True
        else:
            out["moves"].append({"lever": "window", "from": "%g s" % window_s, "to": "20 s"})
            out["window_s"] = 20.0
            out["groups"][group]["at_final_step"] = True
    return out


def decide_both(rows, filled_a, filled_b, sessions_seen=None, **kw):
    """The §9 rule under A's exits and under B's, side by side.

    The two are not pooled: B's result is a different exit rule, not more evidence for A's. The
    moves are read on A's numbers, because A is the approved rule the offset and the window belong
    to; B's run is published beside it so the difference is visible rather than assumed away.
    """
    a = decide(rows, filled_a, sessions_seen=sessions_seen, key="return_pct", **kw)
    b = decide(rows, filled_b, sessions_seen=sessions_seen, key="b_pct", **kw)
    return {"a": a, "b": b,
            "moves_source": "A's exits: A is the approved rule, and the levers are its entry "
                            "offset and entry window. B is published beside it, not pooled."}


def filled_pcts(trades):
    """The filled set's result per trade, in % of notional, net of costs (pnl is already net).

    D1 (the owner's decision of 15 December 2026, decision 34): one trade is one entry signal, so
    B's halves are one figure, the summed P&L over the signal's notional.
    """
    out = []
    for t in per_signal(trades):
        notional = float(t.get("entry") or 0) * float(t.get("shares") or 0)
        if notional:
            out.append(100.0 * float(t.get("pnl") or 0) / notional)
    return out


class Aggregate:
    """The missed rows and the filled set, built one session at a time as the run plays it.

    16 December 2026: the run used to keep every session's bars until the end so `aggregate` could
    price the missed rows in one pass. A session's bars are 25-45 MB, and on the box a shard of 314
    sessions grew by about 100 MB a minute until the kernel killed it 30 minutes in. Nothing in a
    session's missed rows reads another session (`build` takes that day's entries, bars and trades
    only), so pricing each session as it finishes and dropping its bars gives the same rows in the
    same order, and the run holds one session's bars at a time.
    """

    def __init__(self):
        self.rows, self.filled = [], []

    def add(self, result, day_bars):
        """One session, in day order: its rows priced on its own bars, then its filled trades."""
        day = str(getattr(result, "day", ""))
        self.rows.extend(build(getattr(result, "entries", []) or [], day_bars or {},
                               day=day, trades=getattr(result, "trades", []) or [],
                               flat_i=getattr(result, "flat_i", None)))
        self.filled.extend(filled_pcts(getattr(result, "trades", []) or []))


def aggregate(results, bars_by_day):
    """The missed rows for a whole run, and the filled set they are compared against.

    `results` are the replay's DayResults in day order. One pass: each day's entries are priced
    against that day's bars, and each cancelled entry is matched to the book's own next filled
    trade on the same session, so the slot trade's result is netted rather than assumed away. The
    run itself uses `Aggregate` session by session; this whole-run form is the same computation.
    """
    acc = Aggregate()
    for r in results:
        acc.add(r, bars_by_day.get(str(getattr(r, "day", ""))) or {})
    return acc.rows, acc.filled


A_BOOK = "V0"
B_BOOK = "B"


def report_block(rows, filled, sessions_seen, ambiguous=0, trades=None, a_book=A_BOOK, b_book=B_BOOK,
                 window_s=10.0):
    """The §9 numbers as the report prints them: A and B side by side, netted, with the counts.

    EA-21: one cancelled signal is a missed row in every book that tried it, so pooling the books
    counted each signal up to nine times, shrank the SE by about the square root of that, and met
    the 20-trade gate on two or three real signals. Given the run's trades, each rule is decided
    on one book's own rows against that same book's own filled trades: A's rule on V0, B's on B.
    Without them (older callers) the pooled reading stands and says so.
    """
    if trades is not None:
        rows_a = [r for r in rows if r.get("book") == a_book]
        rows_b = [r for r in rows if r.get("book") == b_book]
        filled_a = filled_pcts([t for t in trades if t.get("book") == a_book])
        filled_b = filled_pcts([t for t in trades if t.get("book") == b_book])
        # window_s: the lifetime the run's entries rested for (§9.3), so a window already at 20 s is
        # read as at its last step rather than offered the same move again
        a = decide(rows_a, filled_a, sessions_seen=sessions_seen, key="return_pct", window_s=window_s)
        b = decide(rows_b, filled_b, sessions_seen=sessions_seen, key="b_pct", window_s=window_s)
        d = {"a": a, "b": b,
             "moves_source": "A's exits: A is the approved rule, and the levers are its entry "
                             "offset and entry window. B is published beside it, not pooled."}
        d["filled_basis"] = ("one book per rule (EA-21): A's rule is decided on %s's missed rows "
                             "against %s's filled trades, B's on %s's against %s's; the other books' "
                             "copies of the same signals are not counted again"
                             % (a_book, a_book, b_book, b_book))
        d["rows_per_rule"] = {"a": len(rows_a), "b": len(rows_b)}
        d["rows_all_books"] = len(rows)
    else:
        d = decide_both(rows, filled, filled, sessions_seen=sessions_seen, window_s=window_s)
        d["filled_basis"] = ("pooled over every book (no trades were passed): each signal is "
                             "counted once per book that tried it")
    d["sessions_seen"] = sessions_seen
    d["rows"] = len(rows)
    d["ambiguous_rows"] = int(ambiguous)
    d["slot_matched"] = len([r for r in rows if r.get("slot_trade_pct") is not None])
    d["slot_mean_pct"] = (sum(r["slot_trade_pct"] for r in rows
                              if r.get("slot_trade_pct") is not None)
                          / d["slot_matched"]) if d["slot_matched"] else None
    d["rows_by_group"] = {g: len([r for r in rows if r.get("group") == g])
                          for g in ("ran", "returned")}
    return d
