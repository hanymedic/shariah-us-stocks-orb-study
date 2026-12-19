"""The replay report: every book in R beside dollars, the ambiguous-minute bound, both curves.

Three things in the header exist because a number without them is misleading:

1. Survivor bias: the universe is today's Sharia membership, so every historical figure is
   measured on names that survived to be in it (§11.3).
2. Which curve is the verdict: each replay day starts from 100,000 independently, so the daily
   stop, the mean and the standard error across days are valid. The compounded curve beside it is
   path-dependent over five years and inflates the most recent period; it is not the verdict.
3. The ambiguous-minute bound: the official result takes the stop first whenever one minute spans
   both levels. The target-first figure beside it only bounds the replay's bias toward loss.
"""
from .missed import MIN_SESSIONS as missed_min_sessions
from .missed import filled_any
from .missed import per_signal

import math

STOP_FIRST = "stop_first"
TARGET_FIRST = "target_first"


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _se(xs):
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return None
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(var / len(xs))


def _drawdown(curve):
    peak = None
    worst = 0.0
    for v in curve:
        peak = v if peak is None else max(peak, v)
        if peak:
            worst = min(worst, v / peak - 1.0)
    return worst


# §7's exit classes, in the order the spec lists them. Every one is printed for every book, with a
# zero where it did not happen: a class that is absent from the table cannot be told from a class
# that never fired.
EXIT_CLASSES = ["real target", "real stop", "breakeven runner", "B second-half exit",
                "15:50 time exit", "daily stop", "quote defect"]


# The specification in force. The report's section numbers are SPEC v06's (the checklist was written
# against it); from SPEC v11 the reporting requirements are in §11.9, and the header says so.
CURRENT_SPEC = "v15"


# §11.5, verbatim line by line, and where this report answers it. The checklist a reader checks the
# report against; docs/REPORT-CHECKLIST-2026-12-12.md carries the same list with the exact sentence.
_INDEX_115 = [
    ("The primary figure: every day starts from $100,000, and the strategy is judged on this figure",
     "Per book and per account: the after-cost return on the $100,000-per-day basis; Curves: independent final and independent %"),
    ("Beside it, the compounded curve: $100,000 on the first day, each later day trading the equity "
     "the previous day ended with",
     "Curves: compounded final and compounded %, from the second replay that starts every session at "
     "the equity the session before it ended with, so the book's own sizing, costs and slot limits "
     "decide the shares (A2B-52). Where that replay has not run the columns say 'not measured' rather "
     "than print a scaled estimate"),
    ("It shows where the money would have gone and the deepest drawdown on the way",
     "Curves: compounded max DD % and compounded max DD $, on the replayed account; Per book and per "
     "account: max DD %"),
    ("Beside both, R: per trade, per book", "Per book and per account: R mean and R total, with the SE; Books: R total and R mean"),
    ("The mean dollars at risk per trade", "Per book and per account: mean $ at risk"),
    ("The costs as their own line", "Costs: commission $, slippage $, total $ and $ per trade"),
    ("Per book and per account: return before and after costs",
     "Per book and per account: before costs % and after costs %"),
    ("trades, win rate, mean win and loss in R and in dollars",
     "Per book and per account: trades, win%, mean win $, mean loss $, mean win R, mean loss R"),
    ("max drawdown", "Per book and per account: max DD $ and max DD % (cumulative daily P&L on the "
     "$100,000-per-day basis) and compounded max DD %; Curves: independent and compounded max DD $"),
    ("the exit classes of §7", "Exit classes: every class per book, with its count and its result"),
    ("QQQ over the same days (full return, and return on the actual deployment)",
     "QQQ over the same sessions: full return, each book's mean deployment, and QQQ on that deployment"),
    ("Development window and holdout are reported separately, never pooled (§11.4)",
     "The Sessions and holdout block at the top: sessions replayed, sessions that could trade, the development window's last day and the sealed holdout's start"),
]


def exit_class(t):
    """The §7 class of one trade record."""
    kind = t.get("kind") or "unknown"
    if kind == "quote-defect":
        return "quote defect"
    if kind in ("stop", "floor", "breakeven runner") and t.get("breakeven"):
        return "breakeven runner"
    if kind == "breakeven runner":
        return "breakeven runner"
    if kind in ("b_runner_ema9", "b_runner_vwap"):
        return "B second-half exit"
    if kind == "target":
        return "real target"
    if kind in ("stop", "floor"):
        return "real stop"
    if kind == "time":
        return "15:50 time exit"
    if kind == "daily-stop":
        return "daily stop"
    return kind


FILL_SOURCES = ("open", "bid", "level", "target", "target_gap", "market")

# The live ledger names the fill in prose ("the bar's open (a gap through the level)"); the replay's
# books name it in short codes. One report reads both, so the prose is mapped to its group here
# rather than the two trees being forced into one spelling in a hurry.
_FILL_GROUP = {
    "the bar's open (a gap through the level)": "open",
    "the bid": "bid",
    "the level (no quote)": "level",
    "the target price": "target",
    "open": "open", "bid": "bid", "level": "level", "target": "target", "market": "market",
}


def fill_group(value):
    """The short group a fill source belongs to; an unknown value is kept as it is, never dropped."""
    return _FILL_GROUP.get(value, value)


def fill_source_rows(trades):
    """How every stop and target was priced, and what each group earned (§7 CL-15).

    "N stop exits, of which M filled at the open on a gap" is a fact about the tape; "gaps were
    handled" is not. The mean result of each group is here because a rule that touches a group with
    a different mean is not a detail - it moves the book's number.
    """
    groups = {}
    for t in trades or []:
        src = fill_group(t.get("fill_source"))
        kind = t.get("kind") or "?"
        if not src:
            continue
        key = ("stop" if kind in ("stop", "floor", "breakeven runner", "daily-stop", "time")
               else "target" if kind == "target" else None, src)
        if key[0] is None:
            continue
        groups.setdefault(key, []).append(t)
    rows = []
    for (group, src) in sorted(groups):
        ts = groups[(group, src)]
        rows.append({"group": group, "fill_source": src, "n": len(ts),
                     "pnl": round(sum(float(t.get("pnl") or 0.0) for t in ts), 2),
                     "mean_pnl": round(_mean([t.get("pnl") for t in ts]), 2) if ts else None,
                     "mean_r": round(_mean([t.get("r") for t in ts]), 4) if ts else None})
    return rows


def _no_quote_by(trades):
    """{"<exit>/<priced at>": {"n", "pnl"}} for the exits priced without a usable quote.

    The keys are the fill table's own (exit group and priced-at), so each part of the count can be
    found in that table; an exit the table does not group keeps its kind and source as they are.
    """
    out = {}
    for t in trades or []:
        kind = t.get("kind") or "?"
        group = ("stop" if kind in ("stop", "floor", "breakeven runner", "daily-stop", "time")
                 else "target" if kind == "target" else kind)
        key = "%s/%s" % (group, fill_group(t.get("fill_source")) or "unrecorded")
        row = out.setdefault(key, {"n": 0, "pnl": 0.0})
        row["n"] += 1
        row["pnl"] = round(row["pnl"] + float(t.get("pnl") or 0.0), 2)
    return out


def exit_class_rows(trades, book):
    """{class: {n, share_pct, pnl, mean_r, mean_pct}} for one book, every class present."""
    ts = [t for t in trades if t["book"] == book]
    rows = {c: {"n": 0, "pnl": 0.0, "mean_r": None, "mean_pct": None, "share_pct": 0.0,
                "reasons": {}} for c in EXIT_CLASSES}
    buckets = {c: [] for c in EXIT_CLASSES}
    for t in ts:
        c = exit_class(t)
        rows.setdefault(c, {"n": 0, "pnl": 0.0, "mean_r": None, "mean_pct": None, "share_pct": 0.0,
                            "reasons": {}})
        buckets.setdefault(c, []).append(t)
    for c, items in buckets.items():
        rows[c]["n"] = len(items)
        rows[c]["pnl"] = round(sum(float(t.get("pnl") or 0.0) for t in items), 2)
        rows[c]["mean_r"] = round(_mean([t.get("r") for t in items]), 4) if items else None
        rows[c]["mean_pct"] = (round(_mean([float(t.get("pnl") or 0.0) /
                                            float(t.get("risk") or 1.0) for t in items]), 4)
                               if items else None)
        rows[c]["share_pct"] = round(len(items) / len(ts) * 100.0, 2) if ts else 0.0
        if c == "B second-half exit":
            reasons = {}
            for t in items:
                r = t.get("kind") or "?"
                reasons[r] = reasons.get(r, 0) + 1
            rows[c]["reasons"] = reasons
    return rows


def _round_or_none(x, nd):
    return None if x is None else round(x, nd)


def book_summary(trades, entries, book, start=100000.0):
    ts = [t for t in trades if t["book"] == book]
    es = [e for e in entries if e["book"] == book]
    # MR1 (§7.2, §9.1): B's halves are two orders, so an entry whose second half alone filled holds a
    # position and is filled - the test M2 and N2 use. Its fill and how it met the market are the
    # order that filled: the first half's when it did, the second half's otherwise.
    filled = [e for e in es if filled_any(e)]

    def _order(e):
        if not e.get("filled") and (e.get("second_half") or {}).get("filled"):
            return e["second_half"]
        return e
    # D1 (the owner's decision of 15 December 2026, decision 34): one trade is one entry signal.
    # B's halves, booked as two records when they exit apart, are one trade here; the per-exit
    # records stay in `trades_list`, the exit classes and the fill sources.
    sig = per_signal(ts)
    # MR6 (§7.12): each quote_defect exit sits on its own line "and is not merged into the
    # averages". The totals below (trades, P&L, costs, R total) keep it; every per-trade average
    # is taken over the trades that are not quote-defect exits. D1: a signal with any quote-defect
    # exit is a quote-defect trade.
    avg = [t for t in sig if exit_class(t) != "quote defect"]
    wins = [t for t in avg if t["pnl"] > 0]
    losses = [t for t in avg if t["pnl"] < 0]
    below = [t for t in filled if t.get("below_33_33")]
    above = [t for t in filled if not t.get("below_33_33")]
    # before costs: the gross result, exit minus entry, with no commission and no slippage line.
    # after costs: the trade's pnl. The difference is the cost line §11.5 asks for.
    gross = sum(float(t.get("gross", t["pnl"])) for t in ts)
    comm = sum(float((t.get("costs") or {}).get("commission") or 0.0) for t in ts)
    slip = sum(float((t.get("costs") or {}).get("slippage") or 0.0) for t in ts)
    pnl = sum(float(t["pnl"]) for t in ts)
    return {
        "book": book,
        "trades": len(sig),
        "exit_records": len(ts),
        "wins": len(wins),
        "losses": len(losses),
        "quote_defect_excluded": len(sig) - len(avg),
        "trades_averaged": len(avg),
        "win_rate_pct": (len(wins) / len(avg) * 100.0) if avg else None,
        # WINALL: the same figures over every entry, the quote-defect trades included. In a window
        # where most exits are quote-defect flattens the averaged rate above reads far off the
        # book's result (the holdout of 17 December: V3 0.3% averaged, 26.6% over all entries).
        "wins_all": len([t for t in sig if t["pnl"] > 0]),
        "losses_all": len([t for t in sig if t["pnl"] < 0]),
        "win_rate_all_pct": (len([t for t in sig if t["pnl"] > 0]) / len(sig) * 100.0) if sig else None,
        "gross_win_all_usd": round(sum(t["pnl"] for t in sig if t["pnl"] > 0), 2),
        "gross_loss_all_usd": round(-sum(t["pnl"] for t in sig if t["pnl"] < 0), 2),
        "pnl": round(pnl, 2),
        "gross_pnl": round(gross, 2),
        "cost_commission": round(comm, 2),
        "cost_slippage": round(slip, 2),
        "cost_total": round(comm + slip, 2),
        "before_cost_pct": round(gross / start * 100.0, 3),
        "after_cost_pct": round(pnl / start * 100.0, 3),
        "mean_win_usd": round(_mean([t["pnl"] for t in wins]), 2) if wins else None,
        "mean_loss_usd": round(_mean([t["pnl"] for t in losses]), 2) if losses else None,
        "mean_win_r": round(_mean([t["r"] for t in wins]), 4) if wins else None,
        "mean_loss_r": round(_mean([t["r"] for t in losses]), 4) if losses else None,
        "r_total": round(sum(t["r"] for t in sig), 4),
        "r_mean": round(_mean([t["r"] for t in avg]), 4) if avg else None,
        "r_se": round(_se([t["r"] for t in avg]), 4) if len(avg) > 1 else None,
        "risk_mean": round(_mean([t["risk"] for t in avg]), 2) if avg else None,
        "pnl_mean": round(_mean([t["pnl"] for t in avg]), 2) if avg else None,
        "ambiguous": len([t for t in sig if t.get("ambiguous")]),
        # MR7: the line is about broker legs (stops, floors, targets); an engine exit that met a
        # defective quote is a quote_defect exit and is counted on its own line (§7.12)
        "no_quote_priced": len([t for t in ts if t.get("priced_without_quote")
                                and exit_class(t) != "quote defect"]),
        "no_quote_priced_pnl": round(sum(float(t.get("pnl") or 0.0) for t in ts
                                         if t.get("priced_without_quote")
                                         and exit_class(t) != "quote defect"), 2),
        # the same exits as no_quote_priced, split by how each was priced, so the sentence can say
        # what the count holds: the stops and floors filled at the level are the "level" rows of the
        # fill table, but a target or a gap-open stop in a minute whose quote was defective is
        # counted here too and sits in the "target" and "open" rows (the smoke run of 16 December:
        # 66 here against 46 level rows)
        "no_quote_priced_by": _no_quote_by([t for t in ts if t.get("priced_without_quote")
                                            and exit_class(t) != "quote defect"]),
        "exits": exit_class_rows(trades, book),
        "fill_sources": fill_source_rows([t for t in trades if t["book"] == book]),
        "attempts": len(es),
        "filled": len(filled),
        # EA-20: how each order met the market - on the quote standing when the broker had it, after
        # waiting for a new quote, or cancelled at the end of its lifetime - and what it paid over
        # the decision ask. These are the counts the arrival delay moves.
        "fills_on_arrival": len([e for e in es if _order(e).get("fill_how") == "on_arrival"]),
        "fills_waited": len([e for e in es if _order(e).get("fill_how") == "waited"]),
        "cancelled": len([e for e in es if _order(e).get("fill_how") == "cancelled"]),
        "fill_over_decision_cents_mean": _round_or_none(_mean(
            [(float(_order(e)["fill_price"]) - float(e["ask"])) * 100.0 for e in filled
             if e.get("ask") and _order(e).get("fill_price") is not None]), 4),
        "fill_rate_pct": (len(filled) / len(es) * 100.0) if es else None,
        "offset_cents_mean": round(_mean([e["offset_cents"] for e in filled]), 4) if filled else None,
        "offset_bps_mean": round(_mean([e["offset_bps"] for e in filled]), 4) if filled else None,
        "offset_over_r_mean": round(_mean([t["offset_over_r"] for t in sig]), 5) if sig else None,
        "below_33_33": len(below),
        "below_33_33_share_pct": (len(below) / len(filled) * 100.0) if filled else None,
        "below_33_33_bps": round(_mean([e["offset_bps"] for e in below]), 4) if below else None,
        "above_33_33_bps": round(_mean([e["offset_bps"] for e in above]), 4) if above else None,
        "trades_list": ts,
    }


def _drawdown_detail(curve):
    """(deepest drawdown as a fraction, in dollars, the peak value, the trough value)."""
    peak = None
    worst = 0.0
    worst_usd = 0.0
    at_peak = at_trough = None
    for v in curve:
        peak = v if peak is None else max(peak, v)
        if peak:
            dd = v / peak - 1.0
            if dd < worst:
                worst, worst_usd, at_peak, at_trough = dd, v - peak, peak, v
    return worst, worst_usd, at_peak, at_trough


def _cumulative_drawdown(days, pnls):
    """MR12: the deepest fall of the cumulative daily P&L from its running peak, in dollars.

    The $100,000-per-day series has no account balance to fall: every session starts afresh. Its
    drawdown is measured on the running total of the sessions' P&L, which starts at 0 before the
    first session, so a loss on the first session falls from the start. Returns (dollars, peak day,
    trough day); the peak day is None when the peak is the start.
    """
    total = peak = 0.0
    peak_day = None
    worst, at_peak, at_trough = 0.0, None, None
    for d, v in zip(days, pnls):
        total += v
        if total > peak:
            peak, peak_day = total, d
        if total - peak < worst:
            worst, at_peak, at_trough = total - peak, peak_day, d
    return worst, at_peak, at_trough


def daily_curves(trades, books, start=100000.0, sessions=None, compound=None, first_tradable=None):
    """Both curves per book, over every session the replay ran.

    Independent days: each day starts from `start`, so the mean, the SE and the 1-SE tests of §9 are
    valid and the strategy is judged on this. Compounded: the whole account carried forward, which
    is path-dependent and weights the last year most.

    A2B-52. The compounded columns come from `compound` - the second pass in `compound.py`, which
    replayed every session at the equity the session before it ended with, so the book's own sizing,
    costs and slot limits decided the shares. Without that pass the compounded columns are NOT
    measured: this function has no number to put in them, because the number cannot be recovered from
    `trades`. `trades` holds the shares a fixed 100,000 bought; the account that trades the previous
    day's ending equity bought different ones, and would have been refused entries this one took.

    The proportionality estimate that used to be printed as the compounded curve is kept, named
    `scaled_on_start_*`: it is a useful comparison (it is what the scaled figure would have said) and
    it is what the two are checked against, but it is not the account §11.5 asks for and it is never
    printed in the compounded columns.

    Every session is a point on the curve, including the sessions that traded nothing. A curve with
    only the trading days in it understates drawdown: a flat day between two losses is a step the
    path really took.
    """
    compound = compound or {}
    compound_books = (compound.get("books") or {})
    out = {}
    all_days = [str(d) for d in sessions] if sessions else None
    # D4 (the owner's decision of 15 December 2026, decision 34): the per-session statistics start at
    # the first tradable day. The sessions before it cannot trade by construction (the ranking needs
    # its prior sessions), so as zeros they shrink the mean and the SE together. They stay on the
    # curve, in the totals and in the drawdown path; only the mean, SE, t, worst and best day leave
    # them out. With no first tradable day known, every session counts and the report says so.
    first = str(first_tradable) if first_tradable else None
    for book in books:
        by_day = {}
        for t in trades:
            if t["book"] != book:
                continue
            by_day[t.get("day")] = by_day.get(t.get("day"), 0.0) + t["pnl"]
        days = list(all_days) if all_days is not None else sorted(by_day)
        rets = [by_day.get(d, 0.0) / start for d in days]
        # L25: ONE population for one statistic. The curve is every session, so the mean, the standard
        # error, the t and the worst day are computed over every session too - a day that traded nothing
        # is a zero, not an absence. Computed over the trading days only, a book that trades 300 of 1,250
        # sessions printed a day mean about four times the true per-session mean, with the SE and the t
        # following it, in the table a reader quotes. The trading-day figures stay, labelled, because a
        # reader may want to know what a day that trades looks like.
        per_session_all = [by_day.get(d, 0.0) for d in days]
        stat_days = [d for d in days if first is None or d >= first]
        per_session = [by_day.get(d, 0.0) for d in stat_days]
        traded = list(by_day.values())
        scaled = [start]
        for r in rets:
            scaled.append(scaled[-1] * (1 + r))
        s_dd, s_dd_usd, s_peak, s_trough = _drawdown_detail(scaled)
        i_dd_usd, i_peak_day, i_trough_day = _cumulative_drawdown(days, per_session_all)
        out[book] = {
            "days": len(days),
            "days_traded": len(by_day),
            # the label follows the data: without a session list the curve holds trading days only, and
            # a row that says "all sessions" over them would be the same mistake in a different place
            "population": (("sessions from the first tradable day %s" % first) if first and all_days is not None
                           else ("all sessions" if all_days is not None else "trading sessions")),
            "statistics_days": len(per_session),
            "warmup_excluded": (len(days) - len(stat_days)) if first else None,
            "first_tradable_day": first,
            "day_pnl_mean": round(_mean(per_session), 2) if per_session else None,
            "day_pnl_se": round(_se(per_session), 2) if len(per_session) > 1 else None,
            "t_stat": (round(_mean(per_session) / _se(per_session), 3)
                       if len(per_session) > 1 and _se(per_session) else None),
            "worst_day": round(min(per_session), 2) if per_session else None,
            "best_day": round(max(per_session), 2) if per_session else None,
            "traded_population": "trading sessions",
            "traded_day_pnl_mean": round(_mean(traded), 2) if traded else None,
            "traded_day_pnl_se": round(_se(traded), 2) if len(traded) > 1 else None,
            "traded_t_stat": (round(_mean(traded) / _se(traded), 3)
                              if len(traded) > 1 and _se(traded) else None),
            "traded_worst_day": round(min(traded), 2) if traded else None,
            "traded_best_day": round(max(traded), 2) if traded else None,
            "days_stopped": None,   # filled in by build() from the day's decisions
            # A2B-52: the proportionality estimate, kept and named. It scales each session's return on
            # the starting capital and keeps the shares the independent run chose, so it is not
            # §11.5's account: whole shares and per-trade costs break the scaling's assumption. It is
            # printed only as the comparison the replayed curve is checked against.
            "scaled_on_start_basis": ("each session's return scaled on the starting capital; the "
                                      "shares are the independent run's (A2B-52)"),
            "scaled_on_start_final": round(scaled[-1], 2),
            "scaled_on_start_return_pct": round((scaled[-1] / start - 1) * 100.0, 3),
            "scaled_on_start_max_drawdown_pct": round(s_dd * 100.0, 3),
            "scaled_on_start_max_drawdown_usd": round(s_dd_usd, 2),
            "independent_final": round(start + sum(by_day.values()), 2),
            "independent_return_pct": round(sum(by_day.values()) / start * 100.0, 3),
            # MR12 (§11.9, max drawdown per book and per account, on the primary figure): the fall
            # of the cumulative daily P&L from its peak, in dollars and as a share of the start
            # capital. The spec gives no formula for this series; this is the choice made.
            "independent_max_drawdown_usd": round(i_dd_usd, 2),
            "independent_max_drawdown_pct": round(i_dd_usd / start * 100.0, 3),
            "independent_dd_peak_day": i_peak_day,
            "independent_dd_trough_day": i_trough_day,
        }
        # the compounded account, when this run replayed it. The equity path is the account's own
        # balance at the end of every session, so the drawdown is the drawdown the account took.
        path = (compound_books.get(book) or {}).get("equity")
        if path and len(path) == len(days) + 1:
            path = [float(v) for v in path]
            dd, dd_usd, peak, trough = _drawdown_detail(path)
            # MR12: a part of the run cut at the holdout boundary starts from the equity the session
            # before it ended with, so its return and its proportionality estimate start there too
            base = path[0] or start
            out[book].update({
                "compounded_resized": True,
                "compounded_source": "replay",
                "compounded_basis": compound.get("basis") or None,
                "compounded_start": round(path[0], 2),
                "compounded_final": round(path[-1], 2),
                "compounded_return_pct": round((path[-1] / base - 1) * 100.0, 3),
                "compounded_max_drawdown_pct": round(dd * 100.0, 3),
                "compounded_max_drawdown_usd": round(dd_usd, 2),
                "compounded_dd_peak": round(peak, 2) if peak is not None else None,
                "compounded_dd_trough": round(trough, 2) if trough is not None else None,
                "compounded_sessions": len(path) - 1,
                # the sanity number: how far the replayed account ends from the proportionality
                # estimate. Two independent measurements of the same trades; a wide gap is the
                # whole-share and cost rounding doing real work, an absurd one is a broken pass.
                "resize_gap_pct": round((path[-1] / base - scaled[-1] / start) * 100.0, 3),
                "resize_gap_usd": round(path[-1] - scaled[-1] * base / start, 2),
            })
        else:
            # no pass, no number. A compounded figure that is not the account would be worse than a
            # blank: the report's whole purpose is that a reader can trust what a column says.
            out[book].update({
                "compounded_resized": None,
                "compounded_source": None,
                "compounded_status": ("not measured" if not compound else
                                      "not measured: the pass has no path for this book"),
                "compounded_basis": None,
                "compounded_start": None,
                "compounded_final": None,
                "compounded_return_pct": None,
                "compounded_max_drawdown_pct": None,
                "compounded_max_drawdown_usd": None,
                "compounded_dd_peak": None,
                "compounded_dd_trough": None,
                "compounded_sessions": None,
                "resize_gap_pct": None,
                "resize_gap_usd": None,
            })
    return out


def by_year(results, trades, books, start=100000.0):
    """Each calendar year, per book: sessions, pnl, return %, R and trade count.

    Independent-day basis: every session starts from `start`, so a year's return is that year's
    total P&L over the starting capital. It cannot disagree with the daily figures because it is
    their sum.
    """
    sessions = {}
    for r in results:
        d = str(getattr(r, "day", None))
        if len(d) >= 4 and d[:4].isdigit():
            sessions.setdefault(d[:4], set()).add(d)
    years = sorted(sessions)
    out = {b: {y: {"sessions": len(sessions[y]), "pnl": 0.0, "trades": 0, "wins": 0, "r": 0.0}
               for y in years} for b in books}
    # D1: the year's trade count, wins and R are per entry signal; its P&L is the same sum
    for t in per_signal(trades):
        d = str(t.get("day"))
        y = d[:4]
        if y not in out.get(t["book"], {}):
            continue
        row = out[t["book"]][y]
        row["pnl"] += float(t.get("pnl") or 0.0)
        row["trades"] += 1
        row["wins"] += 1 if float(t.get("pnl") or 0.0) > 0 else 0
        row["r"] += float(t.get("r") or 0.0)
    for b in books:
        for y, row in out[b].items():
            row["pnl"] = round(row["pnl"], 2)
            row["pct"] = round(row["pnl"] / start * 100.0, 3)
            row["r"] = round(row["r"], 3)
    return {"years": years, "by_book": out}


# D3 (the owner's decision of 15 December 2026, decision 34): two results are told apart by a paired
# test on their per-session difference, tie when |t| < 1.96.
PAIRED_T = 1.96


def _session_pnl(trades, book, days):
    """The book's P&L per session, in the order of `days`; a session with no trade is a zero."""
    by_day = {}
    for t in trades:
        if t["book"] == book:
            by_day[str(t.get("day"))] = by_day.get(str(t.get("day")), 0.0) + float(t.get("pnl") or 0.0)
    return [by_day.get(str(d), 0.0) for d in days]


def paired(a, b, days, population=None):
    """D3: the paired test of a minus b on their per-session difference.

    `a` and `b` are each one P&L per session of `days`. The total difference is over every session.
    The mean, the SE of the mean (sd / sqrt(n)), t = mean / SE and the 95% band (mean +- 1.96 SE, and
    the same band on the total, n x that) are over `population`, the sessions the per-session
    statistics count (every session when None). The two are tied when |t| < 1.96. A difference that
    is the same in every session has no spread: it is tied when it is zero and separated otherwise.
    """
    diff = [x - y for x, y in zip(a, b)]
    pop = set(str(d) for d in population) if population is not None else None
    xs = [v for d, v in zip(days, diff) if pop is None or str(d) in pop]
    n = len(xs)
    m = _mean(xs) if xs else None
    se = _se(xs) if n > 1 else None
    out = {"total_diff": round(sum(diff), 2), "sessions": n,
           "mean_diff": round(m, 4) if m is not None else None,
           "se_mean_diff": round(se, 4) if se is not None else None,
           "t": None, "band_mean": None, "band_total": None, "tied": True}
    if se is None:
        out["why"] = "fewer than two sessions: no paired test, no winner"
        return out
    out["band_mean"] = (round(m - PAIRED_T * se, 4), round(m + PAIRED_T * se, 4))
    out["band_total"] = (round(n * (m - PAIRED_T * se), 2), round(n * (m + PAIRED_T * se), 2))
    if se == 0:
        out["tied"] = (m == 0)
        out["why"] = ("the same result in every session" if m == 0 else
                      "the same difference in every session")
        return out
    t = m / se
    out["t"] = round(t, 3)
    out["tied"] = abs(t) < PAIRED_T
    out["why"] = "|t| %s 1.96" % ("<" if out["tied"] else ">=")
    return out


def ranking(results, trades, books, start=100000.0, population=None):
    """The books by cumulative return, each tested against the book above it.

    D3 (the owner's decision of 15 December 2026, decision 34): the books trade the same signals, so
    their session results move together and a test of whether their own 95% bands overlap is weak. Each
    adjacent pair is compared by the paired test on the per-session difference (`paired`), and the two
    are tied when |t| < 1.96. The leader is named only when it is separated from the book below it.
    Each book's own band (the SE of its total) is still printed beside it, as a description.
    `population` is the sessions the per-session statistics count (every session when None).
    """
    days = [str(getattr(r, "day", None)) for r in results]
    pop = set(str(d) for d in population) if population is not None else None
    series = {}
    rows = []
    for b in books:
        vals_all = _session_pnl(trades, b, days)
        series[b] = vals_all
        vals = [v for d, v in zip(days, vals_all) if pop is None or d in pop]
        total = sum(vals_all)
        se_day = _se(vals)
        n = len(vals)
        # MR3: the SE of a sum of n session results is sd x sqrt(n) = n x (the SE of their mean);
        # se_day x sqrt(n) is sd alone, a band sqrt(n) times too narrow
        se_total = (se_day * n) if (se_day is not None and n) else None
        rows.append({"book": b, "pnl": round(total, 2), "pct": round(total / start * 100.0, 3),
                     "days": len(vals_all), "population_days": n,
                     "se_day": round(se_day, 2) if se_day is not None else None,
                     "se_total": round(se_total, 2) if se_total is not None else None,
                     "band": (round(total - 1.96 * se_total, 2), round(total + 1.96 * se_total, 2))
                     if se_total is not None else None})
    rows.sort(key=lambda r: -r["pct"])
    for k in range(1, len(rows)):
        above, row = rows[k - 1], rows[k]
        row["vs_above"] = dict(paired(series[above["book"]], series[row["book"]], days, population),
                               above=above["book"])
    verdict = None
    if rows:
        leader = rows[0]
        if len(rows) > 1:
            pt = rows[1]["vs_above"]
            tied = [rows[1]["book"]] if pt["tied"] else []
            verdict = {"leader": leader["book"], "tied_with": tied, "separated": not tied,
                       "test": "paired",
                       "why": ("paired test against %s: mean difference %s a session, SE %s, t %s (%s)"
                               % (rows[1]["book"], _fmt(pt["mean_diff"]), _fmt(pt["se_mean_diff"]),
                                  _fmt(pt["t"], 2), pt["why"]))}
    return {"rows": rows, "verdict": verdict, "test": "paired", "threshold_t": PAIRED_T}


def compare_with(results, trades, names, base, population=None):
    """D3: each name against `base` by the paired test (§8.1: the real accounts against V0 only)."""
    days = [str(getattr(r, "day", None)) for r in results]
    b = _session_pnl(trades, base, days)
    return {n: dict(paired(_session_pnl(trades, n, days), b, days, population), base=base)
            for n in names}


def _account_names(meta, present):
    """Which trade names are accounts (§7's A and B) rather than declared books.

    The CLI declares them; a doc built without that declaration has no accounts, so a book study
    stays a book study.
    """
    declared = meta.get("account_names") or []
    return [n for n in declared if n in present]


def qqq_block(meta, books, start=100000.0):
    """QQQ over the same sessions: the full return, and the return on what was actually deployed.

    Full return is buy-and-hold from the first session's open to the last session's close, overnight
    gaps included (§11.9): the figure is the last close over the first open.

    D2 (the owner's decision of 15 December 2026, decision 34): QQQ on the actual deployment is each
    session's OPEN-TO-CLOSE move times the share of the account that book had at market that session,
    and the sessions are SUMMED on the $100,000-a-day basis, the basis of the books' primary figure.
    The books are flat overnight, so the overnight gap is not a move they could have taken, and every
    session starts from the same capital, so the sessions add rather than compound. It used to apply
    the close-to-close move (gap included) and compound the sessions. A run that kept no session
    opens has no open-to-close move, and the figure is left blank rather than estimated from the
    close-to-close series.
    """
    rets = meta.get("qqq_daily_returns") or {}
    session = meta.get("qqq_session_returns")
    if session is None and meta.get("qqq_closes"):
        opens, closes = meta.get("qqq_opens") or {}, meta["qqq_closes"]
        session = {d: float(closes[d]) / float(opens[d]) - 1.0 for d in closes if opens.get(d)}
    session = session or {}
    if not rets and not session:
        return None
    days = sorted(rets) or sorted(session)
    first_open, last_close = meta.get("qqq_first_open"), meta.get("qqq_last_close")
    if first_open and last_close:
        # the two prices the label names: the first session's open and the last session's close
        full = float(last_close) / float(first_open)
    else:
        full = 1.0
        for d in sorted(rets):
            full *= 1.0 + float(rets[d])
    dep = meta.get("deployment") or {}
    s_days = sorted(session)
    out = {"days": len(days), "full_return_pct": round((full - 1.0) * 100.0, 3),
           "deployed_basis": ("each session's open-to-close move times the book's mean share at "
                              "market that session, summed over the sessions on the $%s-a-day basis"
                              % format(int(start), ",")),
           "deployed_sessions": len(s_days),
           "deployed_status": None if s_days else
               "not measured: the run kept no session opens, so no open-to-close move",
           "per_book": {}}
    for b in books:
        d_dep = dep.get(b) or {}
        vals = [float(v) for v in d_dep.values()]
        mean_dep = (sum(vals) / len(vals)) if vals else 0.0
        total = 0.0
        for d in s_days:
            frac = d_dep.get(str(d))
            if frac is None:
                frac = mean_dep
            total += float(session[d]) * float(frac)
        out["per_book"][b] = {
            "mean_deployment_pct": round(mean_dep * 100.0, 2),
            "deployed_return_pct": round(total * 100.0, 3) if s_days else None,
            "deployed_return_usd": round(total * start, 2) if s_days else None,
        }
    return out


def window_block(meta, results):
    """The warm-up and the two windows, stated as counts a reader can check.

    The first sessions of the replay cannot trade: the ranking and condition 5 both need 20 prior
    sessions, so the development period starts at session 21. A report that says "five years" without
    saying that reads as twenty sessions longer than the evidence.
    """
    lookback = engine_lookback()
    sessions = len(results)
    first_tradable = meta.get("first_tradable_day")
    warmup = meta.get("warmup_sessions")
    if warmup is None and first_tradable is not None:
        warmup = sum(1 for r in results if str(getattr(r, "day", None)) < str(first_tradable))
    tradable_sessions = meta.get("tradable_sessions")
    if tradable_sessions is None:
        tradable_sessions = sum(1 for r in results if getattr(r, "tradable_count", None))
    traded = sum(1 for r in results if getattr(r, "trades", None))
    out = {"sessions_replayed": sessions, "sessions_that_could_trade": tradable_sessions,
           "sessions_with_a_trade": traded,
           "warmup_sessions": warmup, "lookback": lookback, "first_tradable_day": first_tradable}
    holdout_start = meta.get("holdout_start")
    if holdout_start:
        out["development_last_day"] = meta.get("development_last_day") or meta.get("last_day")
        out["holdout_start"] = holdout_start
        out["holdout_sessions_held_back"] = meta.get("holdout_sessions_held_back")
        # H-1: whether the holdout is still closed is the seal's own record, not the presence of a
        # boundary. After an authorized unseal the holdout is replayed and reported apart.
        seal = meta.get("seal") or {}
        out["holdout_sealed"] = not bool(seal.get("unsealed"))
        out["report_part"] = meta.get("report_part")
        out["other_part_sessions"] = meta.get("other_part_sessions")
        if meta.get("report_part") == "holdout":
            out.pop("development_last_day", None)
            out["holdout_last_day"] = meta.get("holdout_last_day") or meta.get("last_day")
    return out


def build(results, bound_results=None, meta=None, compound=None):
    """results: DayResult list (stop first, official). bound_results: the same days, target first.

    compound: the block `compound.CompoundRun.block()` returns for the second replay, when this run
    made one. It is the only source of the compounded columns (A2B-52); a block that replayed a
    different set of sessions is refused here rather than quietly shifted against this one.
    """
    meta = dict(meta or {})
    present = sorted({t["book"] for r in results for t in r.trades} |
                     {e["book"] for r in results for e in r.entries})
    accounts = _account_names(meta, present)
    books = [b for b in present if b not in accounts]
    all_names = books + accounts
    trades = [dict(t, day=getattr(r, "day", None)) for r in results for t in r.trades]
    entries = [dict(e, day=getattr(r, "day", None)) for r in results for e in r.entries]
    sessions = [str(getattr(r, "day", None)) for r in results]
    ambiguous = sum(r.ambiguous for r in results)
    no_bid = sum(getattr(r, "no_bid_exits", 0) for r in results)
    # A2B-49: the exits the tape could not price at all. Refusing to invent a price is only honest if the
    # count is visible, so it is summed here, carried per day, and printed with the share of exits it is.
    unresolved = sum(getattr(r, "unresolved_exits", 0) for r in results)
    unresolved_by_day = {str(getattr(r, "day", None)): int(getattr(r, "unresolved_exits", 0))
                         for r in results if getattr(r, "unresolved_exits", 0)}
    # and the other half of the same question: priced from a bar at an EARLIER minute than its own, because
    # the tape had no quote for that minute. Two different facts, printed apart.
    earlier = sum(getattr(r, "priced_from_earlier_minute", 0) for r in results)
    earlier_by_day = {str(getattr(r, "day", None)): int(getattr(r, "priced_from_earlier_minute", 0))
                      for r in results if getattr(r, "priced_from_earlier_minute", 0)}
    summaries = {b: book_summary(trades, entries, b) for b in all_names}
    # the compounded account: used only when it replayed exactly these sessions, in this order. A
    # pass over a different day list would put one day's equity beside another day's P&L, which is
    # the same class of mistake as the scaling it replaces, only harder to see.
    compound_days = [str(d) for d in (compound or {}).get("days") or []]
    if compound and compound.get("error"):
        compound = {"basis": None, "books": {}, "error": compound["error"]}
    elif compound and compound_days != sorted(sessions):
        compound = {"basis": None, "books": {},
                    "error": ("the compounded pass replayed %d session(s) and this run replayed %d; "
                              "their day lists differ, so the pass is not used"
                              % (len(compound_days), len(sessions)))}
    # D4: the per-session statistics, and the paired tests below, count the sessions from the first
    # tradable day on; the totals, the curve and the drawdown still run over every session
    first_tradable = meta.get("first_tradable_day")
    population = ([d for d in sessions if d >= str(first_tradable)] if first_tradable else None)
    curves = daily_curves(trades, all_names, sessions=sessions, compound=compound,
                          first_tradable=first_tradable)
    stopped = {}
    for r in results:
        for d in getattr(r, "decisions", []):
            if d.get("kind") == "daily_stop":
                stopped.setdefault(d.get("book"), set()).add(getattr(r, "day", None))
    for b in all_names:
        curves[b]["days_stopped"] = len(stopped.get(b, ()))

    bound = {}
    if bound_results is not None:
        bound_trades = [dict(t, day=getattr(r, "day", None)) for r in bound_results
                        for t in r.trades]
        bound_signals = per_signal(bound_trades)       # D1: the same unit as the official figures
        for b in all_names:
            bound[b] = {
                "trades": len([t for t in bound_signals if t["book"] == b]),
                "pnl": round(sum(t["pnl"] for t in bound_trades if t["book"] == b), 2),
                "r_total": round(sum(t["r"] for t in bound_signals if t["book"] == b), 4),
            }
    official = {b: {"trades": summaries[b]["trades"], "pnl": summaries[b]["pnl"],
                    "r_total": summaries[b]["r_total"]} for b in all_names}
    gaps = {b: (round(bound[b]["pnl"] - official[b]["pnl"], 2) if b in bound else None)
            for b in all_names}
    # per book, because a sum across eight books is not a portfolio and must never be printed as one
    amb_by_book = {}
    signals = per_signal(trades)                     # D1: counted per entry signal
    for b in all_names:
        amb = [t for t in signals if t["book"] == b and t.get("ambiguous")]
        amb_by_book[b] = {
            "trades": len(amb),
            "book_trades": summaries[b]["trades"],
            "share_of_trades_pct": (len(amb) / summaries[b]["trades"] * 100.0
                                    if summaries[b]["trades"] else None),
            "official_pnl": round(sum(float(t["pnl"]) for t in trades if t["book"] == b), 2),
            "target_first_pnl": bound[b]["pnl"] if b in bound else None,
            "gap_pnl": gaps.get(b),
        }

    yearly = by_year(results, trades, all_names)
    # D3: the ranking is of the books; the accounts A and B are compared with V0 only (§8.1), each
    # by the same paired test, and V5 against V0 is its own line (§9.3)
    rank = ranking(results, trades, books, population=population)
    if "V0" in books:
        accounts_vs_v0 = {"base": "V0",
                          "rows": compare_with(results, trades, accounts, "V0", population)}
    elif accounts:
        accounts_vs_v0 = {"base": "V0", "rows": {},
                          "status": "V0 is not in this run, so the accounts are not compared"}
    else:
        accounts_vs_v0 = {"base": "V0", "rows": {}}
    if "V0" in books and "V5" in books:
        v5_v0 = dict(compare_with(results, trades, ["V5"], "V0", population)["V5"], book="V5")
    else:
        v5_v0 = {"book": "V5", "base": "V0",
                 "status": "V5 and V0 are not both in this run, so there is no V5 - V0 line"}
    flatten_times = {}
    for t in trades:
        k = t.get("flatten_at")
        if k:
            flatten_times[k] = flatten_times.get(k, 0) + 1
    halts = 0
    for r in results:
        halts += len([d for d in getattr(r, "decisions", []) if d.get("kind") == "halt"])
    return {
        "meta": meta,
        "years": yearly,
        "ranking": rank,
        "accounts_vs_v0": accounts_vs_v0,
        "v5_minus_v0": v5_v0,
        "days": len(results),
        "sessions": sessions,
        "books": books,
        "accounts": accounts,
        "all_names": all_names,
        "ambiguous": {
            "trades": ambiguous,
            "share_of_trades_pct": (ambiguous / len(trades) * 100.0) if trades else None,
            "official_policy": STOP_FIRST,
            "official_pnl": round(sum(t["pnl"] for t in trades), 2),
            "target_first_pnl": round(sum(v["pnl"] for v in bound.values()), 2) if bound else None,
            "gap_pnl": round(sum(gaps[b] for b in gaps if gaps[b] is not None), 2) if bound else None,
            "per_book": gaps,
            "by_book": amb_by_book,
        },
        "books_summary": summaries,
        "no_bid_exits": no_bid,
        "unresolved_exits": {"total": unresolved, "by_day": unresolved_by_day,
                             "share_of_exits_pct": (unresolved / (len(trades) + unresolved) * 100.0)
                             if (len(trades) + unresolved) else None},
        "priced_from_earlier_minute": {"total": earlier, "by_day": earlier_by_day,
                                       "share_of_exits_pct": (earlier / (len(trades) + unresolved) * 100.0)
                                       if (len(trades) + unresolved) else None},
        "curves": curves,
        "compound": {
            "source": (compound or {}).get("source"),
            "basis": (compound or {}).get("basis"),
            "sessions": len(compound_days) or None,
            "measured": bool(compound and not compound.get("error")),
            "error": (compound or {}).get("error"),
        },
        "qqq": qqq_block(meta, all_names),
        "window": window_block(meta, results),
        "halts": halts,
        "flatten_times": flatten_times,
        "synthetic": bool(meta.get("synthetic")) or any(getattr(r, "synthetic_path", False)
                                                         for r in results),
        # R4: "typical" means the store carried no vw at all and the VWAP fell back to (h+l+c)/3,
        # which is not what the live engine computes. The header says so rather than leaving it implied.
        "vwap_source": sorted({getattr(r, "vwap_source", None) for r in results} - {None}),
    }


def _fmt(x, nd=2):
    if x is None:
        return "-"
    if isinstance(x, float):
        return ("%." + str(nd) + "f") % x
    return str(x)


def engine_lookback():
    from .engine import LOOKBACK_SESSIONS
    return LOOKBACK_SESSIONS


def _pct(v):
    return "n/a" if v is None else "%.3f" % float(v)


def _trees_and_seal(meta):
    """The provenance line: which tree ran, which rules are sealed, where the holdout starts.

    A report is only comparable to another one when a reader can see both trees' commits: the live
    engine and this replay are separate trees, and a figure from one is not a figure from the other
    unless they are named. Anything not recorded says so rather than being left out, because an
    absent field reads as "not applicable" when it usually means "not captured".
    """
    trees = meta.get("trees") or {}
    rep, live = trees.get("replay") or {}, trees.get("live") or {}

    def _one(t):
        if not t.get("commit"):
            return "not recorded"
        if t.get("source") == "DEPLOYED":
            # git could not read the tree; the deploy record named the commit, and nobody counted
            # what differs from it
            return ("%s (from DEPLOYED, the deploy record; uncommitted changes not checked)"
                    % t["commit"][:12])
        return "%s%s" % (t["commit"][:12],
                         "" if not t.get("dirty") else " (%d uncommitted change(s))"
                         % int(t.get("dirty") or 0))
    seal = meta.get("seal") or {}
    boundary = seal.get("holdout_start") or meta.get("holdout_start")
    return ("**Trees:** replay tree %s; live tree %s. **Seal:** frozen rules sha256 %s; holdout "
            "from %s. **Checklist:** this report is checked line by line against "
            "docs/REPORT-CHECKLIST-2026-12-12.md, written for SPEC v06 §11.5; in SPEC %s, the "
            "current specification, the same requirements are §11.9, and the section numbers this "
            "report cites are SPEC v06's."
            % (_one(rep), _one(live),
               (seal.get("rules_sha256") or "no seal recorded")[:16],
               boundary or "no boundary declared", CURRENT_SPEC))


def _no_quote_sentence(doc, names):
    """The line on stops and targets priced without a usable quote, with what its count holds."""
    nq = sum(doc["books_summary"][b]["no_quote_priced"] for b in names)
    nq_usd = sum(doc["books_summary"][b]["no_quote_priced_pnl"] for b in names)
    parts = {}
    for b in names:
        for key, row in (doc["books_summary"][b].get("no_quote_priced_by") or {}).items():
            agg = parts.setdefault(key, {"n": 0, "pnl": 0.0})
            agg["n"] += row["n"]
            agg["pnl"] += row["pnl"]
    words = {"stop/level": "stops and floors filled at the level (the \"level\" rows above)",
             "stop/open": "stops and floors filled at the bar's open on a gap, in a minute whose "
                          "quote was defective (inside the \"open\" rows)",
             "target/target": "targets filled at their own level in a minute whose quote was "
                              "defective (inside the \"target\" rows)",
             "target/target_gap": "targets filled at the open on a gap in a minute whose quote was "
                                  "defective (inside the \"target_gap\" rows)"}
    split = "; ".join("%d %s, %s" % (parts[k]["n"], words.get(k, "exits recorded as %s" % k),
                                       _fmt(parts[k]["pnl"]))
                      for k in sorted(parts, key=lambda k: (k not in words, k)))
    return ("**Stops and targets priced without a usable quote (an assumption, not a measurement): "
             "%d, their result %s.**%s A leg at the broker needs no quote: it triggers on a trade "
             "print and fills at the level, or at the open on a gap, never at a last valid bid that "
             "can sit above the stop (§7). They stay in their own class because the broker's leg did "
             "the work; the count and the result are here so the assumption is measured rather than "
             "buried. The engine's own exits that met a defective quote are not in this count: they "
             "are the quote-defect class." % (nq, _fmt(nq_usd),
                                               (" Of them: %s." % split) if split else ""))


def render(doc):
    meta = doc["meta"]
    synthetic = doc.get("synthetic") or (meta.get("data_source") not in (None, "sip"))
    unadjusted = meta.get("splits") == "none"
    L = []
    L.append("# Historical replay%s%s" % (" (SYNTHETIC DATA)" if synthetic else "",
                                         " (SPLITS NOT APPLIED)" if unadjusted else ""))
    L.append("")
    if unadjusted:
        L.append("**Splits were not applied in this run.** Volumes and prices are raw, so the "
                 "volume baseline passes on manufactured volume after every split. This run exists "
                 "only to measure what the adjustment changes against the real report; it is not a "
                 "result and no number in it is a finding.")
        L.append("")
    if synthetic:
        L.append("**This run is on synthetic data. It is not a result and no number below is a "
                 "finding.** It exists to exercise the machinery; the five-year replay runs on "
                 "the SIP pull.")
        L.append("")
    if "typical" in (doc.get("vwap_source") or []):
        L.append("**The store carries no VWAP field.** The replay's VWAP is therefore computed from "
                 "the typical price (high+low+close)/3, while the live engine reads the bar's own "
                 "VWAP. Condition 2 is judged on a different number here than it is live, and every "
                 "figure below inherits that difference.")
        L.append("")
    if not synthetic and not meta.get("tape_has_last_trade"):
        L.append("**The tape carries no last trade.** §6's window record names the last trade beside "
                 "the ask at each end of the resting window; the tape has no such field, so that "
                 "record reads \"not available in replay\" in its place. That is a property of the "
                 "tape, not a data fault, and no figure below depends on it: every trigger, fill and "
                 "exit reads the minute bars, whose high and low are the session's highest and "
                 "lowest trade. The field is audit-only, so it is not filled by pulling trades.")
        L.append("")
    L.append(_trees_and_seal(meta))
    L.append("")
    L.append("**Decision timing:** the decision is the candle's close plus %.1f s of latency, from %s; "
             "the quote is the last one at or before that instant, under the same 5 s freshness "
             "limit. Live the candle arrives seconds late and the ask has moved. SPEC §4 declares the "
             "figure until a live session measures it and §10 replaces it with the measured median "
             "once a full session has been measured; if that happens the development run is redone "
             "and the seal re-cut before the holdout is opened, and the figure never changes between "
             "the two runs."
             % (float(meta.get("latency_s") or 0.0),
                meta.get("latency_source") or "an unrecorded source"))
    L.append("")
    if meta.get("arrival_s") is not None:
        L.append("**Order arrival (EA-20):** an entry order reaches the broker %d ms after it is sent "
                 "(%s). It fills at once on the quote standing then when that ask is at or under the "
                 "limit, and otherwise rests for its %g s on the asks that follow. **This delay is an "
                 "assumption, not a measurement.** 0 ms would fill every entry at the exact ask the "
                 "decision saw, which is optimistic; the same sessions are replayed at 0, 250 and 500 "
                 "ms and compared in the latency comparison."
                 % (int(round(float(meta["arrival_s"]) * 1000)),
                    meta.get("arrival_source") or "an unrecorded source",
                    float(meta.get("entry_window_s") or 10.0)))
        L.append("")
    if meta.get("entry_window_s") is not None:
        # §9.3's window lever: which lifetime this run's entries rested for, and where it came from
        L.append("**Entry window (§6.3, §9.3):** an entry order rests for at most %g s from its "
                 "arrival, never past the end of its minute; from %s."
                 % (float(meta["entry_window_s"]), meta.get("entry_window_source")
                    or "an unrecorded source"))
        L.append("")
    # EA-33 (owner's decision, SPEC v08 proposed): the tape is quotes only, and the report says so
    L.append("**Quotes, not trade prints (EA-33):** this replay's tape holds quotes only; no trade "
             "print was fetched. A stop or a target triggers on the one-minute SIP bar, whose high "
             "and low are built from trade prints, and quotes price every decision, fill and exit "
             "sold at the bid. A minute whose bar spans both the stop and the target is read "
             "stop-first. What this costs is measured on a 20-session development sample of trade "
             "prints%s." % (
                 (": %d stop and %d target trigger(s) without a print at the level, %d one-bar case(s) "
                  "of which the prints put %d target-first, $%.2f difference"
                  % (doc["trades_sample"]["stop_only"]["no_print_at_level"],
                     doc["trades_sample"]["target_only"]["no_print_through_target"],
                     doc["trades_sample"]["both_in_one_bar"]["n"],
                     doc["trades_sample"]["both_in_one_bar"]["target_first"]
                     + doc["trades_sample"]["both_in_one_bar"]["only_target_printed"],
                     doc["trades_sample"]["pnl_difference"]))
                 if doc.get("trades_sample") else
                 " (`monday.replay.trades_sample`; not yet run for this report)"))
    L.append("")
    if doc.get("accounts"):
        L.append("**Account B is run as its own account, not as a ninth book.** It shares A's signals, "
                 "entry timing and filled baseline and differs only in the exit (§7): the first half "
                 "at the target, the second half a runner whose stop moves to the entry. Its figures "
                 "are in the per-account table and are never pooled with the books'. A versus B in "
                 "the live accounts is a separate execution experiment whose evidence is the paired "
                 "ledger.")
    else:
        L.append("**Account B was not run in this pass.** No account is declared in this document's "
                 "meta, so the per-account table is absent; A versus B in the live accounts is a "
                 "separate execution experiment whose evidence is the paired ledger.")
    L.append("")
    L.append("**Survivor bias:** the universe is today's Sharia membership. Every figure below is "
             "measured on the names that survived to be in it, so it is optimistic by an unknown "
             "amount and is stated at the top of every historical report (§11.3).")
    L.append("")
    w = doc.get("window") or {}
    if w.get("sessions_replayed"):
        n_rep = w["sessions_replayed"]
        n_trade = w.get("sessions_that_could_trade")
        look = w.get("lookback")
        L.append("**Sessions: %d replayed; %s eligible, meaning at least one name was in the tradable "
                 "100; %s in which a trade actually happened.** Eligible is the evidence and a check; "
                 "sessions with a trade is a result and not a check, because a strategy that correctly "
                 "does nothing on a day is not a missing day. The first %s sessions cannot trade at all: "
                 "the ranking and condition 5 both need %s prior sessions of a name's own history, so "
                 "the eligible window starts at session %d%s. Reading the session count as the length "
                 "of the evidence overstates it by %s sessions."
                 % (n_rep, n_trade if n_trade is not None else "an unstated number",
                    w.get("sessions_with_a_trade"), look, look, int(look or 0) + 1,
                    (" (%s)" % w["first_tradable_day"]) if w.get("first_tradable_day") else "",
                    look))
        L.append("")
        if w.get("report_part") == "holdout":
            L.append("**This is the holdout report.** It covers the sealed window only, from %s to %s, "
                     "opened once under the seal and replayed with the frozen rules. The development "
                     "window (%s session(s)) is reported apart in ../report.md; nothing here includes "
                     "it, and nothing there includes this (§11.5, §11.9)."
                     % (w["holdout_start"], w.get("holdout_last_day") or "-",
                        w.get("other_part_sessions") if w.get("other_part_sessions") is not None
                        else "-"))
            L.append("")
        elif w.get("holdout_start") and w.get("report_part") == "development":
            L.append("**The holdout is not in this report.** The development window ends on %s. The "
                     "holdout, from %s, was opened and replayed in this run (%s session(s)) and is "
                     "reported apart in holdout/report.md. Development and holdout are never pooled "
                     "(§11.9)."
                     % (w.get("development_last_day") or "-", w["holdout_start"],
                        w.get("other_part_sessions") if w.get("other_part_sessions") is not None
                        else "-"))
            L.append("")
        elif w.get("holdout_start"):
            L.append("**The holdout is not in this report.** The development window ends on %s; the "
                     "last twelve months, from %s, are sealed and were not replayed%s. Development "
                     "and holdout are reported apart and never pooled (§11.4)."
                     % (w.get("development_last_day") or "-", w["holdout_start"],
                        (" (%s session(s) held back)" % w["holdout_sessions_held_back"])
                        if w.get("holdout_sessions_held_back") is not None else ""))
            L.append("")
        else:
            L.append("**No holdout is declared for this run.** §11.4 seals the last twelve months; a "
                     "run without a sealed window is a development-window run only, and its figures "
                     "are not a holdout result.")
            L.append("")
    cal = meta.get("session_calendar") or {}
    if cal.get("file"):
        halves = cal.get("half_days") or []
        L.append("**Session calendar:** %s declares the exchange's close for %d day(s), of which %d "
                 "are half days closing at 13:00 (%s). The flatten is ten minutes before the close, "
                 "so those days flatten at 12:50. %s"
                 % (cal["file"], int(cal.get("declared_days") or 0), len(halves),
                    ", ".join(halves) if halves else "none",
                    ("%d session(s) were not in the calendar and were treated as 16:00 sessions."
                     % int(meta.get("days_not_in_calendar") or 0))
                    if meta.get("days_not_in_calendar") else
                    "Every session replayed was in the calendar."))
        L.append("")
    else:
        L.append("**No session calendar was found in the store: every session was treated as a 16:00 "
                 "session.** That is the failure mode to watch. A half day would then flatten at 15:50 "
                 "on prices that traded after the close, and nothing in the bars would tell it apart "
                 "from a normal day, because on eight of the ten half days the bars run on to index "
                 "379 on post-close prints.")
        L.append("")
    cov = meta.get("qqq_coverage") or {}
    if cov.get("sessions"):
        L.append("**QQQ session-bar coverage:** %d session(s) checked against the calendar, %d missing "
                 "session minute(s) in total, %d session(s) with any missing. Zero missing is what makes "
                 "the calendar the whole story: with no missing session minutes, the ten half days are "
                 "the only sessions whose length differs from 390 minutes, so there are no unscheduled "
                 "closures and no halts hiding in the tape."
                 % (int(cov["sessions"]), int(cov.get("missing_minutes") or 0),
                    int(cov.get("sessions_with_missing") or 0)))
        L.append("")
    L.append("**Which curve is the verdict:** every replay day starts from 100,000 independently, "
             "so the daily stop, the mean and the standard error across days are valid. The "
             "compounded curve is path-dependent over five years and inflates the most recent "
             "period; it is shown beside the independent result and is not the verdict.")
    L.append("")
    L.append("**Not comparable to earlier book figures:** the books used to buy the ask, which "
             "gave every book a fill the §6 limit rule could not get, so the earlier numbers were "
             "flattered. The figures below rest a limit against the recorded ask path. Whether "
             "they are better or worse is an empirical question that only the recorded data can "
             "answer; they are not comparable to the old ones and must not be read as a "
             "continuation of them.")
    L.append("")
    cov = meta.get("ranking_coverage") or {}
    if cov:
        first = meta.get("first_tradable_day")
        tot = sum(v.get("removed_name_sessions") or 0 for v in cov.values())
        warm = sum(v.get("startup_removed") or 0 for v in cov.values())
        listings = sum(v.get("listing_removed") or 0 for v in cov.values())
        per = ", ".join("%s %d" % (y, v.get("listing_removed") or 0)
                        for y, v in sorted(cov.items()))
        L.append("**A name ranks only with %d sessions of its own history** (vol_lookback_days). The "
                 "first session on which anything is tradable at all is %s: before that no name has "
                 "prior history, so the run starts flat by construction and that is not a quiet "
                 "market. The rule removes %d name-sessions from the ranking over the run: %d while "
                 "the run was warming up before anything could rank, and %d at new listings after "
                 "that (by year: %s)."
                 % (int(engine_lookback()), first or "never", tot, warm, listings, per))
        L.append("")
    if meta.get("ranking_coverage_not_cut"):
        L.append("**The ranking coverage is not stated for this part:** the run kept no per-session "
                 "record of it, and the whole run's count would carry the other part's sessions "
                 "(§11.5).")
        L.append("")
    cal = meta.get("atr_calibration") or {}
    if cal.get("k") is not None:
        pooled = ("over the %s tradable names (the top 100 by relative volume, measured at the "
                  "previous close), the pool §8 names; %s tradable names had no ATR yet and could "
                  "not enter the median"
                  % (cal.get("pool_requested"), cal.get("pool_no_atr"))
                  if cal.get("pool_requested") is not None else
                  "over %s names, with no tradable set given" % cal.get("n"))
        L.append("**V2's ATR calibration, as measured on %s:** k = %s %s, "
                 "median ATR %.3f%% of price at the prior close, median stop width %.3f%% (p10 %.3f%%, "
                 "p90 %.3f%%), %s names wider than the 2%% daily stop. The window is the last 14 "
                 "completed five-minute bars ending at the prior close, spanning into the prior "
                 "session where needed; k is the approved 0.65%% divided by the median ATR%%, never "
                 "fitted to trades."
                 % ((("%s, the first calibrated session of this report" % cal["day"])
                     if cal.get("day") else "the first replay day"),
                    cal.get("k"), pooled,
                    float(cal.get("median_atr_pct") or 0),
                    float(cal.get("median_stop_width_pct") or 0),
                    float((cal.get("stop_width_pct") or {}).get("p10") or 0),
                    float((cal.get("stop_width_pct") or {}).get("p90") or 0),
                    cal.get("wider_than_daily_stop")))
        L.append("")
    n_sessions = meta.get("sessions_run")
    if n_sessions is not None:
        L.append("**The replay ran %d session(s).** That count is what §9's missed-book rule reads: "
                 "after %d sessions each group is judged on its own, and a group with fewer than "
                 "that is not a verdict. The gate is %s. The gate can only suppress a move and "
                 "never create one: a short run reports fewer lever moves than a long one, never "
                 "more, so a lever that did move here moved on evidence that would have moved it "
                 "in any longer run too."
                 % (int(n_sessions), int(missed_min_sessions),
                    "open" if int(n_sessions) >= int(missed_min_sessions)
                    else "closed: %d of %d" % (int(n_sessions), int(missed_min_sessions))))
        L.append("")
    gap = meta.get("data_gap") or {}
    if gap.get("error"):
        L.append("**The data-gap log did not write in this run:** %s. The name-days that could not "
                 "be evaluated are therefore uncounted, and every rate below has an unstated "
                 "denominator." % gap["error"])
        L.append("")
    elif gap:
        why = ", ".join("%s %d" % (k, n) for k, n in sorted((gap.get("by_reason") or {}).items()))
        L.append("**Name-days that could not be evaluated: %d** (%s). %d of them are missing data, "
                 "which is the store's fault, and %d are the rule keeping a name out, which is the "
                 "rule's. One row per name-day, with its reason, is written to %s. A run whose "
                 "missing-data count is large is a run whose results rest on a thinner tape than "
                 "its session count suggests."
                 % (gap.get("rows") or 0, why or "none", gap.get("missing_data") or 0,
                    gap.get("rule_excluded") or 0,
                    gap.get("file") or ", ".join(gap.get("files") or []) or "data_gap.jsonl"))
        L.append("")
    # ---- the splits applied (§2's logging rule, §13.8's report line)
    sp = meta.get("splits_applied") or []
    L.append("## Splits applied (§2, §13.8)")
    L.append("")
    if unadjusted:
        L.append("**No split was applied, because this run is the unadjusted diagnostic.** Volumes "
                 "and prices are raw, so condition 5 passes on manufactured volume after every "
                 "split. That is what the diagnostic measures, and no number in this report is a "
                 "result.")
    elif not sp:
        L.append("**No split was applied in this run.** The store carried no split that restated a "
                 "bar the run read: a split whose effective date is after every replayed session is "
                 "never in scope, and a split older than the run's own twenty-session look-back "
                 "restates nothing. A run of several years over the 190-name pool with none applied "
                 "is a store whose splits.json is empty or wrong, not a pool without splits.")
    else:
        L.append("**%d split(s) were applied.** Bars are pulled raw, and a bar of day d read on day "
                 "D is restated by the splits with d < ex_date <= D and by no others: no bar carries "
                 "a split that had not happened yet, which is the look-ahead that pre-adjusted "
                 "history would smuggle in. Volume is multiplied by the ratio and price divided by "
                 "it, so a dollar value is unchanged; the condition-5 baseline, V2's ATR and the "
                 "twenty-session ranking all read the restated values. One row per split, with the "
                 "name, the ratio and the effective date, is written to %s."
                 % (len(sp), meta.get("splits_applied_file") or "splits_applied.jsonl"))
        L.append("")
        L.append("| name | ratio | effective date | first session restated | last | "
                 "sessions restated | bar-days restated |")
        L.append("|---|---|---|---|---|---|---|")
        for r in sp:
            L.append("| %s | %s | %s | %s | %s | %d | %d |"
                     % (r.get("symbol") + (" (whole run: no per-session record to cut)"
                                           if r.get("whole_run") else ""),
                        _fmt(r.get("ratio"), 4), r.get("ex_date"),
                        r.get("first_day"), r.get("last_day"), int(r.get("sessions") or 0),
                        int(r.get("bar_days") or 0)))
        L.append("")
    L.append("")
    mi = meta.get("missed") or {}
    if mi.get("error"):
        L.append("**The missed book (§9) did not compute in this run:** %s. No missed number is "
                 "published, because a missed result without the trade that took the slot only ever "
                 "points one way." % mi["error"])
        L.append("")
    elif mi:
        def _line(tag, d):
            g = d.get("groups") or {}
            bits = []
            for name in ("ran", "returned"):
                x = g.get(name) or {}
                bits.append("%s group: %s missed trades, mean missed %s%%, mean netted %s%% "
                            "(displaced trade subtracted), %s unmatched, lever %s"
                            % (name, (x.get("gross") or {}).get("n"),
                               _pct((x.get("gross") or {}).get("mean_pct")),
                               _pct(x.get("mean_pct")), x.get("unmatched"),
                               "fires" if x.get("fires") else "does not fire"))
            return "**Missed book, %s exits** (%s): %s" % (tag, d.get("exit_rule"), "; ".join(bits))
        L.append("**The missed book (§9), netted.** A cancelled entry opens a missed position at the "
                 "first ask after the cancel and is followed under both exit rules, A's and B's. "
                 "B is a sensitivity on the exit rule, not a second strategy: its rows are the same "
                 "entries priced under B's exits, and it shares A's filled baseline. Read B as how "
                 "much of the result depends on which exit rule is used, never as evidence about a "
                 "different strategy. The "
                 "comparison is portfolio against portfolio: the result of the trade that took the "
                 "slot is subtracted from the missed trade's, because a wider limit would have held "
                 "that slot. The gross mean is printed beside it and decides nothing. %s missed "
                 "row(s) over %s session(s); %s of them matched to a displaced trade, whose mean is "
                 "%s%%; %s row(s) ambiguous; the gate is %s. %s"
                 % (mi.get("rows"), mi.get("sessions_seen"), mi.get("slot_matched"),
                    _pct(mi.get("slot_mean_pct")), mi.get("ambiguous_rows"),
                    (mi.get("a") or {}).get("gate"), mi.get("filled_basis")))
        L.append("")
        L.append(_line("A", mi.get("a") or {}))
        L.append("")
        L.append(_line("B", mi.get("b") or {}))
        L.append("")
        L.append("The levers are read on A's numbers: A is the approved rule, and the entry offset "
                 "and the entry window belong to it. B is a variant of the exit rule, published "
                 "beside A and never pooled with it.")
        L.append("")
    dump = meta.get("candidate_dump") or {}
    if dump.get("not_cut"):
        L.append("**The candidate dump's counts are not stated for this part:** %s (§11.5)."
                 % dump["not_cut"])
        L.append("")
    if dump.get("years"):
        yrs = dump["years"]
        worst = max(yrs.values(), key=lambda y: y.get("c7_null_share") or 0)
        L.append("**Condition 7 is measurable on the qualifying subset only.** The candidate dump "
                 "records an ask only for the minutes the tape holds a quote for, which are the "
                 "minutes that satisfied conditions 1-6 on bars, so c7 is null elsewhere: %d%% of "
                 "candidate rows in the worst year (%s). The c1-c6 ablation runs on the whole dump; "
                 "the c7 row is a qualifying-subset result and must be read as one."
                 % (round(100 * (worst.get("c7_null_share") or 0)), worst.get("year") or "?"))
        L.append("")
    L.append("**The exits are asymmetric on purpose.** A stop becomes a market order: it triggers on "
             "the last trade and fills at the bid at the touch, at the level when no quote exists, and "
             "at the minute's open when the bar gapped through. The target is a resting limit sell: it "
             "fills at its own level, or better when the bar gaps above it, and never at the bid. "
             "Filling the target at the bid would understate every winner. Do not make the two "
             "symmetric.")
    L.append("")
    cov = meta.get("coverage") or {}
    if cov.get("not_cut"):
        # MR11 (§11.5): a whole-document count would carry the other part's days into this report
        L.append("**Quote minutes empty after two retries: not stated for this part.** %s."
                 % cov["not_cut"])
        L.append("")
    if cov.get("empty_total"):
        L.append("**%d quote minute(s) came back empty after two retries.** The fetcher asked twice "
                 "and the feed had no quote in them, so they are recorded rather than counted as a "
                 "gap in the plan: an entry there is refused under §5, and an exit there is priced "
                 "per §7 and appears in the no-quote lines above. The count is here so a tape that "
                 "is thin is seen rather than inferred." % int(cov["empty_total"]))
        L.append("")
    earlier = doc.get("priced_from_earlier_minute") or {}
    if earlier.get("total"):
        L.append("**%d exit(s) were priced from a bar at an EARLIER minute than their own** - the tape had "
                 "no quote for the minute the exit belongs to, so the last bar before it was used. That is "
                 "a price the tape could not pay at the exit's own minute: %.2f%% of the exits this run "
                 "could have booked. Days: %s."
                 % (int(earlier["total"]), float(earlier.get("share_of_exits_pct") or 0.0),
                    ", ".join("%s (%d)" % (d, n) for d, n in sorted(earlier["by_day"].items()))))
        L.append("")
    unresolved = doc.get("unresolved_exits") or {}
    if unresolved.get("total"):
        L.append("**%d exit(s) could not be priced at all** - no bar and no quote at or before the exit "
                 "minute, so no price was invented for them and no trade was recorded. That is %.2f%% of "
                 "the exits this run could have booked. Days: %s. An exit priced from another hour would "
                 "have looked like a result; this line is the case where the tape failed completely, and "
                 "on this engine it is structurally zero."
                 % (int(unresolved["total"]), float(unresolved.get("share_of_exits_pct") or 0.0),
                    ", ".join("%s (%d)" % (d, n) for d, n in sorted(unresolved["by_day"].items()))))
        L.append("")
    if doc.get("no_bid_exits"):
        L.append("**%d exit(s) were priced at the bar's close because the tape held no quote for that "
                 "minute.** A bar carries no bid, so those exits are an upper bound by roughly a "
                 "spread; every other stop, floor and flatten sold at the recorded bid. The count is "
                 "here so the flattering is measured rather than assumed away."
                 % doc["no_bid_exits"])
        L.append("")
    L.append("**Ambiguous minutes:** where one minute spans both the stop and the target, the "
             "official result takes the stop first. The target-first figure bounds the replay's "
             "bias toward loss and is never the published figure.")
    L.append("")
    L.append("Data: %s   Days: %s   Books: %s   Period: %s to %s   Splits applied: %s   "
             "Rules sha256: %s"
             % (meta.get("data_source") or ("synthetic" if synthetic else "unstated"),
                doc["days"], ", ".join(doc["books"]), meta.get("first_day", "-"),
                meta.get("last_day", "-"),
                "none" if unadjusted else len(meta.get("splits_applied") or []),
                meta.get("rules_sha", "-")))
    L.append("")

    # ---- the §11.5 index: one row per line of the spec, and where in this report it is answered
    L.append("## §11.5, line by line")
    L.append("")
    L.append("Every line of §11.5 is a required line. This table is the map from the spec's sentence "
             "to the section that answers it, so a reader who has never seen the code can check the "
             "report against the spec without opening a file.")
    L.append("")
    L.append("| §11.5 line | answered in |")
    L.append("|---|---|")
    for line, where in _INDEX_115:
        L.append("| %s | %s |" % (line, where))
    L.append("")

    a = doc["ambiguous"]
    L.append("## Ambiguous minutes (§11.3, per book)")
    L.append("")
    L.append("Where one minute spans both the stop and the target, the official result takes the stop "
             "first. The target-first figure beside it bounds the replay's bias toward loss and is "
             "never the published figure. Each book is counted on its own: a sum of P&L across eight "
             "books is not a portfolio, so no pooled figure is printed here.")
    L.append("")
    L.append("| book | trades | with an ambiguous minute | share of that book's trades | official $ (stop first) | bound $ (target first) | measured bias toward loss |")
    L.append("|---|---|---|---|---|---|---|")
    for b in doc.get("all_names") or doc["books"]:
        x = (a.get("by_book") or {}).get(b)
        if not x:
            continue
        L.append("| %s | %d | %d | %s%% | %s | %s | %s |"
                 % (b, x["book_trades"], x["trades"], _fmt(x["share_of_trades_pct"], 2),
                    _fmt(x["official_pnl"]), _fmt(x["target_first_pnl"]), _fmt(x["gap_pnl"])))
    L.append("")

    names = doc.get("all_names") or doc["books"]
    L.append("## Per book and per account (§11.5)")
    L.append("")
    L.append("The primary figure is the after-cost return on the $100,000-per-day basis: every "
             "session starts from $100,000, so the days are comparable and the mean, the SE and the "
             "1-SE tests of §9 are valid. \"Before costs\" is the gross result, exit minus entry, with "
             "no commission and no slippage line; the difference between the two columns is the cost "
             "line, itemised in the next section. Max drawdown is given twice. On the primary figure "
             "it is the deepest fall of the cumulative daily P&L from its running peak (starting at 0 "
             "before the first session), in dollars and as a %% of the $100,000 start capital; the "
             "spec gives no formula for it and this is the one used. On the compounded curve it is "
             "the second replay's own balance, so it is blank until that pass has run (A2B-52). "
             "After the unseal each is measured within this report's own sessions. Win%%, "
             "the means, R mean and mean $ at risk leave out the quote-defect exits, which sit on "
             "their own line in the exit classes (§7.12); the trade count and every total include "
             "them. One trade is one entry signal (the owner's decision of 15 December 2026, "
             "decision 34): B's two halves are one trade, its P&L, costs and risk the sums of the "
             "halves and its R the summed P&L over the summed risk; a signal with any quote-defect "
             "exit is a quote-defect trade. The exit classes below count exits.")
    L.append("")
    L.append("| book / account | trades | win% | mean win $ | mean loss $ | mean win R | mean loss R | "
             "before costs % | after costs % | max DD $ | max DD % | compounded max DD % | R mean | "
             "mean $ at risk |")
    L.append("|" + "---|" * 14)
    for b in names:
        x = doc["books_summary"][b]
        c = doc["curves"][b]
        L.append("| %s | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                 % (b, x["trades"], _fmt(x["win_rate_pct"], 1), _fmt(x["mean_win_usd"]),
                    _fmt(x["mean_loss_usd"]), _fmt(x["mean_win_r"], 3), _fmt(x["mean_loss_r"], 3),
                    _fmt(x["before_cost_pct"], 3), _fmt(x["after_cost_pct"], 3),
                    _fmt(c.get("independent_max_drawdown_usd")),
                    _fmt(c.get("independent_max_drawdown_pct"), 3),
                    _fmt(c["compounded_max_drawdown_pct"], 2), _fmt(x["r_mean"], 3),
                    _fmt(x["risk_mean"])))
    L.append("")

    L.append("## Costs, as their own line (§11.5)")
    L.append("")
    L.append("Commission $0.005 a share and slippage 0.02% of notional, on every execution, both "
             "sides, in every book and in the replay (§6). Slippage is a cost line and never moves "
             "the execution price: a limit never fills above its limit.")
    L.append("")
    L.append("| book / account | commission $ | slippage $ | total $ | $ per trade | before costs $ | "
             "after costs $ |")
    L.append("|" + "---|" * 7)
    for b in names:
        x = doc["books_summary"][b]
        per = (x["cost_total"] / x["trades"]) if x["trades"] else None
        L.append("| %s | %s | %s | %s | %s | %s | %s |"
                 % (b, _fmt(x["cost_commission"]), _fmt(x["cost_slippage"]), _fmt(x["cost_total"]),
                    _fmt(per), _fmt(x["gross_pnl"]), _fmt(x["pnl"])))
    L.append("")

    L.append("## Exit classes (§7, §11.5)")
    L.append("")
    L.append("Every class of §7 is printed for every book, with a zero where it did not happen: a "
             "class missing from the table could not be told from a class that never fired. Each "
             "quote-defect exit is its own class and its own line, never merged into the class it "
             "started in. **In this replay every exit price is a modelled price, not a measured one**: "
             "a stop at the bid at the touch, at the level when no quote exists and at the open on a "
             "gap; a target at its own level; a candle exit at the bid; a quote-defect exit at the "
             "bar's close. Live, the same exit is the broker's real fill.")
    L.append("")
    L.append("| book / account | exit class | n | share of trades | $ result | mean R |")
    L.append("|" + "---|" * 6)
    for b in names:
        for cls, row in doc["books_summary"][b]["exits"].items():
            L.append("| %s | %s | %d | %s%% | %s | %s |"
                     % (b, cls, row["n"], _fmt(row["share_pct"], 1), _fmt(row["pnl"]),
                        _fmt(row["mean_r"], 3)))
    L.append("")
    reasons = {}
    for b in names:
        for r, n in (doc["books_summary"][b]["exits"].get("B second-half exit") or {}).get(
                "reasons", {}).items():
            reasons[r] = reasons.get(r, 0) + n
    if reasons:
        L.append("B's second half, by the reason it left: " + ", ".join(
            "%s %d" % (k, v) for k, v in sorted(reasons.items())) + ". Candle exits are judged on "
                 "the candle's close, never on a tick (§7).")
        L.append("")
    rows = []
    for b in names:
        for r in doc["books_summary"][b].get("fill_sources") or []:
            rows.append((b, r))
    if rows:
        L.append("### How the stops and targets were priced (§7 CL-15)")
        L.append("")
        L.append("A stop triggers on a trade print and fills at the bid at that moment, which is at "
                 "the level or worse; the open when the bar gapped through the level; the level when "
                 "there is no usable quote. A target fills at its own price, or at the open when the "
                 "bar gapped above it. This is the exposure the gap rule actually touches, counted "
                 "from the run rather than estimated.")
        L.append("")
        L.append("| book / account | exit | priced at | n | $ result | mean $ | mean R |")
        L.append("|" + "---|" * 7)
        for b, r in rows:
            L.append("| %s | %s | %s | %d | %s | %s | %s |"
                     % (b, r["group"], r["fill_source"], r["n"], _fmt(r["pnl"]),
                        _fmt(r["mean_pnl"]), _fmt(r["mean_r"], 3)))
        L.append("")
    L.append(_no_quote_sentence(doc, names))
    L.append("")
    if doc.get("flatten_times"):
        L.append("**Flatten times:** %s. The flatten is ten minutes before the exchange's close, so "
                 "a session that closes at 13:00 flattens at 12:50 and not at 15:50."
                 % ", ".join("%s on %d trade(s)" % (k, v)
                             for k, v in sorted(doc["flatten_times"].items())))
        L.append("")
    L.append("**Halts logged: %d name-minute(s).** A halted minute decides nothing, and in account B's "
             "candle exits it does not count toward the three-candle wait (§7)." % doc.get("halts", 0))
    L.append("")

    if doc.get("qqq"):
        q = doc["qqq"]
        L.append("## QQQ over the same sessions (§11.5)")
        L.append("")
        L.append("QQQ's full return is buy and hold from the first session's open to the last "
                 "session's close, over the same %d session(s), overnight gaps included. The books run "
                 "20%% a position under a 40%% deployment cap, so comparing their return with a fully "
                 "invested QQQ flatters the benchmark: the last two columns are QQQ on the share of the "
                 "account each book actually had at market." % q["days"])
        L.append("")
        L.append("**QQQ on the actual deployment (the owner's decision of 15 December 2026, decision "
                 "34):** each session's move from QQQ's open to its close (open to close), with no overnight gap "
                 "because the books are flat overnight, times the book's mean share at market that "
                 "session, summed over the %d session(s) on the $100,000-a-day basis of the primary "
                 "figure, not compounded." % int(q.get("deployed_sessions") or 0))
        if q.get("deployed_status"):
            L.append("")
            L.append("**QQQ on the actual deployment is %s.**" % q["deployed_status"])
        L.append("")
        L.append("| | QQQ full return % | mean deployment % | QQQ on the actual deployment % | "
                 "QQQ on the actual deployment $ |")
        L.append("|---|---|---|---|---|")
        L.append("| QQQ buy and hold | %s | - | - | - |" % _fmt(q["full_return_pct"], 3))
        for b in names:
            x = q["per_book"].get(b) or {}
            L.append("| %s | %s | %s | %s | %s |"
                     % (b, _fmt(q["full_return_pct"], 3), _fmt(x.get("mean_deployment_pct"), 2),
                        _fmt(x.get("deployed_return_pct"), 3), _fmt(x.get("deployed_return_usd"))))
        L.append("")

    L.append("## Books: attempts, fills and the entry offset")
    L.append("")
    hdr = ("| book | trades | win% | $ P&L | R total | R mean | mean $ at risk | "
           "attempts | filled | fill% | offset c | offset bps | offset/R |")
    L.append(hdr)
    L.append("|" + "---|" * 13)
    for b in doc["books"]:
        s = doc["books_summary"][b]
        L.append("| %s | %d | %s | %s | %s | %s | %s | %d | %d | %s | %s | %s | %s |"
                 % (b, s["trades"], _fmt(s["win_rate_pct"], 1), _fmt(s["pnl"]),
                    _fmt(s["r_total"], 3), _fmt(s["r_mean"], 3), _fmt(s["risk_mean"]),
                    s["attempts"], s["filled"], _fmt(s["fill_rate_pct"], 1),
                    _fmt(s["offset_cents_mean"], 2), _fmt(s["offset_bps_mean"], 2),
                    _fmt(s["offset_over_r_mean"], 4)))
    L.append("")
    L.append("### How the entry orders met the market")
    L.append("")
    L.append("| book | attempts | filled on arrival | filled after waiting | cancelled | "
             "fill minus decision ask, c |")
    L.append("|" + "---|" * 6)
    for b in doc.get("all_names") or doc["books"]:
        s = doc["books_summary"][b]
        L.append("| %s | %d | %d | %d | %d | %s |"
                 % (b, s["attempts"], s.get("fills_on_arrival", 0), s.get("fills_waited", 0),
                    s.get("cancelled", 0), _fmt(s.get("fill_over_decision_cents_mean"), 3)))
    L.append("")
    L.append("R is the trade's result divided by the risk it was entered with, so size drops out "
             "and the stop's placement is left. Mean dollars at risk per trade sits beside it: V2 "
             "keeps 20% size, so a wider stop risks more dollars as well as sitting elsewhere.")
    L.append("")

    L.append("## Entries below $33.33 (§6)")
    L.append("")
    L.append("| book | below $33.33 | share of fills | mean offset bps below | mean offset bps above |")
    L.append("|---|---|---|---|---|")
    for b in doc["books"]:
        s = doc["books_summary"][b]
        L.append("| %s | %d | %s%% | %s | %s |"
                 % (b, s["below_33_33"], _fmt(s["below_33_33_share_pct"], 1),
                    _fmt(s["below_33_33_bps"], 2), _fmt(s["above_33_33_bps"], 2)))
    L.append("")

    y = doc.get("years") or {}
    if y.get("years") and doc["books"]:
        L.append("## Each year separately (independent-day basis: a year's return is its total "
                 "P&L over the starting capital, so it is the sum of the daily figures)")
        L.append("")
        L.append("| year | sessions | " + " | ".join(doc["books"]) + " |")
        L.append("|" + "---|" * (2 + len(doc["books"])))
        for yr in y["years"]:
            cells = []
            for b in doc["books"]:
                row = y["by_book"][b][yr]
                cells.append("%s%% (%s)" % (_fmt(row["pct"], 2), _fmt(row["pnl"])))
            L.append("| %s | %d | %s |" % (yr, y["by_book"][doc["books"][0]][yr]["sessions"],
                                           " | ".join(cells)))
        L.append("")
        L.append("The compounded cumulative column is in the curves table below. Sessions are "
                 "shown per year so a short year reads as short rather than as a bad one.")
        L.append("")
        r = doc.get("ranking") or {}
        if r.get("rows"):
            L.append("## Ranking of the books, with the paired test")
            L.append("")
            L.append("Each book is tested against the book above it by a paired test on their "
                     "per-session difference: the mean difference a session, its standard error "
                     "(sd / sqrt(n)) and t = mean / SE. Two adjacent books are **tied when |t| < "
                     "1.96** (the owner's decision of 15 December 2026, decision 34): the books trade "
                     "the same signals, so their results move together, and whether their own 95% "
                     "bands overlap is a weak test. Each book's own band is printed as a description "
                     "only. Accounts A and B are not ranked: they are compared with V0 below (§8.1).")
            L.append("")
            L.append("| book | cumulative % | $ | days | SE of the total | 95% band | the book above "
                     "minus this one: mean $ a session | SE | t | |")
            L.append("|---|---|---|---|---|---|---|---|---|---|")
            for row in r["rows"]:
                pt = row.get("vs_above") or {}
                L.append("| %s | %s%% | %s | %d | %s | %s | %s | %s | %s | %s |"
                         % (row["book"], _fmt(row["pct"], 2), _fmt(row["pnl"]), row["days"],
                            _fmt(row["se_total"]), "%s to %s" % row["band"] if row["band"] else "-",
                            ("%s vs %s" % (_fmt(pt.get("mean_diff")), pt["above"])) if pt else "-",
                            _fmt(pt.get("se_mean_diff")) if pt else "-",
                            _fmt(pt.get("t"), 2) if pt else "-",
                            ("tied" if pt.get("tied") else "separated") if pt else "leader"))
            v = r.get("verdict") or {}
            if v.get("separated"):
                L.append("")
                L.append("**Leader: %s, separated.** %s." % (v.get("leader"), v.get("why")))
            elif v:
                L.append("")
                L.append("**Tied: %s %s.** %s. No winner is named: the paired test cannot tell "
                         "them apart."
                         % (v.get("leader"), "and " + ", ".join(v.get("tied_with") or []),
                            v.get("why")))
            L.append("")

    v5 = doc.get("v5_minus_v0") or {}
    if v5:
        L.append("## V5 - V0 (§9.3: V5 confirms an offset change as a whole portfolio)")
        L.append("")
        if v5.get("status"):
            L.append("**%s.**" % v5["status"])
        else:
            L.append("The paired per-session difference V5 minus V0 (the owner's decision of 15 "
                     "December 2026, decision 34): total difference %s; mean %s a session over %d "
                     "session(s); SE of the mean difference %s; t %s; 95%% band %s a session, %s on "
                     "the total. **%s** (|t| %s 1.96)."
                     % (_fmt(v5["total_diff"]), _fmt(v5.get("mean_diff")), v5["sessions"],
                        _fmt(v5.get("se_mean_diff")), _fmt(v5.get("t"), 2),
                        ("%s to %s" % (_fmt(v5["band_mean"][0]), _fmt(v5["band_mean"][1])))
                        if v5.get("band_mean") else "-",
                        ("%s to %s" % (_fmt(v5["band_total"][0]), _fmt(v5["band_total"][1])))
                        if v5.get("band_total") else "-",
                        "Tied: V5 is not told apart from V0" if v5.get("tied")
                        else "Separated: V5 differs from V0",
                        "<" if v5.get("tied") else ">="))
        L.append("")
    av = doc.get("accounts_vs_v0") or {}
    if av.get("rows") or av.get("status"):
        L.append("## Accounts A and B against V0 (§8.1)")
        L.append("")
        L.append("The real accounts are compared with V0 only (§8.1), by the same paired test on the "
                 "per-session difference, account minus V0; tied when |t| < 1.96.")
        L.append("")
        if "A" not in (av.get("rows") or {}):
            # The replay runs no separate account A: A has V0's signals, entry and exits (§7), so it
            # is V0 itself, and a line A - V0 would read zero by construction rather than measure it.
            L.append("Account A is not a row: in the replay it is V0 itself, the same signals, entries "
                     "and exits (§7), so its difference from V0 is zero by construction. B is the "
                     "account with a different exit.")
            L.append("")
        if av.get("status"):
            L.append("**%s.**" % av["status"])
        else:
            L.append("| account | total difference $ | mean diff $ a session | SE | t | 95% band a "
                     "session | |")
            L.append("|---|---|---|---|---|---|---|")
            for name in sorted(av["rows"]):
                x = av["rows"][name]
                L.append("| %s - V0 | %s | %s | %s | %s | %s | %s |"
                         % (name, _fmt(x["total_diff"]), _fmt(x.get("mean_diff")),
                            _fmt(x.get("se_mean_diff")), _fmt(x.get("t"), 2),
                            ("%s to %s" % (_fmt(x["band_mean"][0]), _fmt(x["band_mean"][1])))
                            if x.get("band_mean") else "-",
                            "tied" if x.get("tied") else "separated"))
        L.append("")

    L.append("## Curves (§11.5)")
    L.append("")
    L.append("Both curves carry every session the replay ran, including the sessions that traded "
             "nothing: a curve with only the trading days in it understates drawdown, because a flat "
             "day between two losses is a step the path really took.")
    L.append("")
    L.append("**What the compounded curve is (A2B-52):** it is a second replay. Every session starts "
             "from the equity the previous session ended with, and the book's own sizing decides the "
             "shares from that equity: whole shares, the cash guard, the 20% position and the 40% "
             "deployment cap, its own commission and slippage, its own slot limits and daily stop. "
             "It is not the first run's returns scaled: those shares were sized off a fixed 100,000, "
             "and whole shares and per-trade costs break the proportionality that scaling assumes "
             "(the auditor's one-trade example is 99,091.00 scaled against 99,082.73 on the book's own "
             "sizing and costs). The independent columns, which are the verdict, are unaffected.")
    L.append("")
    comp = doc.get("compound") or {}
    if comp.get("error"):
        L.append("**The compounded account was NOT measured in this run:** %s. The compounded "
                 "columns are blank, not scaled: a figure that is not the account is worse than a "
                 "blank one." % comp["error"])
        L.append("")
    elif not comp.get("measured"):
        L.append("**The compounded account was NOT measured in this run:** the second replay over "
                 "these sessions was not run, so the compounded columns are blank. The figure cannot "
                 "be recovered from the trade log - it needs the sessions replayed at the compounded "
                 "equity - so it is not estimated here. `scaled on start` in the JSON is the "
                 "proportionality estimate that used to be printed in its place, kept only for the "
                 "comparison.")
        L.append("")
    else:
        gaps = [c.get("resize_gap_usd") for c in doc["curves"].values()
                if c.get("resize_gap_usd") is not None]
        if (doc.get("meta") or {}).get("report_part") == "holdout":
            L.append("**This part's compounded curve starts from the equity the development window "
                     "ended with** (the compounded start column): the pass is one account through both "
                     "windows. Its return and its drawdown are measured from that start, within the "
                     "holdout's own sessions, and no development session is in them (§11.9).")
            L.append("")
        L.append("**The compounded account was replayed over %d session(s).** The last column is how far "
                 "it ends from the proportionality estimate on the same trades: %s per book, which is "
                 "the whole-share and cost rounding the scaling ignores. A gap far outside that is a "
                 "broken pass, not a result."
                 % (int(comp.get("sessions") or 0),
                    ("%s to %s" % (_fmt(min(gaps)), _fmt(max(gaps)))) if gaps else "n/a"))
        L.append("")
    L.append("The day mean, SE, t and worst day count the sessions in the population column: from "
             "the first tradable day on, because the sessions before it cannot trade by construction "
             "(the owner's decision of 15 December 2026, decision 34). The totals, the finals and "
             "the drawdowns run over every session.")
    if any(not (doc["curves"][b].get("first_tradable_day")) for b in (doc.get("all_names") or doc["books"])):
        L.append("")
        L.append("The first tradable day is not known for this run (first tradable day unknown), so "
                 "every session counts in those columns.")
    L.append("")
    L.append("| book / account | population | sessions | sessions traded | day mean $ | day SE | t | "
             "worst day | independent final | independent % | independent max DD $ | "
             "independent max DD % | compounded start | compounded final | compounded % | "
             "compounded max DD % | compounded max DD $ | re-sized vs scaled $ |")
    L.append("|" + "---|" * 18)
    for b in (doc.get("all_names") or doc["books"]):
        c = doc["curves"][b]
        L.append("| %s | %s | %d | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | "
                 "%s | %s |"
                 % (b, c.get("population") or "all sessions", c["days"], c.get("days_traded", 0),
                    _fmt(c["day_pnl_mean"]), _fmt(c["day_pnl_se"]), _fmt(c["t_stat"], 2),
                    _fmt(c["worst_day"]),
                    _fmt(c["independent_final"]), _fmt(c["independent_return_pct"], 2),
                    _fmt(c.get("independent_max_drawdown_usd")),
                    _fmt(c.get("independent_max_drawdown_pct"), 3),
                    _fmt(c.get("compounded_start")),
                    c.get("compounded_status") or _fmt(c["compounded_final"]),
                    _fmt(c["compounded_return_pct"], 2),
                    _fmt(c["compounded_max_drawdown_pct"], 2),
                    _fmt(c.get("compounded_max_drawdown_usd")),
                    _fmt(c.get("resize_gap_usd"))))
    L.append("")
    L.append("| book / account | population | sessions traded | day mean $ | day SE | t | worst day | "
             "best day |")
    L.append("|" + "---|" * 8)
    for b in (doc.get("all_names") or doc["books"]):
        c = doc["curves"][b]
        L.append("| %s | %s | %d | %s | %s | %s | %s | %s |"
                 % (b, c.get("traded_population") or "trading sessions", c.get("days_traded", 0),
                    _fmt(c.get("traded_day_pnl_mean")), _fmt(c.get("traded_day_pnl_se")),
                    _fmt(c.get("traded_t_stat"), 2), _fmt(c.get("traded_worst_day")),
                    _fmt(c.get("traded_best_day"))))
    L.append("")
    L.append("The independent columns are the verdict. The compounded columns are the second replay: "
             "the account that trades each session with the equity the one before it ended with, so "
             "they compound five years of path and inflate the most recent period.")
    L.append("")
    return "\n".join(L)
