"""The paired per-entry ledger: one record per real entry, both exit rules on the same trade.

Why it exists: comparing account A's total with account B's total does not measure the exit rule,
because the two accounts diverge (B's runner holds a slot A has free, so A can take a trade B
cannot). The ledger removes that: for one entry it walks the same minute series twice, once under
A's rule (whole position out at the target, the stop, or 15:50) and once under B's rule (half at the
target, then the runner out at the entry-price stop, a one-minute close below EMA9, a close below
VWAP, or 15:50). Both paths start from the same decision ask, so the difference between them is the
exit rule and nothing else.

The path is evaluated minute by minute while the trade is live and written as one record when both
paths are complete. The record carries the actual fills of both accounts beside the evaluated paths:
the evaluation is the measurement, the fills are the evidence of what the broker did.
"""
import json

from .signals import round_half_up

# An exit price that came from a FALLBACK rather than from a quote: the level with no usable quote, the
# bar's open with no quote, or - the harshest - the entry, when the trade never saw a quote at all. A
# pair priced this way can publish a difference of exactly 0.00 between the two paths, and that zero is
# not the two paths agreeing; it is neither of them having been priced. Counted, never hidden.
UNPRICED = "no quote"


def unpriced_exits(exits):
    return [x for x in (exits or []) if UNPRICED in str(x.get("fill_source") or "")]


class PairedLedger:
    LOG = "paired.jsonl"

    def __init__(self, cfg, chain, log, now_fn):
        self.cfg = cfg
        self.chain = chain
        self.log = log
        self.now_fn = now_fn
        self.open = {}
        # pairs written tonight whose exits came from a fallback rather than a quote
        self.unpriced_pairs = 0

    def register(self, sym, decision_ask, qty, rank, t_in, stop, target, fill_a=None, fill_b=None,
                 order_a=None, order_b=None, entry_bar_ts=None):
        key = "%s-%s" % (sym, t_in.replace(":", "").replace(" ", "-"))
        rec = {"trade_id": key, "symbol": sym, "rank": rank, "qty": qty,
               "entry": float(decision_ask), "stop": round_half_up(float(stop)),
               "target": round_half_up(float(target)),
               "t_in": t_in, "fill_a": fill_a, "fill_b": fill_b, "order_a": order_a, "order_b": order_b,
               # A2B-36: the minute that had already closed when this trade was decided. Its low is
               # older than the order, so it cannot be the print that stopped the trade out.
               "entry_bar_ts": entry_bar_ts,
               "path": [], "a": {"open": True, "exits": []},
               "b": ({"open": True, "first_open": False, "second_open": True, "whole": True,
                      "qty_first": 0, "qty_second": int(qty),
                      "second_stop": round_half_up(float(stop)), "at_target": False, "exits": []}
                     if int(qty) < 2 else
                     # A2B-39: §7 gives a one-share B position A's whole-position rule. Splitting it
                     # left a zero-share "first half" and a runner holding the only share, which then
                     # ran to breakeven and to the candle exits instead of taking its target.
                     {"open": True, "first_open": True, "second_open": True,
                      "qty_first": int(qty) // 2, "qty_second": int(qty) - int(qty) // 2,
                      "second_stop": round_half_up(float(stop)), "at_target": False, "exits": []})}
        self.open[key] = rec
        self.chain.append(self.LOG, {"kind": "paired_entry", "trade_id": key, "symbol": sym,
                                     "entry": rec["entry"], "stop": rec["stop"], "target": rec["target"],
                                     "qty": qty, "fill_a": fill_a, "fill_b": fill_b})
        return rec

    def observe(self, sym, minute, bid, last, ema9, vwap, force_flat=False, close=None,
                bar_open=None, bar_low=None, bar_high=None, bar_ts=None):
        """Advance every open trade on `sym` by one minute. Returns the records that closed.

        Every stop triggers on the last TRADE, not on the bid: a wide bid on a quiet minute is a
        quote, not a stop (SPEC v06 §7, §8). EMA9 and VWAP are judged on the close of the last
        completed one-minute candle, never on a tick that passes through them (§7). The exit price
        is still the bid, because the sell goes out at the market.
        """
        done = []
        # The trigger is a trade print, so a minute's LOW and HIGH decide it, not the single last
        # trade: a stop the low touched and the close recovered from is still a stop (SPEC v06 §7).
        # The fill follows CL-15: the bar's open when it gapped through the level, else the bid, else
        # the level. `bar_*` are optional so a caller with only a last trade still works, and the
        # record says which source was used.
        lo = float(bar_low) if bar_low is not None else last
        hi = float(bar_high) if bar_high is not None else last
        for key, rec in list(self.open.items()):
            if rec["symbol"] != sym:
                continue
            # A2B-36: the bar that had already closed before the order was sent cannot decide the
            # order's exit. §7's ambiguous fill minute is a bar the order was IN; this is a bar whose
            # low was printed before the trade existed, and reading it closes trades at a price the
            # trade never saw. Skipped whole, so the path does not carry the pre-entry minute either.
            if bar_ts and rec.get("entry_bar_ts") and str(bar_ts) <= str(rec["entry_bar_ts"]):
                continue
            # A2B-38: a missing bid used to skip the whole minute, so a bar whose low went through
            # the stop tested nothing and the trade stayed open. The trigger is the bar's low; the
            # bid is only the PRICE, and §7 CL-15 says what to do when it is missing.
            rec["path"].append({"t": minute, "bid": round(float(bid), 2) if bid else None,
                                "ema9": round(float(ema9), 2) if ema9 else None,
                                "vwap": round(float(vwap), 2) if vwap else None})
            a = rec["a"]
            if a["open"]:
                rule = None
                if lo and lo <= rec["stop"]:
                    rule = "stop"
                elif hi and hi >= round(float(rec["target"]) + 0.01, 2):
                    rule = "target"          # a trade a cent through, not a bid at the level
                elif force_flat:
                    rule = "time"
                if rule:
                    a["open"] = False
                    px, src = self._fill(rule, rec, bid, bar_open, None)
                    a["exits"].append({"t": minute, "px": px, "qty": rec["qty"], "rule": rule,
                                       "fill_source": src})
            b = rec["b"]
            if b["first_open"]:
                if lo and lo <= rec["stop"]:
                    self._b_exit(rec, "first", bid, "stop", minute, bar_open=bar_open)
                elif hi and hi >= round(float(rec["target"]) + 0.01, 2):
                    # EA-47: the trigger is a trade print, so the minute's HIGH decides it for both
                    # halves. A used the high and B the last print, so on a bar that traded a cent
                    # through the target and closed back below it A closed at the target and B's first
                    # half stayed open - and the ledger reported the difference as an A-versus-B
                    # finding. The file already states the rule for stops: a trade that touched the
                    # level is a touch.
                    self._b_exit(rec, "first", round(float(rec["target"]), 2), "target", minute)
                    b["at_target"] = True
                    b["second_stop"] = rec["entry"]
                elif force_flat:
                    self._b_exit(rec, "first", bid, "time", minute)
            if b["second_open"]:
                if b.get("whole"):
                    # A2B-39: one share, A's whole-position rule: the target takes it out whole, the
                    # original stop covers it, and there is no runner - so no breakeven and no candle
                    # exit, which are the two rules that only make sense for a second half.
                    # W4, §7.6: a missing low or high (no bar, no last trade) triggers nothing
                    if hi and hi >= round(float(rec["target"]) + 0.01, 2):
                        self._b_exit(rec, "second", round(float(rec["target"]), 2), "target", minute)
                    elif lo and lo <= rec["stop"]:
                        # A2B-37: the same gap argument as the split runner's stop below - one share
                        # is one whole position and it is exposed to the same gap.
                        self._b_exit(rec, "second", bid, "stop", minute, bar_open=bar_open)
                    elif force_flat:
                        self._b_exit(rec, "second", bid, "time", minute)
                elif b["at_target"]:
                    if last and last <= b["second_stop"]:
                        self._b_exit(rec, "second", bid, "breakeven", minute)
                    elif close and ema9 and close < ema9:
                        self._b_exit(rec, "second", bid, "close_below_ema9", minute)
                    elif close and vwap and close < vwap:
                        self._b_exit(rec, "second", bid, "close_below_vwap", minute)
                    elif force_flat:
                        self._b_exit(rec, "second", bid, "time", minute)
                elif lo and lo <= rec["stop"]:
                    # FIX 10: B's runner used the closing print here while A's half used the minute's
                    # low, and the file's own comment two dozen lines above states the rule - "a stop
                    # the low touched and the close recovered from is still a stop (SPEC v06 §7)".
                    # The replay already does it this way (monday/replay/books.py, b_exits_for_bar,
                    # uses the bar's low), so live and replay disagreed on exactly this minute and
                    # every B number measured in a replay was measured on a rule the live ledger did
                    # not run. The two agree now, in the direction the replay already measured.
                    # A2B-37: and the gap open reaches this half too. It was passed to A and to the
                    # first half and not here, so on a gap all of A's shares and half of B's filled at
                    # the open while the other half filled at the bid - 10 shares at entry 100, stop
                    # 99.35, gap open 95 and bid 99 lost A 50 and B 30, a 20 difference on identical
                    # exposure that is nothing but the missing argument.
                    self._b_exit(rec, "second", bid, "stop", minute, bar_open=bar_open)
                elif force_flat:
                    self._b_exit(rec, "second", bid, "time", minute)
            if not a["open"] and not b["first_open"] and not b["second_open"]:
                rec_out = self._finish(rec, minute)
                if rec_out is not None:
                    done.append(rec_out)
        return done

    def _fill(self, rule, rec, bid, bar_open, level):
        """CL-15: the target fills at the target; a stop fills at the bar's open on a gap, else the bid,
        else the level. It never fills above the level."""
        if rule == "target":
            return round(float(rec["target"]), 2), "the target price"
        if rule == "time":
            # EA-46: a time exit is not a stop. It used to fall through to the stop branch and be
            # booked at min(bid, stop) - a position up 1% at 15:50 was recorded as a 0.65% loss - while
            # B's half, in the same file, priced its time exit at the bid. The sell goes out at the
            # market, so the bid is the price for both halves.
            if bid:
                return round(float(bid), 2), "the bid"
            if bar_open:
                return round(float(bar_open), 2), "the bar's open (no quote)"
            return self._time_price(rec, bid)
        stop_level = float(level if level is not None else rec["stop"])
        if bar_open is not None and float(bar_open) <= stop_level:
            return round(min(float(bar_open), stop_level), 2), "the bar's open (a gap through the level)"
        if bid:
            return round(min(float(bid), stop_level), 2), "the bid"
        return round(stop_level, 2), "the level (no quote)"

    def _b_exit(self, rec, half, bid, rule, minute, bar_open=None):
        b = rec["b"]
        qty = b["qty_first"] if half == "first" else b["qty_second"]
        # the same fill rule as the books: the target at its own price, a stop at the bar's open on a
        # gap, else the bid, else the level, and never above the level
        if rule == "target":
            px, src = round(float(rec["target"]), 2), "the target price"
        elif rule in ("stop", "breakeven"):
            level = float(rec["entry"]) if rule == "breakeven" else float(rec["stop"])
            px, src = self._fill("stop", dict(rec, stop=level), bid, bar_open, level)
        else:
            px, src = self._time_price(rec, bid)
        b["exits"].append({"t": minute, "px": px, "qty": qty, "rule": rule, "half": half,
                           "fill_source": src})
        if half == "first":
            b["first_open"] = False
        else:
            b["second_open"] = False

    def _time_price(self, rec, bid):
        """Where a time exit is priced when there is no usable quote (A2B-38).

        The bid, else the last observed bid in this record's own path - a quote that was really there,
        not a price invented for the occasion - and only then the entry, which is the one price the
        record is certain of. §7 CL-15 has a fallback ladder for a stop; a time exit is a market sell
        and its ladder is the quotes this trade saw.
        """
        if bid:
            return round(float(bid), 2), "the bid"
        for p in reversed(rec.get("path") or []):
            if p.get("bid"):
                return round(float(p["bid"]), 2), "the last observed bid"
        return round(float(rec["entry"]), 2), "the entry (no quote was ever seen)"

    def _finish(self, rec, minute):
        entry = rec["entry"]
        # A2B-38: an empty exit set cannot establish a flat result. This used to publish 0.00 for both
        # paths when a record reached completion with no exits recorded - the forced close did that to
        # every open trade - and drop the record, so the exposure it stood for vanished from the log
        # and from the open count in the same call. A record that cannot say what it closed is refused
        # and left open, where `summary` still shows it.
        if not rec["a"]["exits"] or not rec["b"]["exits"]:
            self.chain.append(self.LOG, {"kind": "paired_result_refused", "trade_id": rec["trade_id"],
                                         "symbol": rec["symbol"], "t": minute,
                                         "a_exits": len(rec["a"]["exits"]),
                                         "b_exits": len(rec["b"]["exits"]),
                                         "rule": "an empty exit set cannot establish a flat result"})
            return None
        a_pnl = sum((x["px"] - entry) * x["qty"] for x in rec["a"]["exits"])
        b_pnl = sum((x["px"] - entry) * x["qty"] for x in rec["b"]["exits"])
        # A2B-38 follow-up: how many of this pair's exits were priced from a fallback. A record with
        # every exit unpriced is a pair that was never priced, and its difference is not agreement.
        unpriced = unpriced_exits(rec["a"]["exits"]) + unpriced_exits(rec["b"]["exits"])
        if unpriced:
            self.unpriced_pairs += 1
        out = {"kind": "paired_result", "trade_id": rec["trade_id"], "symbol": rec["symbol"],
               "rank": rec["rank"], "entry": entry, "stop": rec["stop"], "target": rec["target"],
               "qty": rec["qty"], "t_in": rec["t_in"], "t_out": minute,
               "fill_a": rec["fill_a"], "fill_b": rec["fill_b"],
               "a": {"exits": rec["a"]["exits"], "pnl": round(a_pnl, 2)},
               "b": {"exits": rec["b"]["exits"], "pnl": round(b_pnl, 2)},
               "difference_b_minus_a": round(b_pnl - a_pnl, 2),
               "unpriced_exits": len(unpriced),
               "unpriced_rule": "an exit priced from a fallback rather than a quote; a pair whose exits "
                                "are all unpriced was never priced, and its difference is not agreement",
               "minutes": len(rec["path"]), "path": rec["path"],
               "note": "both paths evaluated on the same minute series from the same decision ask"}
        self.chain.append(self.LOG, out)
        self.open.pop(rec["trade_id"], None)
        return out

    def force_close_all(self, minute):
        """The close: every leg still open leaves at the market, then the record is written.

        A2B-38: this called `_finish` on every open record and closed nothing, so a record whose legs
        were still open published two empty exit lists and a 0.00 difference and was popped from
        `open` - the exposure erased at zero P&L rather than reported. A forced close is a time exit
        for each leg that is still open, priced by `_time_price`.
        """
        out = []
        for rec in list(self.open.values()):
            bid = rec["path"][-1].get("bid") if rec.get("path") else None
            a, b = rec["a"], rec["b"]
            if a["open"]:
                px, src = self._time_price(rec, bid)
                a["exits"].append({"t": minute, "px": px, "qty": rec["qty"], "rule": "time",
                                   "fill_source": src})
                a["open"] = False
            for half, key in (("first", "first_open"), ("second", "second_open")):
                if b.get(key):
                    self._b_exit(rec, half, bid, "time", minute)
            done = self._finish(rec, minute)
            if done is not None:
                out.append(done)
        return out

    def summary(self):
        return {"open": len(self.open), "unpriced_pairs": self.unpriced_pairs,
                "open_trades": [{"trade_id": k, "symbol": v["symbol"], "minutes": len(v["path"])}
                                for k, v in self.open.items()]}
