"""The virtual books: the §6 limit rule, and the §8 fill model against the recorded path.

Every book enters on the §6 limit rule, not at the ask (SPEC v04 §8, the item that changes every
number). The order rests against the recorded ask path for at most 10 s (V5 at its widened
offset), never past the end of its own minute, and fills only when the recorded ask trades down
to the limit. A book that buys the ask gets a fill the rule could not get, so buying the ask
flatters every book and makes the comparison with the real accounts invalid.

Exits follow §8 exactly:
    stop    triggers when the last trade <= stop, fills at the bid
    target  fills only when a trade prints at least 1 c through it
    floor   triggers when the last trade <= floor, fills at the bid (V6)
    15:50   fills at the bid

One minute inside is unknown when only a bar is available. If the bar spans both the stop and the
target, the stop is taken first: that is the official result, and the case is flagged ambiguous
so the report can count it and publish the target-first figure beside it (§11.3, 15e).
"""
import math

from .. import sizing
from . import quote_source as _qs

TICK = 0.01
MIN_BELOW_TICK = 33.33      # below this a 3 bps cap is under one cent (§6 correction 1)


def ceil_to_cent(x):
    return math.ceil(round(x * 100.0, 6)) / 100.0


def half_up_cent(x):
    """Round to the cent, half away from zero.

    Python's round() is banker's rounding: round(0.125, 2) is 0.12, not 0.13, so a level can land a
    cent away from the one the live engine computes. One shared function, used by both sides.
    """
    # B7: the one shared half-up function (monday.signals.round_half_up), so a level the replay
    # writes is the level live writes. Decimal on the shortest repr, because 1.005 * 100 is
    # 100.49999999999999 in binary floating point and a floor-based half-up would call it 1.00.
    from ..signals import round_half_up
    return round_half_up(x, 2)


def entry_limit(ask, widened=False):
    """The §6 limit and its effective offset, in cents, in bps of the ask, and as a fraction of R.

    standard (V0-V4, V6a, V6b): min( max(1c, 2 bps), 3 bps ), rounded up to the cent.
    widened  (V5, and §9's one step): 5 bps capped at 6 bps; below $33.33 it steps in whole
    cents, 1c -> 2c (§6: "for a widened offset, names below $33.33 step in whole cents").
    """
    if widened:
        if ask < MIN_BELOW_TICK:
            raw = 2 * TICK
        else:
            raw = min(max(TICK, 0.0005 * ask), 0.0006 * ask)
    else:
        raw = min(max(TICK, 0.0002 * ask), 0.0003 * ask)
    limit = ceil_to_cent(ask + raw)
    eff = round(limit - ask, 6)
    return {
        "ask": ask,
        "raw_offset": raw,
        "limit": limit,
        "offset": eff,
        "offset_cents": round(eff * 100.0, 4),
        "offset_bps": eff / ask * 1e4,
        "widened": bool(widened),
        "below_33_33": ask < MIN_BELOW_TICK,
    }


# §6's window record names the last trade beside the ask at each end of the resting window. The tape
# this replay reads carries no last trade, so the field is written with an explicit sentence rather
# than null: a null reads as a measurement that went missing, and this is a property of the tape.
# the owner's decision, 2026-12-12: do not pull trades to fill it; it is audit-only, and no decision reads
# it. The report says the same in one line at its top.
LAST_TRADE_UNAVAILABLE = "not available in replay"


def _last_trade(event):
    """The last trade beside the quote in one recorded event, or the replay's explicit sentence."""
    if event is None or len(event) < 4 or event[3] is None:
        return LAST_TRADE_UNAVAILABLE
    return event[3]


def rest_against_path(path, limit, start_s, lifetime_s, arrival_s=None, prior_ask=None):
    """Test a buy limit against the recorded ask path, from the moment the broker has it.

    path: RecordedPath spanning the minutes the order can live in.
    start_s: seconds since the session open at which the order is SENT (the decision instant).
    lifetime_s: 10 s, or 20 s for the widened window (§9), from acceptance; never past the end of
    the minute the order arrives in.
    arrival_s: the send-to-broker delay (EA-20, the owner's decision of 13 Dec 2026). The order is
    accepted at start_s + arrival_s and first meets the quote standing at that moment: if that ask is
    at or under the limit it fills there at once, as a marketable limit does live; if the ask has
    run past the limit during the delay, the order rests and fills on the first later ask at or under
    it, or is cancelled when its lifetime ends. None keeps the old reading, kept only for callers
    that measure it: no standing quote, only quotes that arrive after the send.
    prior_ask: the ask in force before the path's first event (the decision quote), which stands at
    arrival when nothing on the path has replaced it yet.

    The record says which of the three happened (fill_how: on_arrival, waited, cancelled), the ask
    at arrival and the fill price, so the decision price and the price paid stay apart and the
    difference is measured. Returns the whole window record §6 requires: highest and lowest ask while
    resting, quote updates, the last trade beside the ask at each end, whether it filled and at what
    time, and - for a cancel - the first ask after it and whether the ask returned to the limit
    within 60 s (the missed book's returned/ran split).
    """
    events = path.events if path else []
    arrive_s = float(start_s) + (float(arrival_s) if arrival_s is not None else 0.0)
    minute = int(arrive_s // 60)
    end_of_minute = (minute + 1) * 60.0
    end_s = min(arrive_s + lifetime_s, end_of_minute)
    standing = None
    # no recorded path at all is no market to meet: nothing fills on a quote the tape never held
    if arrival_s is not None and path is not None:
        before = [e for e in events if e[0] <= arrive_s + 1e-9 and e[2]]
        standing = before[-1][2] if before else (prior_ask if prior_ask else None)
    window = [e for e in events if arrive_s + 1e-9 < e[0] <= end_s + 1e-9]
    asks = [e[2] for e in window if e[2]]
    if standing is not None and standing <= limit + 1e-9:
        fill = (arrive_s, None, standing, None)
        how = "on_arrival"
    else:
        fill = next((e for e in window if e[2] and e[2] <= limit + 1e-9), None)
        how = "waited" if fill is not None else "cancelled"
    if standing is not None:
        asks = [standing] + asks
    rec = {
        "limit": limit,
        "start_s": start_s,
        "arrival_s": arrival_s,
        "accepted_s": arrive_s,
        "end_s": end_s,
        "lifetime_s": lifetime_s,
        "updates": len(window),
        "high_ask": max(asks) if asks else None,
        "low_ask": min(asks) if asks else None,
        "first_ask": standing if standing is not None else (window[0][2] if window else None),
        "ask_at_arrival": standing,
        "last_trade_at_send": _last_trade(window[0] if window else None),
        "last_trade_at_end": _last_trade(window[-1] if window else None),
        "filled": fill is not None,
        "fill_how": how,
        "fill_price": min(fill[2], limit) if fill is not None else None,
        "ask_at_send": standing if standing is not None else (window[0][2] if window else None),
        "fill_t": fill[0] if fill is not None else None,
        "cancel_t": None if fill is not None else end_s,
        "returned_within_60s": None,
        "first_ask_after_cancel": None,
        "ask_at_cancel": window[-1][2] if window else standing,
    }
    if fill is None and path is not None:
        after = [e for e in events if e[0] > end_s + 1e-9]
        rec["first_ask_after_cancel"] = after[0][2] if after else None
        back = [e for e in after if e[0] <= end_s + 60.0 and e[2] and e[2] <= limit + 1e-9]
        rec["returned_within_60s"] = bool(back)
    return rec


def _target_reached(bar, target):
    """A trade prints at least 1 c through the target (§8, DECIDED 12 Dec)."""
    return bar["h"] >= target + TICK - 1e-9


def _stop_reached(bar, stop):
    """The last trade trades at or below the stop; a gap through it triggers at the open."""
    return bar["l"] <= stop + 1e-9


def fill_minute_view(pos, i, policy="stop_first"):
    """(probe, on_fill_bar): the position as an exit may read it on minute i (§7.8, §11.4).

    An exit inside the FILL minute is allowed, on prices after the fill only. With only a candle it
    cannot be told whether the high printed before the fill, so the target is not available on that
    bar; EA-28's target-first bound is the reading in which the target came first, so it keeps it.
    The probe shares B's runner state with the position, so that state moves in place. The main
    replay and the missed book both read their fill minute through this one function.
    """
    on_fill_bar = (pos.get("entry_minute") == i)
    probe = dict(pos)
    probe["b"] = pos.get("b")          # the same dict: B's runner state moves in place
    if on_fill_bar and policy != "target_first":
        probe["target"] = None
    return probe, on_fill_bar


def mark_fill_minute(outs, on_fill_bar):
    """§7.8, §11.4: the minute holds the fill and the exit, and a bar cannot say which came first, so
    an exit on the fill bar is counted among the ambiguous minutes."""
    if on_fill_bar:
        for out in outs:
            out["ambiguous"] = True
    return outs


def exit_for_bar(bar, pos, policy="stop_first", bid=None, quote_defect=False, path=None):
    """One minute of an open position. Returns None, or the exit dict.

    pos: entry, stop, target (or None), floor (or None), trail (None | "V6a" | "V6b"), hwm.
    bid: the bid at that minute from the recorded tape, when the tape has one. A stop or a floor sells
    at the bid, never at the level that triggered it; without a bid the level is used and the caller
    counts that fallback.
    quote_defect: the quote at that moment is defective under §7 (missing, crossed, stale, wide).
    A stop or a target is a broker leg and needs no quote: the engine sends nothing, the leg triggers
    on a trade print, and the replay fills it at the level, or at the open on a gap, never at a
    "last valid bid" that can sit above the stop and flatter the loss.
    policy: "stop_first" (official, conservative) or "target_first" (the bound, report only).
    path: the trigger minute's recorded quotes, [(seconds, bid, ask, last), ...], already cut to
    the quotes after the fill on the fill bar; [] when the tape recorded none. Given, a stop or a
    floor fills at the bid of the first valid quote at or below its level (B1, `stop_fill`), and
    `bid` is not used for it. None keeps the single-bid reading for callers that have no path.

    With only a bar the inside order is unknown, so a bar that spans both levels is ambiguous.
    The official reading is the stop; the target-first reading exists to measure the size of that
    bias, and is never the published figure.
    """
    if quote_defect:
        bid = None
    stop_hit = _stop_reached(bar, pos["stop"])
    target_hit = pos.get("target") is not None and _target_reached(bar, pos["target"])
    floor_hit = pos.get("floor") is not None and _stop_reached(bar, pos["floor"])
    ambiguous = bool(stop_hit and target_hit) or bool(floor_hit and target_hit)
    if ambiguous:
        # EA-22: the bar's open is the first print of the minute, so it can tell which level came
        # first. Stop-first is the reading only "if it cannot be told" (SPEC v07 §11.4).
        down = max(pos["stop"], pos["floor"]) if floor_hit and stop_hit else (
            pos["stop"] if stop_hit else pos["floor"])
        first = _first_by_open(bar, down, pos["target"])
        if first == "target":
            stop_hit = floor_hit = False
            ambiguous = False
        elif first == "stop":
            target_hit = False
            ambiguous = False

    def at_stop(level):
        return _fill_at_stop(bar, level, bid, path)

    def at_target(level):
        return _fill_at_target(bar, level)

    def src_stop(level):
        return _stop_source(bar, level, bid, path)

    def no_quote(level):
        # with a path the question is whether the fill found a quote, not whether the one at the
        # start of the minute was usable
        if path is None:
            return bool(quote_defect)
        return src_stop(level) == "level"

    def src_target(level):
        return _target_source(bar, level)

    if target_hit and (policy == "target_first" or not (stop_hit or floor_hit)):
        return {"kind": "target", "price": at_target(pos["target"]), "ambiguous": ambiguous,
                "i": bar["i"], "priced_without_quote": bool(quote_defect),
                "fill_source": src_target(pos["target"])}
    if stop_hit and floor_hit:
        level = max(pos["stop"], pos["floor"])
        return {"kind": "stop" if level == pos["stop"] else "floor", "price": at_stop(level),
                "ambiguous": ambiguous, "i": bar["i"], "priced_without_quote": no_quote(level),
                "fill_source": src_stop(level)}
    if stop_hit:
        return {"kind": "stop", "price": at_stop(pos["stop"]), "ambiguous": ambiguous,
                "i": bar["i"], "priced_without_quote": no_quote(pos["stop"]),
                "fill_source": src_stop(pos["stop"])}
    if floor_hit:
        return {"kind": "floor", "price": at_stop(pos["floor"]), "ambiguous": ambiguous,
                "i": bar["i"], "priced_without_quote": no_quote(pos["floor"]),
                "fill_source": src_stop(pos["floor"])}
    return None


def _first_by_open(bar, stop_level, target_level):
    """"target" or "stop" when the bar's open settles which level traded first, else None.

    EA-22: a bar that opens at or above the target plus one cent traded the target with its first
    print; one that opens at or below the stop traded the stop first. Only an open between the two
    levels leaves the order inside the minute unknown.
    """
    o = bar.get("o")
    if o is None:
        return None
    if o >= float(target_level) + TICK - 1e-9:
        return "target"
    if o <= float(stop_level) + 1e-9:
        return "stop"
    return None


def _usable(event):
    """A recorded quote a market sell could have met: both sides present, not crossed, not wider
    than §7's 0.30%. Its age is its own moment, so staleness does not arise."""
    if event is None or len(event) < 3:
        return False
    bid, ask = event[1], event[2]
    if not bid or not ask or bid <= 0 or ask <= 0 or bid > ask:
        return False
    mid = (bid + ask) / 2.0
    return (ask - bid) / mid * 100.0 <= _qs.MAX_SPREAD_PCT + 1e-12


def first_bid_at_or_below(path, level):
    """The bid of the first usable quote in `path` whose bid is at or below `level`, or None."""
    for e in sorted(path or (), key=lambda e: e[0]):
        if _usable(e) and float(e[1]) <= float(level) + 1e-9:
            return float(e[1])
    return None


def stop_fill(bar, level, bid, path=None):
    """(price, source) for a stop or a floor that the bar says traded: the three cases of §8.2.

    SPEC v09 §8.2: the stop "triggers when a trade <= stop; fills at the bid at that moment, at the
    level when there is no quote, at the open on a gap".

    - "open": the bar opened at or through the level, so the first print of the minute was already
      under it, and the sell fills at that open.
    - "bid": the bid at the moment the market reached the stop. B1: which moment that is cannot be
      read from trade prints, because the tape holds none (§11.3); the bar's low only says the stop
      traded somewhere in the minute. §11.4 settles an unknown order inside a minute toward the
      stop - the stop is taken to have come first - and in the fill minute reads only prices after
      the fill. So the moment is the FIRST recorded quote in the trigger minute (after the fill, on
      the fill bar; the caller cuts the path) whose bid is at or below the level: the earliest the
      market can have sold at the stop, and the bid the market order met there. The bid at 0.5 s
      into the minute, which this used to read, is from before the fall and put the fill at the
      level every time.
    - "level": the minute has no recorded quote that reached the level (none at all, or none usable
      at or under it): the fill is the level, never a bid above it.

    path None is the old single-quote reading, kept for callers with no path: min(bid, level), or
    the level with no usable bid.
    """
    if bar["o"] <= level + 1e-9:
        return bar["o"], "open"
    if path is not None:
        hit = first_bid_at_or_below(path, level)
        if hit is not None:
            return hit, "bid"
        return level, "level"
    if bid is not None:
        return min(float(bid), float(level)), "bid"
    return level, "level"


def _stop_source(bar, level, bid, path=None):
    """"open" (the bar gapped through the level), "bid", or "level" (no usable quote).

    The same three cases _fill_at_stop prices, named so a report can count them: how often a stop
    gapped is a fact about the tape, and it is the fact that decides whether the gap rule matters
    or is a footnote.
    """
    return stop_fill(bar, level, bid, path)[1]


def _fill_at_stop(bar, level, bid, path=None):
    """Where a stop fills: the open on a gap through it, else the bid, never above the level.

    A stop is a market sell triggered by a trade at or below the level, so a bid above the level
    cannot be the price it got; taking the minute's opening bid there filled stops above their own
    trigger and flattered every loss. With no usable quote the level is the fill (§7).
    """
    return stop_fill(bar, level, bid, path)[0]


def _fill_at_target(bar, level):
    """A resting limit sell fills at the target price (SPEC v07 §7, §8), also on a gap above it.

    EA-23: the open on a gap was a better price than the specification books, and better than the
    live engine books, so every gap winner was overstated against both.
    """
    return level


def _target_source(bar, level):
    """"target_gap" when the bar opened through the target, else "target"; the price is the level."""
    return "target_gap" if bar["o"] >= level + TICK - 1e-9 else "target"


def b_exits_for_bar(bar, pos, i, ctx):
    """Account B's exits for one completed minute (§7). Returns a list of exits, in order.

    B splits the entry: the first half exits at the target, the second half's stop moves to the
    entry once that target fills, and the runner then leaves on the first of its entry stop, a
    completed candle closing below EMA9, a completed candle closing below VWAP, or the 15:50
    flatten. Candle exits are judged on the candle's close, never on a tick.

    A defective quote (§7) changes nothing for a leg at the broker: half one's stop and target are
    legs, so they fill at the level, or at the open on a gap. It changes everything for a candle
    exit, which the engine sends: the engine waits for a usable quote, for at most three completed
    candles or until 15:50, and then sells at market and classes the exit quote_defect. Minutes in
    a halt do not count toward the three.

    ctx: entry is on pos; "bid" (None when the quote is unusable), "quote_defect" (the §7 reason or
    None), "ema9" and "vwap" for this candle, "halted", and "policy". "candle_bid" and
    "candle_defect" are the quote at the candle's close plus the declared latency, which is when
    the engine can first send a candle exit (EA-24); without them the leg quote stands in.
    """
    b = pos.get("b")
    bid = None if ctx.get("quote_defect") else ctx.get("bid")
    # B1: the trigger minute's recorded quotes, for the bid at the moment a stop was reached
    path = ctx.get("stop_path")
    if not b:
        # a 1-share position is held whole, exits under A's rule, and is logged (§7)
        one = exit_for_bar(bar, pos, ctx.get("policy", "stop_first"), bid=ctx.get("bid"),
                           quote_defect=bool(ctx.get("quote_defect")), path=path)
        return [dict(one, shares=pos["shares"], rule="b_one_share")] if one else []
    outs = []
    # B5: each half carries its own entry and stop when the two orders filled apart (live's halves,
    # L7). A position opened as one order has neither, and both halves read the position's levels.
    e1, e2 = b.get("e1") or pos["entry"], b.get("e2") or pos["entry"]
    s1, s2 = b.get("s1") or pos["stop"], b.get("s2") or pos["stop"]
    own = "e1" in b
    path2 = ctx.get("stop_path2", path)
    same = abs(e1 - e2) < 1e-9 and abs(s1 - s2) < 1e-9 and path2 is path

    def _half(n, out):
        if own:
            out.update({"half": n, "half_entry": e1 if n == 1 else e2,
                        "half_stop": s1 if n == 1 else s2})
        return out

    def _stop_out(n, shares, level, kind, ambiguous, p):
        src = _stop_source(bar, level, bid, p)
        # NOQB: the same test as account A's no_quote(): with a path, whether the fill found a
        # quote; without one, whether the minute's quote was usable. B's stops and breakeven
        # runners priced at the level are counted in the report's no-quote line like A's.
        nq = (src == "level") if p is not None else bool(ctx.get("quote_defect"))
        return _half(n, {"shares": shares, "price": _fill_at_stop(bar, level, bid, p), "kind": kind,
                         "ambiguous": ambiguous, "i": i, "priced_without_quote": nq,
                         "fill_source": src})

    def _both_at_stop(ambiguous):
        """Half one at its stop; half two at its own stop if the bar reached it (one record when the
        halves share their levels, as one order did)."""
        if b["h2_open"] and same:
            out = _stop_out(1, b["h1"] + b["h2"], s1, "stop", ambiguous, path)
            out.pop("half", None)
            outs.append(out)
            b["h1_open"] = b["h2_open"] = False
            return
        outs.append(_stop_out(1, b["h1"], s1, "stop", ambiguous, path))
        b["h1_open"] = False
        if b["h2_open"] and not b.get("at_target", False) and _stop_reached(bar, s2):
            outs.append(_stop_out(2, b["h2"], s2, "stop", ambiguous, path2))
            b["h2_open"] = False

    if b["h1_open"]:
        stop_hit = _stop_reached(bar, s1)
        target_hit = pos.get("target") is not None and _target_reached(bar, pos["target"])
        if stop_hit and target_hit:
            # EA-22: the open settles the order where it can; EA-28: the target-first bound reads
            # an unsettled minute as the target, for B as for A
            first = _first_by_open(bar, s1, pos["target"])
            if first == "target" or (first is None and ctx.get("policy") == "target_first"):
                stop_hit = False
            elif first == "stop":
                target_hit = False
        if stop_hit and target_hit:
            # one minute spans both levels: the stop is read first, as everywhere else in the replay
            _both_at_stop(True)
        elif target_hit:
            outs.append(_half(1, {"shares": b["h1"], "price": _fill_at_target(bar, pos["target"]),
                                  "kind": "target", "ambiguous": False, "i": i,
                                  "fill_source": _target_source(bar, pos["target"]),
                                  "priced_without_quote": bool(ctx.get("quote_defect"))}))
            b["h1_open"] = False
            b["at_target"] = True
            # L7: the runner's stop moves to ITS OWN entry, not a blend of the two fills
            b["runner_stop"] = e2
            # the runner's stop is live from the moment the target fills: if this same bar also
            # traded down to the entry, the order inside the bar is unknown and the conservative
            # reading is the stop
            if b["h2_open"] and b["h2"] and _stop_reached(bar, e2):
                outs.append(_stop_out(2, b["h2"], e2, "breakeven runner", True, path2))
                b["h2_open"] = False
        elif stop_hit:
            _both_at_stop(False)
        elif b["h2_open"] and not same and _stop_reached(bar, s2):
            # the second half's own stop, above the first's, reached on its own
            outs.append(_stop_out(2, b["h2"], s2, "stop", False, path2))
            b["h2_open"] = False
        return outs
    if not b["h2_open"]:
        return outs
    if not b.get("at_target", b.get("runner_stop") is not None):
        # B5: a second half whose first half never reached its target is not a runner. It holds its
        # own stop leg and nothing else: no target, no candle exit (live gates the runner on the
        # first half's target)
        if _stop_reached(bar, s2):
            outs.append(_stop_out(2, b["h2"], s2, "stop", False, path2))
            b["h2_open"] = False
            b["wait"] = None
        return outs
    # ---- the runner
    level = b.get("runner_stop") or e2
    if _stop_reached(bar, level):
        outs.append(_stop_out(2, b["h2"], level,
                              "breakeven runner" if level >= e2 - 1e-9 else "stop", False, path2))
        b["h2_open"] = False
        b["wait"] = None
        return outs
    if ctx.get("halted"):
        # a halted minute decides nothing and does not count toward the three-candle bound (§7)
        return outs
    reason = None
    if ctx.get("ema9") is not None and bar["c"] < ctx["ema9"]:
        reason = "ema9"
    elif ctx.get("vwap") is not None and bar["c"] < ctx["vwap"]:
        reason = "vwap"
    wait = b.get("wait")
    if reason is None:
        b["wait"] = None                 # the candle no longer says to leave: the wait is over
        return outs
    # EA-24: the candle exit is decided on the completed candle, so its quote is the one at the
    # candle's close plus the latency, not the bid from the start of the minute
    if "candle_bid" in ctx or "candle_defect" in ctx:
        c_defect, c_bid = ctx.get("candle_defect"), ctx.get("candle_bid")
    else:
        c_defect, c_bid = ctx.get("quote_defect"), ctx.get("bid")
    if c_defect:
        if wait is None:
            wait = b["wait"] = {"since_i": i, "candles": 1, "reason": reason,
                                "defect_reason": c_defect}
        else:
            wait["candles"] += 1
            wait["reason"] = reason
            wait["defect_reason"] = c_defect
        if wait["candles"] < 3:
            return outs
        # three completed candles without a usable quote: sell at market, class quote_defect
        outs.append(_half(2, {"shares": b["h2"], "price": bar["c"], "kind": "quote-defect",
                              "defect_of": "b_runner_%s" % wait["reason"],
                              "defect_reason": wait["defect_reason"], "waited_candles": wait["candles"],
                              "ambiguous": False, "i": i}))
        b["h2_open"] = False
        b["wait"] = None
        return outs
    # a usable quote: the engine sells at market now, on the candle that said to leave
    price = float(c_bid) if c_bid is not None else bar["c"]
    outs.append(_half(2, {"shares": b["h2"], "price": price, "kind": "b_runner_%s" % reason,
                          "ambiguous": False, "i": i}))
    b["h2_open"] = False
    b["wait"] = None
    return outs


def update_trail(pos, bar):
    """V6a / V6b: the floor only moves up, once a trade prints through the trigger.

    B7 (§8.1, §8.2): the floor is a price, so the first floor and every floor after it are rounded to
    the cent by the one shared half-up function, as live rounds its floor and its trail.
    """
    trigger = half_up_cent(pos["entry"] * (1.0130 if pos["trail"] == "V6a" else 1.0065))
    hwm = max(pos.get("hwm") or pos["entry"], bar["h"])
    pos["hwm"] = hwm
    if hwm >= trigger - 1e-9:
        floor = half_up_cent(max(trigger, pos["entry"] + 0.60 * (hwm - pos["entry"])))
        pos["floor"] = max(pos.get("floor") or 0.0, floor)
    return pos


class BookSpec:
    """One virtual book: a whole account with its own rules (§8)."""

    def __init__(self, name, exits="A", widened=False, size_pct=20.0, stop_mode="pct", trail=None):
        self.name = name
        self.exits = exits            # "A" (stop + target), "hold" (stop, no target), trail books
        self.widened = widened
        self.size_pct = size_pct
        self.stop_mode = stop_mode    # "pct" (0.65%) or "atr" (V2: k x ATR14 5-minute)
        self.trail = trail

    def __repr__(self):
        return "BookSpec(%s)" % self.name


BOOKS = [
    BookSpec("V0"),
    BookSpec("V1"),
    BookSpec("V2", stop_mode="atr"),
    BookSpec("V3", exits="hold"),
    BookSpec("V4", exits="hold", stop_mode="atr"),
    BookSpec("V5", widened=True),
    BookSpec("V6a", exits="trail", trail="V6a"),
    BookSpec("V6b", exits="trail", trail="V6b"),
]

# Account B is not a book: §7 defines it as the second paper account, the same signals and entry
# timing as A with a different exit. §11.5 asks for the result per account beside the per-book
# table, so it is run as an account of its own rather than mixed into the eight declared books.
B_ACCOUNT = BookSpec("B", exits="B")
ACCOUNTS = [B_ACCOUNT]


def all_books():
    """The eight declared books plus account B. The CLI runs this list; a bare BOOKS run is a book
    study with no account B in it."""
    return list(BOOKS) + list(ACCOUNTS)

def _second_half_age_limit():
    """B5: live's `data.second_half_max_quote_age_sec` (monday/config.json), falling back as live does to
    `max_quote_age_sec`, then 5 s."""
    import json as _json
    import os as _os
    try:
        cfg = _json.load(open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                                            "config.json")))
    except Exception:                       # noqa: BLE001 - no config is the session default
        cfg = {}
    data = cfg.get("data") if isinstance(cfg.get("data"), dict) else {}
    for key in ("second_half_max_quote_age_sec", "max_quote_age_sec"):
        try:
            v = float(data.get(key, cfg.get(key)))
            if v > 0:
                return v
        except (KeyError, TypeError, ValueError):
            continue
    return 5.0


SECOND_HALF_MAX_QUOTE_AGE_S = _second_half_age_limit()
SLIP_BPS = 2.0            # 0.02% per execution, as the live config charges it
CASH_GUARD_PCT = 98.0     # the account's cash guard: it never spends below this share of its start
COMMISSION_PER_SHARE = 0.005
STOP_PCT = 0.0065
TARGET_PCT = 0.0130
COOLDOWN_MIN = 30
FLAT_MINUTE = 379          # the bar whose close is 15:50 (bar i closes at 09:30 + i + 1)


class BookAccount:
    """A book's own slots, cash, cooldown, stop ban and daily stop."""

    def __init__(self, spec, start=100000.0, max_positions=2, deployment_pct=40.0, daily_stop_pct=2.0,
                 session=None):
        self.spec = spec
        # D1 (the owner's decision of 15 December 2026, decision 34): every record a position closes
        # carries the id of the entry that opened it, so the report counts one trade per entry
        # signal however many records B's halves leave. The session makes the id unique over a run.
        self.session = session
        self.entries_opened = 0
        self.start = start
        self.cash = start
        self.realized = 0.0
        self.positions = {}
        self.max_positions = max_positions
        self.deployment_pct = deployment_pct
        self.daily_stop = start * (1 - daily_stop_pct / 100.0)
        self.halted = False
        self.cooldown_until = {}
        self.banned = set()
        self.trades = []
        self.working = None

    # -- marks
    def equity(self, marks):
        val = self.cash
        for sym, p in self.positions.items():
            px = marks.get(sym)
            val += p["shares"] * (px if px is not None else p["entry"])
        return val

    def at_market(self, marks):
        return sum(p["shares"] * (marks.get(s, p["entry"])) for s, p in self.positions.items())

    def free_slots(self):
        return self.max_positions - len(self.positions) - (1 if self.working else 0)

    def can_enter(self, sym, minute, marks):
        if self.halted or sym in self.banned or sym in self.positions:
            return False, "banned" if sym in self.banned else ("halted" if self.halted else "held")
        if self.free_slots() <= 0:
            return False, "slots"
        if self.cooldown_until.get(sym, -1) > minute:
            return False, "cooldown"
        # EA-12: the cap is the same headroom the live account uses, through the same function. It used
        # to be a wall here and a shrink there, so the replay refused entries the engine took.
        _qty, _notional, why = sizing.size(
            self.equity(marks), self.at_market(marks), self.cash, marks.get(sym) or self.start,
            position_pct=self.spec.size_pct, deployment_pct=self.deployment_pct,
            start_capital=self.start)
        if why:
            return False, why
        return True, None

    def size(self, entry_price, marks, cash_guard_pct=CASH_GUARD_PCT):
        """Shares for one entry: the book's position size, capped by the cash guard.

        The guard is the account's own rule (config cash_guard_pct), not a bare floor(cash/price):
        an account may not spend down to zero, and sizing on the fill price is what the order pays.
        """
        # EA-12: one rule, shared with the live account. The cash guard is the account's own rule, not a
        # bare floor(cash/price): it never spends below the guard's share of the start capital.
        qty, _notional, _why = sizing.size(
            self.equity(marks), self.at_market(marks), self.cash, entry_price,
            position_pct=self.spec.size_pct, deployment_pct=self.deployment_pct,
            cash_guard_pct=cash_guard_pct if cash_guard_pct is not None else CASH_GUARD_PCT,
            start_capital=self.start)
        return qty

    # -- trades
    def open(self, sym, price, shares, stop, target, minute, meta=None, bar=None, halves=None):
        # SPEC 2.7: commission AND 0.02% slippage per execution, both sides. The entry pays it too:
        # a resting limit that fills does not fill at the mid, and charging it one way was worth about
        # $4 a trade on a $20k position, all of it in the books' favour.
        if self.spec.exits == "B" and halves is not None:
            pos = self._open_halves(sym, target, minute, meta, bar, halves)
            pos["entry_id"] = self._entry_id(sym, minute)
            return pos
        entry_px = paid_price(price)
        entry_slip = slip_cost(entry_px, shares)
        cost = entry_px * shares + COMMISSION_PER_SHARE * shares + entry_slip
        self.cash -= cost
        pos = {"symbol": sym, "entry": entry_px, "fill_price": price, "shares": shares,
               "entry_slip": entry_slip, "stop": stop, "target": target,
               "floor": None, "trail": self.spec.trail, "hwm": price,
               "entry_minute": minute, "entry_bar": bar, "risk_ps": entry_px - stop,
               "risk": (entry_px - stop) * shares, "meta": meta or {}}
        if self.spec.exits == "B":
            # §7: the entry is split in two and an odd share goes to the second half; a 1-share
            # position is held whole under A's rule and is logged
            h1 = int(shares) // 2
            pos["b"] = ({"h1": h1, "h2": int(shares) - h1, "h1_open": True, "h2_open": True,
                         "runner_stop": None, "wait": None} if int(shares) >= 2 else None)
        pos["entry_id"] = self._entry_id(sym, minute)
        self.positions[sym] = pos
        return pos

    def _entry_id(self, sym, minute):
        """The entry's own id: the session, the book, the symbol, the entry minute and the count."""
        self.entries_opened += 1
        return "%s %s %s@%s #%d" % (self.session or "-", self.spec.name, sym, minute,
                                    self.entries_opened)

    def _open_halves(self, sym, target, minute, meta, bar, halves):
        """B5: account B's two orders, each filled on its own (monday/accounts.py `enter`).

        halves: ((shares, fill, stop), (shares, fill, stop)); a half that did not fill has 0 shares.
        Each half is levelled from its own fill (§6.4); only the first half has a target, and a second
        half whose first never filled is a stop-only position (§7.2).
        """
        (n1, p1, s1), (n2, p2, s2) = halves
        n1, n2 = int(n1 or 0), int(n2 or 0)
        e1 = paid_price(p1) if n1 else None
        e2 = paid_price(p2) if n2 else None
        shares = n1 + n2
        gross = (e1 * n1 if n1 else 0.0) + (e2 * n2 if n2 else 0.0)
        entry_slip = (slip_cost(e1, n1) if n1 else 0.0) + (slip_cost(e2, n2) if n2 else 0.0)
        self.cash -= gross + COMMISSION_PER_SHARE * shares + entry_slip
        risk = ((e1 - s1) * n1 if n1 else 0.0) + ((e2 - s2) * n2 if n2 else 0.0)
        pos = {"symbol": sym, "entry": gross / shares, "fill_price": p1 if n1 else p2,
               "shares": shares, "entry_slip": entry_slip, "stop": s1 if n1 else s2,
               "target": target if n1 else None, "floor": None, "trail": self.spec.trail,
               "hwm": p1 if n1 else p2, "entry_minute": minute, "entry_bar": bar,
               "risk_ps": risk / shares, "risk": risk, "meta": meta or {},
               "b": {"h1": n1, "h2": n2, "h1_open": bool(n1), "h2_open": bool(n2),
                     "runner_stop": None, "wait": None, "at_target": False,
                     "e1": e1, "e2": e2, "s1": s1 if n1 else None, "s2": s2 if n2 else None}}
        self.positions[sym] = pos
        return pos

    def close(self, sym, price, minute, kind, ambiguous=False, i=None, extra=None):
        """Close the whole position, or the remaining part of it."""
        return self.close_part(sym, price, minute, kind, self.positions[sym]["shares"],
                               ambiguous=ambiguous, i=i, extra=extra)

    def close_part(self, sym, price, minute, kind, shares, ambiguous=False, i=None, extra=None,
                   entry=None, stop=None):
        """Close `shares` of a position and record the trade.

        Every trade record carries the entry price, the stop after rounding and the quantity, so
        item 15f (R, and the mean dollars at risk) is computable from the log afterwards without
        re-running the replay. B5: `entry` and `stop` name the half being closed when B's two halves
        filled at their own prices; its P&L, costs and risk are that half's own.
        """
        pos = self.positions[sym]
        shares = float(shares)
        if shares <= 0:
            return None
        open_shares = float(pos["shares"])
        frac = shares / open_shares if open_shares else 1.0
        own = entry is not None
        entry_px = float(entry) if own else pos["entry"]
        stop_px = float(stop) if (own and stop is not None) else pos["stop"]
        entry_slip = slip_cost(entry_px, shares) if own else pos.get("entry_slip", 0.0) * frac
        exit_slip = slip_cost(price, shares)
        proceeds = price * shares - COMMISSION_PER_SHARE * shares - exit_slip
        self.cash += proceeds
        pnl = ((price - entry_px) * shares - 2 * COMMISSION_PER_SHARE * shares
               - entry_slip - exit_slip)
        self.realized += pnl
        risk = (entry_px - stop_px) * shares if own else pos["risk"] * frac
        trade = {
            "book": self.spec.name, "symbol": sym, "entry_id": pos.get("entry_id"),
            "entry": entry_px, "exit": price,
            "shares": shares, "stop": stop_px, "target": pos.get("target"),
            "costs": {"commission": 2 * COMMISSION_PER_SHARE * shares,
                      "slippage": entry_slip + exit_slip},
            "entry_minute": pos["entry_minute"],
            "exit_minute": minute, "entry_bar": pos.get("entry_bar"), "exit_bar": i,
            "kind": kind, "pnl": pnl, "risk": risk, "r": pnl / (risk or 1e-9),
            # MR2: the before-cost result from the same entry the P&L uses - a B half's own fill
            "gross": (price - entry_px) * shares,
            "ambiguous": bool(ambiguous), "exit_i": i,
            "offset_cents": pos["meta"].get("offset_cents"),
            "offset_bps": pos["meta"].get("offset_bps"),
            "offset_over_r": (pos["meta"].get("offset") or 0.0) / (pos["risk_ps"] or 1e-9),
            "below_33_33": pos["meta"].get("below_33_33"),
        }
        if extra:
            trade.update(extra)
        pos["shares"] = open_shares - shares
        pos["entry_slip"] = pos.get("entry_slip", 0.0) - entry_slip
        pos["risk"] = pos["risk"] - risk
        b = pos.get("b")
        if own and b and "e1" in b and pos["shares"] > 1e-9:
            # what is left is the open half: the daily stop and the flatten close it at its own entry
            left = [(b["h1"], b["e1"], b["s1"]) if b["h1_open"] else None,
                    (b["h2"], b["e2"], b["s2"]) if b["h2_open"] else None]
            left = [h for h in left if h]
            if len(left) == 1:
                pos["entry"], pos["stop"] = left[0][1], left[0][2]
        if pos["shares"] <= 1e-9:
            self.positions.pop(sym, None)
        self.trades.append(trade)
        self.cooldown_until[sym] = minute + COOLDOWN_MIN
        # the owner's decision, 2026-12-12: a runner that exits at its entry is breakeven, not a stop. The
        # ban is for the original -0.65% stop only; the cooldown still applies to every exit.
        breakeven = abs(price - entry_px) <= TICK + 1e-9
        trade["breakeven"] = bool(breakeven)
        if kind == "stop" and not breakeven:
            self.banned.add(sym)          # no re-entry after a real stop (§4)
        return trade


def parameter_missing(spec, k):
    """"atr_mult" when this book needs k and has none, else None.

    SPEC v09 §8.4: "A book with `stop: "atr"` and no multiplier takes no entries. It logs
    `book_parameter_missing` and returns before the entry loop until the calibration produces k. A
    null multiplier never means 1.0." The replay's engine asks this before the entry loop, as live
    (monday/books.py on_minute) does, so `stop_for` below is never reached for such a book.
    """
    if getattr(spec, "stop_mode", None) == "atr" and not k:
        return "atr_mult"
    return None


def stop_for(spec, entry, atr=None, k=None):
    """The stop from the price actually paid, rounded to the cent (the owner's decision, 2026-12-12).

    An ATR book with no k is not given the 0.65% stop by the entry path: `parameter_missing` keeps
    it out of the entries first (§8.4). The fallback below stays for a name whose ATR is not
    available, which is what live does with a multiplier and no ATR.
    """
    if spec.stop_mode == "atr" and atr and k:
        return _to_cent(entry - k * atr)
    return _to_cent(entry * (1 - STOP_PCT))


def paid_price(fill):
    """The real execution price of a fill.

    the owner's decision, 2026-12-12: slippage is a separate cost line, never a change to the execution
    price, because a limit order can never fill above its limit. The price paid is the fill; the
    0.02% is charged as its own line in the trade's costs and in the P&L.
    """
    return float(fill)


def slip_cost(price, shares):
    """The slippage line: 0.02% of the notional, charged per execution."""
    return abs(float(price) * float(shares)) * (SLIP_BPS / 1e4)


def _to_cent(x):
    """A placeable price: whole cents, half up. 127.4354 is not a limit anyone can send."""
    return half_up_cent(x)


def target_for(spec, entry):
    """The target from the price actually paid, rounded to the cent.

    the owner's decision, 2026-12-12: "the stop and target should be computed from the execution price, I
    want them from the execution." This supersedes the export's decision-ask anchoring for the books.
    """
    if spec.exits == "hold" or spec.trail:
        return None
    return _to_cent(entry * (1 + TARGET_PCT))
