#!/usr/bin/env python3
"""The shadow book: signals on names ranked 101 to 190, recorded live.

CHANGE 2026-12-12, on his instruction through the build agent: account A's virtual leg no longer
exits below the session VWAP. The rules document (v01 section 2.8) removed the VWAP exit from
account A and kept it only on account B's runner after the target, and the shadow book must track
each account's approved rules. Until this change the A leg exited on `below_vwap`, which would have
measured a rule the real account A does not run. B's runner keeps the VWAP exit. No other line
changed.

His definition of 2026-12-11 17:38 ET, and the reason this is a separate module rather than a
variation of the entry path: a shadow trade never touches cash, positions, equity or the broker.
It is a record of what a signal would have done, written at the moment the decision was made, and
it must never be reconstructed from the log afterwards.

What is recorded for every signal on a name ranked 101 to 190 that met all seven conditions on that
same minute:

  the time, the stock, its liquidity rank, and the value of each of the seven conditions;
  its strength against QQQ, and its rank against the real signals at that same minute;
  the slot state at that moment, free or full;
  whether it would have won a slot: yes if a slot was free and it was the strongest, or if it was
  stronger than the real signal that took the slot;
  its virtual outcome: entry by the books' own model (SH3, SPEC v10 §8.2: the §6 limit on the §4.4
  decision ask, arriving 500 ms after it is sent and resting for the entry window; unfilled, it is a
  missed shadow trade), stop and target by the same calculation from the fill, tracked to exit under account A's rules and under account B's rules, so each shadow
  trade yields both results. Logged live, never reconstructed;
  the same constraints as the real book: the 30-minute cooldown, no entry after a real stop, and
  one open shadow position per stock.

The daily report adds: the count of these signals, how many would have won a slot, and their
virtual result before and after costs.
"""
import csv
import json
import os
from datetime import datetime, timedelta

try:                                        # imported as monday.shadow
    from . import signals
    from . import sizing
    from .marketdata import decision_time, decision_view, parse_iso
    # SH3: the books' own §6 limit and the same 500 ms arrival, imported rather than copied
    from .books import book_entry_limit, ORDER_ARRIVAL_S
except ImportError:                          # imported as a top-level module by the engine's wiring
    import signals
    import sizing
    from marketdata import decision_time, decision_view, parse_iso
    from books import book_entry_limit, ORDER_ARRIVAL_S

RANK_MIN, RANK_MAX = 101, 190

# His rule 2, 2026-12-12, the same bound the engine puts on its own candle exits: a candle exit whose
# quote is defective waits this many candles, or until 15:50, whichever comes first, then sells at
# market and is classified quote defect. GR-23 gives the shadow the same bound.
QUOTE_DEFECT_MAX_CANDLES = 3


# ---------------------------------------------------------------- the pool and its ranks
def load_ranks(cfg=None, path=None):
    """symbol -> liquidity rank, from the approved pool CSV or from config["shadow_ranks"].

    The pool file is the one the universe build writes: rank,ticker,company,adtv_usd_20d,...
    No ranks means no shadow book: an unranked name is neither tradable nor shadow, and saying so
    is better than guessing which hundred are which.
    """
    cfg = cfg or {}
    direct = cfg.get("shadow_ranks") or {}
    if direct:
        return {str(k).upper(): int(v) for k, v in direct.items()}
    path = path or cfg.get("universe_pool_csv")
    if not path or not os.path.exists(path):
        return {}
    ranks = {}
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                ranks[str(row["ticker"]).strip().upper()] = int(row["rank"])
            except (KeyError, TypeError, ValueError):
                continue
    return ranks


def is_shadow(ranks, sym):
    r = ranks.get(sym)
    return r is not None and RANK_MIN <= r <= RANK_MAX


def is_tradable(ranks, sym):
    r = ranks.get(sym)
    return r is not None and 1 <= r <= RANK_MIN - 1


# ---------------------------------------------------------------- costs
def costs(entry, exit_px, qty, cfg):
    """Commission per share per side plus the modelled slippage, as the report counts them."""
    commission = 2.0 * qty * float(cfg.get("commission_per_share", 0.005))
    slip = float(cfg.get("slippage_pct", 0.02)) / 100.0 * (entry + exit_px) * qty
    return round(commission, 2), round(slip, 2)


def net(pnl_before, entry, exit_px, qty, cfg):
    commission, slip = costs(entry, exit_px, qty, cfg)
    return round(pnl_before - commission - slip, 2), commission, slip


# ---------------------------------------------------------------- helpers
def _mins_between(hhmm, now):
    try:
        h, m = [int(x) for x in str(hhmm).split(":")[:2]]
    except (TypeError, ValueError):
        return 10 ** 6
    then = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return (now - then).total_seconds() / 60.0


def _valid_mark(px, cfg, now=None):
    """The engine's own gate, not a second copy of it: signals.quote_check decides.

    This used to compute its own spread and accept anything at or under the cap, which let a crossed
    quote through as a negative spread: bid 100.45 against ask 100.40 read as -0.05% and was stamped
    valid, so the shadow booked an exit at a bid above the ask. That is the defect the 12 Dec audit
    found in Friday's engine (the AVGO exit), and the reason this now calls the same gate the live
    engine uses. A crossed, missing or stale quote is refused with the engine's own literal.
    """
    snap = {"bid": px.get("bid"), "ask": px.get("ask"), "last": px.get("last"),
            "quote_ts": px.get("quote_ts")}
    valid, spread, why = signals.quote_check(snap, cfg, now)
    return valid, spread, why


# ---------------------------------------------------------------- the book
class ShadowBook:
    """One instance per engine run. Writes every decision at the moment it is made."""

    LOG = "shadow_book.jsonl"

    def __init__(self, ranks, cfg, log, quote_prices, stamp, shadow_names=None):
        self.ranks = ranks or {}
        # EA-64 row 12: the universe lock decides who is in which book, and its lists are the
        # authority. The rank window (101-190) is a second answer to the same question and disagrees
        # with the lock whenever fewer than 100 names are measured: the lock puts a measured name
        # with a low rank in tradeable and an unmeasured name with rank 45 in shadow, while the rank
        # test calls rank 45 tradable. Those names were in no book at all. When the caller passes the
        # lock's shadow list, that list decides; the rank test is only the fallback for a caller that
        # has no lock (a unit test of the book itself).
        self.shadow_names = set(shadow_names) if shadow_names is not None else None
        self.cfg = cfg or {}
        self.log = log
        self.quote_prices = quote_prices
        self.stamp = stamp
        self.warned = False
        # SH2, SPEC v10 §3.4 and §4.4: the decision quote comes from the streamed quote series
        # (`LiveMarket.quote_at`) at the candle's close plus the decision latency, both handed in by
        # the engine every cycle. Without a series (a unit test of the book itself) the snapshot the
        # caller passes is the only quote there is.
        self.quote_at = None
        self.latency_s = None
        # SH3, SPEC v10 §8.2 (the owner's decision of 2026-12-15, option 2): the shadow's entry rests
        # against the recorded ask path like the books' (`LiveMarket.quote_path`), handed in by the
        # engine with the series
        self.quote_path = None
        self.pin_quotes = self.unpin_quotes = None

    def rule(self, key, default=None):
        """One setting, read where the engine keeps it.

        SH1: the engine hands this book its nested config (`rules`, `execution`, `data`, `session`),
        and every `cfg.get("position_pct", 20)` here read the top level, found nothing and fell back
        to its default: the engine's own rules were never read. A flat config (a unit test's, or the
        books') still answers at the top level first.
        """
        cfg = self.cfg or {}
        if cfg.get(key) is not None:
            return cfg.get(key)
        for part in ("rules", "execution", "data", "session"):
            sub = cfg.get(part)
            if isinstance(sub, dict) and sub.get(key) is not None:
                return sub.get(key)
        return default

    def deployed(self, st):
        """The shadow book's own deployment: its open trades at their last mark (entry until marked),
        plus its working orders at their limit (SH3: a working order holds its cash, as the books' do)."""
        return (sum(float(t.get("qty") or 0) * float(t.get("mark") or t.get("entry") or 0)
                    for t in self.open_trades(st))
                + sum(float(o.get("reserved") or 0) for o in self.pending_orders(st)))

    def size(self, st, ask):
        """(qty, notional, reason) from the one shared sizing function, `monday/sizing.py`.

        SH1, SPEC v10 §5 and README: one sizing function for every book. The shadow book is a virtual
        account at the equity it is given (account A's, else the start capital); its deployed amount
        is its own open trades and its cash is that equity less what they hold. The position %, the
        40% deployment cap (shrink to the headroom, refuse only with none) and the cash guard are the
        engine's own rules. This used to be `min(equity x position%, equity x 40%)`: no deployed
        amount, no headroom and no cash guard, so a book at the cap opened another full position.
        """
        equity = float(getattr(self, "equity", None) or self.rule("start_capital") or 100000.0)
        deployed = self.deployed(st)
        cash = equity - deployed
        return sizing.size(equity, deployed, cash, ask,
                           position_pct=float(self.rule("position_pct", sizing.POSITION_PCT)),
                           deployment_pct=float(self.rule("max_invested_pct", sizing.DEPLOYMENT_CAP_PCT)),
                           cash_guard_pct=float(self.rule("cash_guard_pct", sizing.CASH_GUARD_PCT)))

    def decision_latency(self):
        if self.latency_s is not None:
            return float(self.latency_s)
        return float(self.rule("decision_latency_declared_sec", 2.0))

    def decision_quote(self, sym, sig, decided):
        """(view, refusal) at the decision moment: the books' rule (`books.VirtualBook.decision_quote`).

        The last quote at or before the decision moment, from the series; §5's guards measured at that
        moment (no quote, crossed, older than 5 s, condition 7's spread); condition 1's ask above the
        opening range. A missing ask keeps §3.4's own literal, `no_ask`.
        """
        view = decision_view(self.quote_at(sym, decided))
        if view is None or not view.get("ask"):
            return view, "no_ask"
        guard = {"max_quote_age_sec": self.rule("max_quote_age_sec", 5),
                 "max_spread_pct": self.rule("max_spread_pct", 0.3)}
        ok, spread, why = signals.quote_check(view, guard, decided)
        view["spread_pct"] = spread
        if not ok:
            return view, why
        orh = (sig or {}).get("orh")
        if orh is not None and float(view["ask"]) <= float(orh):
            return view, "decision_ask_below_opening_range"
        return view, None

    def _settle_decision(self, now, st, trade):
        """A trade opened by a cycle that ran before its decision moment, read again once it has passed.

        True when the trade stands (re-priced from the decision quote if that differs), False when the
        decision quote refuses it: the trade is withdrawn, recorded, and never counted as opened.
        """
        trade["decision_final"] = True
        decided = parse_iso(trade["decision_time"])
        view, why = self.decision_quote(trade["symbol"], {"orh": trade.get("orh")}, decided)
        if why:
            self.open_trades(st)[:] = [t for t in self.open_trades(st)
                                       if t.get("trade_id") != trade["trade_id"]]
            self.log(self.LOG, {"kind": "shadow_entry_withdrawn", "trade_id": trade["trade_id"],
                                "symbol": trade["symbol"], "rank": trade.get("rank"), "reason": why,
                                "decision_time": trade["decision_time"],
                                "bid": (view or {}).get("bid"), "ask": (view or {}).get("ask"),
                                "quote_ts": (view or {}).get("quote_ts"), "t": self.stamp(now),
                                "rule": "opened before its decision moment on the newest quote then; "
                                        "the decision quote itself refuses it"})
            return False
        ask = float(view["ask"])
        if ask != float(trade["entry"]) or view.get("quote_ts") != trade.get("quote_ts"):
            before = trade["entry"]
            stop, target = self._levels(ask)
            trade.update({"entry": ask, "stop": stop, "target": target,
                          "quote_ts": view.get("quote_ts")})
            trade["leg_a"].update({"stop": stop, "target": target})
            trade["leg_b"].update({"stop": stop, "target": target, "second_stop": stop})
            self.log(self.LOG, {"kind": "shadow_entry_revised", "trade_id": trade["trade_id"],
                                "symbol": trade["symbol"], "entry_held": before, "entry": ask,
                                "stop": stop, "target": target,
                                "decision_time": trade["decision_time"],
                                "quote_ts": view.get("quote_ts"), "t": self.stamp(now)})
        return True

    def _levels(self, ask):
        stop = signals.round_half_up(ask * (1 - float(self.rule("stop_loss_pct", 0.65)) / 100.0))
        target = round(ask * (1 + float(self.rule("take_profit_pct", 1.30)) / 100.0), 2)
        return stop, target

    def is_shadow(self, sym):
        """Is this name the shadow book's? The lock's list when it was given, else the rank window."""
        if self.shadow_names is not None:
            return sym in self.shadow_names
        return is_shadow(self.ranks, sym)

    # -- state
    def open_trades(self, st):
        return st.setdefault("shadow_book", [])

    def closed_trades(self, st):
        return st.setdefault("shadow_book_closed", [])

    def pending_orders(self, st):
        """SH3: the shadow's working entry orders, kept in the session state so a restart keeps them."""
        return st.setdefault("shadow_pending", [])

    def last_exit_time(self, st, sym):
        """The latest exit of this stock in either book: the cooldown is an account constraint."""
        times = [c.get("t_out") for c in self.closed_trades(st) if c.get("symbol") == sym]
        real = (st.get("blocked") or {}).get(sym)
        if real:
            times.append(real)
        return max(times) if times else None

    # -- the cycle
    def cycle(self, now, st, signals, snaps, real_candidates, taken, slots_free_before,
              force_flat, halted=False, offered=None):
        """Mark what is open, then record this minute's shadow signals.

        real_candidates  [(symbol, rel_strength)] every tradable name that met all seven this minute
        taken            [(symbol, rel_strength)] the ones that actually got a slot this minute
        offered          the shadow names this minute may open: ready, in the lock's shadow list, not
                         halted and inside the entry window (SPEC v09 §8.5, §3.6). The engine builds it
                         by the books' rules from the books' sources. None means no caller restriction
                         (a unit test of the book itself); it never restricts marking or exits.
        """
        if not self.ranks:
            if not self.warned:
                self.warned = True
                self.log("system.jsonl", {"event": "shadow_book_inactive",
                                          "reason": "no liquidity ranks available, so no name can be "
                                                    "identified as ranked 101 to 190"})
            return []
        # A2B-34: a halt stops NEW trades, never the marking or the exits of the ones already open.
        # This returned before `track`, so halting account A held open shadow positions past the close -
        # the 15:50 flatten included - which is the one thing the flatten exists to prevent (§3, §7).
        self.track(now, st, signals, snaps, force_flat)
        if halted:
            return []

        shadow_sigs = []
        for sym, sig in signals.items():
            if not self.is_shadow(sym) or not sig.get("ready"):
                continue
            if offered is not None and sym not in offered:
                continue            # A2B-28, A2B-32: halted, or outside the entry window
            shadow_sigs.append((sym, sig, round((sig.get("stock_gain") or 0) - (sig.get("qqq_gain") or 0), 3)))
        if not shadow_sigs:
            return []

        real_rels = {s: r for s, r in real_candidates}
        taken_rels = {s: r for s, r in taken}
        all_rels = list(real_rels.values()) + [r for _, _, r in shadow_sigs]
        best_real = max(real_rels.values()) if real_rels else None
        weakest_taken = min(taken_rels.values()) if taken_rels else None

        out = []
        for sym, sig, rel in sorted(shadow_sigs, key=lambda x: -x[2]):
            rank = self.ranks[sym]
            stronger_than = sorted([r for r in all_rels if r > rel], reverse=True)
            position_in_minute = 1 + len(stronger_than)
            slot_state = "free" if slots_free_before > 0 else "full"

            if slots_free_before > 0:
                would_win = len(stronger_than) == 0
                rule = ("a slot was free and it was the strongest signal of that minute"
                        if would_win else
                        "a slot was free, but %d signal(s) that minute were stronger" % len(stronger_than))
            elif weakest_taken is not None:
                would_win = rel > weakest_taken
                rule = ("it was stronger than the real signal that took the slot (%.3f against %.3f)"
                        % (rel, weakest_taken) if would_win else
                        "it was weaker than the real signal that took the slot (%.3f against %.3f)"
                        % (rel, weakest_taken))
            else:
                would_win = False
                rule = "no slot was free and no real signal took one that minute"

            rec = {
                "kind": "shadow_signal",
                "t": self.stamp(now),
                "symbol": sym,
                "rank": rank,
                "conditions": {k: bool(v) for k, v in (sig.get("cond") or {}).items()},
                "condition_values": {
                    "orh": sig.get("orh"), "bar_t": sig.get("bar_t"),
                    "bar_o": sig.get("bar_o"), "bar_c": sig.get("bar_c"), "bar_v": sig.get("bar_v"),
                    "vol_base": sig.get("vol_base"), "vol_ratio": sig.get("vol_ratio"),
                    "vwap": sig.get("vwap"), "ema9": sig.get("ema9"),
                    "stock_gain": sig.get("stock_gain"), "qqq_gain": sig.get("qqq_gain"),
                    "spread_pct": sig.get("spread_pct"), "ask": sig.get("ask"), "bid": sig.get("bid"),
                },
                "rel_strength": rel,
                "position_among_that_minute": position_in_minute,
                "real_signals_that_minute": [{"symbol": s, "rel_strength": r} for s, r in real_candidates],
                "real_slots_taken_that_minute": [{"symbol": s, "rel_strength": r} for s, r in taken],
                "slot_state": slot_state,
                "slots_free_before": slots_free_before,
                "would_win_slot": would_win,
                "would_win_rule": rule,
                "best_real_that_minute": best_real,
                "reconstructed": False,
            }

            blocked = self._blocked(st, sym, now)
            if blocked:
                rec["blocked"] = blocked
                rec["outcome"] = "not taken: %s" % blocked
                self.log(self.LOG, rec)
                out.append(rec)
                continue
            if not would_win:
                rec["outcome"] = "not taken: it would not have won a slot"
                self.log(self.LOG, rec)
                out.append(rec)
                continue

            trade, why = self._open(now, st, sym, sig, snaps, rec)
            if trade is None:
                rec["blocked"] = why
                rec["outcome"] = ("not taken: no ask to enter on" if why == "no_ask"
                                  else "not taken: %s" % why)
                self.log(self.LOG, rec)
                out.append(rec)
                continue
            if trade.get("working"):
                # SH3: a resting limit was sent; it is a trade only once its window is read (`_settle`)
                rec["outcome"] = "shadow entry order sent"
                rec["trade_id"] = trade["trade_id"]
                trade["signal"] = rec
                self.log(self.LOG, rec)
                self.log(self.LOG, dict({k: v for k, v in trade.items() if k != "signal"},
                                        kind="shadow_entry_sent"))
                out.append(rec)
                continue
            rec["outcome"] = "shadow trade opened"
            rec["trade_id"] = trade["trade_id"]
            self.log(self.LOG, rec)          # the signal first, then the trade it opened
            self.log(self.LOG, dict(trade, kind="shadow_entry", signal=rec))
            out.append(rec)
        return out

    def _blocked(self, st, sym, now):
        if any(t.get("symbol") == sym for t in self.open_trades(st) + self.pending_orders(st)):
            return "one open shadow position per stock"
        if sym in set(st.get("stopped") or []):
            return "no entry after a real stop on this stock today"
        last = self.last_exit_time(st, sym)
        if last and _mins_between(str(last)[11:16], now) < 30:
            return "inside the 30-minute cooldown after an exit at %s" % str(last)[11:16]
        return None

    def _open(self, now, st, sym, sig, snaps, rec):
        # session 2026-12-14, commit 62f2beb (SPEC v09 §3.4): a real ask or no entry. `quote_prices`
        # returns `ask or last`, so the guard below used to pass on a snapshot that carried no ask at
        # all and price the entry off the last trade; A and B refuse that case through quote_check,
        # and the shadow book now does too.
        decided = final = None
        if self.quote_at is not None:
            # SH2, SPEC v10 §3.4 and §4.4: the decision quote, not the snapshot at the cycle instant
            decided = decision_time(sig, self.decision_latency(), now)
            view, refusal = self.decision_quote(sym, sig, decided)
            px = view or {}
            ask = px.get("ask") if not refusal else None
            final = decided <= now
        else:
            refusal = None
            px = self.quote_prices(snaps.get(sym, {}) or {})
            ask = px.get("ask_raw") if px.get("ask_raw") is not None else px.get("ask")
        if refusal and refusal != "no_ask":
            self.log("shadow_book.jsonl", {
                "kind": "shadow_entry_refused", "reason": refusal, "symbol": sym,
                "at": self.stamp(now), "bid": px.get("bid"), "ask": px.get("ask"),
                "quote_ts": px.get("quote_ts"), "rank": (rec or {}).get("rank"),
                "decision_time": decided.isoformat() if decided else None,
                "rule": "the decision quote of §4.4 through the §5 guards, and condition 1's ask "
                        "above the opening range on it"})
            return None, refusal
        if not ask:
            self.log("shadow_book.jsonl", {
                "kind": "shadow_entry_refused", "reason": "no_ask", "symbol": sym,
                "at": self.stamp(now), "bid": px.get("bid_raw", px.get("bid")),
                "last": (px.get("last") if self.quote_at is None
                         else (snaps.get(sym) or {}).get("last")),
                "quote_ts": px.get("quote_ts"), "rank": (rec or {}).get("rank"),
                "decision_time": decided.isoformat() if decided else None,
                "rule": "the shadow book enters only on a real ask; a snapshot with no ask is "
                        "refused and recorded, never priced off the last trade"})
            return None, "no_ask"
        qty, notional, why = self.size(st, ask)
        if qty < 1:
            # SH1: the shared function refused it - no headroom under the cap, or not one share
            self.log("shadow_book.jsonl", {
                "kind": "shadow_entry_refused", "reason": why or "size_zero", "symbol": sym,
                "at": self.stamp(now), "ask": ask, "notional": round(float(notional or 0), 2),
                "deployed": round(self.deployed(st), 2), "rank": (rec or {}).get("rank"),
                "rule": "sized by monday/sizing.py: the position's share of equity, the headroom "
                        "under the 40% cap and the cash guard; the smallest wins, and no room is a "
                        "refusal"})
            return None, why or "size_zero"
        trade_id = "%s-%s-%s" % (sym, now.strftime("%H%M%S"), rec["rank"])
        if self.quote_at is not None:
            # SH3, SPEC v10 §8.2: exactly the books' entry. The §6 limit on the decision ask (V0's
            # offset), sent at the decision moment, arriving 500 ms later, resting for the entry
            # window and never past the end of its own minute (§6.3). It holds its cash until its
            # window is read.
            limit_px, bps, cap_bps = book_entry_limit(ask, {}, self._limit_cfg())
            sent = decided if decided is not None else now
            arrival = sent + timedelta(seconds=ORDER_ARRIVAL_S)
            minute_end = arrival.replace(second=0, microsecond=0) + timedelta(minutes=1)
            end = min(arrival + timedelta(seconds=float(self.rule("entry_window_sec", 10))),
                      minute_end)
            order = {"trade_id": trade_id, "working": True, "symbol": sym, "rank": rec["rank"],
                     "qty": qty, "ask": float(ask), "limit": limit_px, "entry_offset_bps": bps,
                     "entry_offset_cap_bps": cap_bps, "reserved": round(qty * limit_px, 2),
                     "sent": sent.isoformat(), "arrival": arrival.isoformat(),
                     "end": end.isoformat(), "t_sent": self.stamp(now),
                     "quote_ts": px.get("quote_ts"), "rel_strength": rec["rel_strength"],
                     "decision_time": sent.isoformat(), "decision_final": bool(final),
                     "orh": sig.get("orh")}
            self.pending_orders(st).append(order)
            if self.pin_quotes is not None:
                self.pin_quotes(sym)
            return order, None
        stop, target = self._levels(ask)
        half = qty // 2
        trade = {
            "trade_id": trade_id,
            "symbol": sym, "rank": rec["rank"], "qty": qty,
            "entry": ask, "stop": stop, "target": target,
            "t_in": self.stamp(now), "quote_ts": px.get("quote_ts"),
            "rel_strength": rec["rel_strength"], "reconstructed": False,
            "decision_time": decided.isoformat() if decided else None,
            "decision_final": True if final is None else final, "orh": sig.get("orh"),
            "leg_a": {"open": True, "qty": qty, "stop": stop, "target": target, "exits": []},
            "leg_b": {"open": True, "qty_first": half, "qty_second": qty - half,
                      "stop": stop, "target": target, "second_stop": stop, "at_target": False,
                      "exits": []},
        }
        self.open_trades(st).append(trade)
        return trade, None

    def _quote_cfg(self):
        """W2: the quote gate's two limits read where the engine keeps them (`data.max_quote_age_sec`,
        `rules.max_spread_pct`). The nested config passed straight to `signals.quote_check` had neither
        at the top level, so the exit marks were judged against a 60 s age limit."""
        return {"max_quote_age_sec": self.rule("max_quote_age_sec", 5),
                "max_spread_pct": self.rule("max_spread_pct", 0.3)}

    def _limit_cfg(self):
        """The §6 offset settings `books.book_entry_limit` reads, from wherever this config keeps them."""
        return {"entry_limit_offset_bps": self.rule("entry_limit_offset_bps", 2),
                "entry_limit_cap_bps": self.rule("entry_limit_cap_bps", 3),
                "entry_limit_floor_cents": self.rule("entry_limit_floor_cents", 1)}

    def _new_trade(self, o, entry, t_in, window):
        stop, target = self._levels(entry)
        qty = int(o["qty"])
        half = qty // 2
        return {
            "trade_id": o["trade_id"], "symbol": o["symbol"], "rank": o["rank"], "qty": qty,
            "entry": entry, "stop": stop, "target": target, "t_in": t_in,
            "quote_ts": o.get("quote_ts"), "rel_strength": o.get("rel_strength"),
            "reconstructed": False, "decision_time": o.get("decision_time"),
            "decision_final": True, "orh": o.get("orh"),
            "decision_ask": o.get("ask"), "limit": o.get("limit"),
            "entry_offset_bps": o.get("entry_offset_bps"), "window": window,
            "leg_a": {"open": True, "qty": qty, "stop": stop, "target": target, "exits": []},
            "leg_b": {"open": True, "qty_first": half, "qty_second": qty - half,
                      "stop": stop, "target": target, "second_stop": stop, "at_target": False,
                      "exits": []},
        }

    def _release(self, st, o):
        self.pending_orders(st)[:] = [x for x in self.pending_orders(st)
                                      if x.get("trade_id") != o.get("trade_id")]
        if self.unpin_quotes is not None:
            self.unpin_quotes(o["symbol"])

    def _settle(self, now, st):
        """Read each working order's window once it is over: the books' three outcomes (`VirtualBook.settle`).

        On arrival, an ask at or under the limit fills there. Otherwise the first ask at or under the
        limit inside the window fills. Otherwise the order is cancelled and recorded as a missed shadow
        trade, `shadow_entry_unfilled`, which the daily summary counts as not opened.
        """
        for o in list(self.pending_orders(st)):
            arrival, end = parse_iso(o["arrival"]), parse_iso(o["end"])
            if now < end:
                continue
            sym = o["symbol"]
            if not o.get("decision_final", True) and self.quote_at is not None:
                o["decision_final"] = True
                decided = parse_iso(o["sent"])
                view, why = self.decision_quote(sym, {"orh": o.get("orh")}, decided)
                if why:
                    self._release(st, o)
                    self.log(self.LOG, {"kind": "shadow_entry_refused", "reason": why, "symbol": sym,
                                        "trade_id": o["trade_id"], "rank": o.get("rank"),
                                        "where": "settle", "decision_time": o["sent"],
                                        "bid": (view or {}).get("bid"), "ask": (view or {}).get("ask"),
                                        "quote_ts": (view or {}).get("quote_ts"), "at": self.stamp(now),
                                        "rule": "sent before its decision moment on the newest quote "
                                                "then; the decision quote itself refuses it"})
                    continue
                if float(view["ask"]) != float(o["ask"]) or view.get("quote_ts") != o.get("quote_ts"):
                    limit_px, bps, cap_bps = book_entry_limit(view["ask"], {}, self._limit_cfg())
                    self.log(self.LOG, {"kind": "shadow_entry_revised", "trade_id": o["trade_id"],
                                        "symbol": sym, "ask_held": o["ask"], "ask": float(view["ask"]),
                                        "limit_held": o["limit"], "limit": limit_px,
                                        "decision_time": o["sent"], "quote_ts": view.get("quote_ts"),
                                        "t": self.stamp(now)})
                    o.update({"ask": float(view["ask"]), "limit": limit_px, "entry_offset_bps": bps,
                              "entry_offset_cap_bps": cap_bps, "quote_ts": view.get("quote_ts")})
            standing, events = (self.quote_path(sym, arrival, end)
                                if self.quote_path is not None else (None, []))
            limit = float(o["limit"])
            fill_px = fill_t = None
            ask0 = float(standing["ask"]) if standing and standing.get("ask") else None
            if ask0 is not None and ask0 <= limit + 1e-9:
                fill_px, fill_t, how = ask0, arrival, "on_arrival"
            else:
                hit = next((e for e in events if e[2] and e[2] <= limit + 1e-9), None)
                if hit is not None:
                    fill_px, fill_t, how = float(hit[2]), hit[0], "waited"
                else:
                    how = "cancelled" if (standing is not None or events) else "no_quote_path"
            asks = ([ask0] if ask0 else []) + [e[2] for e in events if e[2]]
            self._release(st, o)
            window = {"limit": limit, "ask_at_send": o["ask"], "ask_at_arrival": ask0,
                      "high_ask": max(asks) if asks else None, "low_ask": min(asks) if asks else None,
                      "quote_updates": len(events), "fill_how": how,
                      "arrival": o["arrival"], "window_end": o["end"],
                      "fill_t": fill_t.isoformat() if hasattr(fill_t, "isoformat") else fill_t}
            if fill_px is None:
                self.log(self.LOG, dict(window, kind="shadow_entry_unfilled", trade_id=o["trade_id"],
                                        symbol=sym, rank=o.get("rank"), qty=o["qty"],
                                        t_sent=o.get("t_sent"), t=self.stamp(now),
                                        reason=("no recorded quote covers the window"
                                                if how == "no_quote_path" else
                                                "the ask never came back to the limit in the window")))
                continue
            t_in = self.stamp(fill_t.astimezone(now.tzinfo) if (now.tzinfo and fill_t.tzinfo) else fill_t)
            trade = self._new_trade(o, round(fill_px, 2), t_in, window)
            self.open_trades(st).append(trade)
            self.log(self.LOG, dict(trade, kind="shadow_entry", signal=o.get("signal")))

    # -- marking and exits
    def track(self, now, st, signals, snaps, force_flat):
        """Mark the open shadow trades and take the exits their rules call for.

        GR-23: this refused every exit while the quote was not usable, the 15:50 flatten included,
        because `_valid_mark` gated the whole method. The stop, the breakeven stop and the flatten are
        protection tools: the broker triggers them on a trade print and the bid is only the price of
        the sale, so a wide, stale, missing or crossed quote does not postpone them - it decides what
        the sale is priced at and whether the exit is booked as a quote defect, exactly as the books
        do. Ranks 101 to 190 are the wider names, so the old gate deferred shadow stops precisely
        where spreads are wide, which flattered the book whose only job is to measure them fairly; a
        trade whose quote stayed wide never reached `_finish` and was still open past the close.

        Only the candle exits - EMA9 and VWAP on B's runner - wait for a usable quote, and only for
        the bound in rule 2: three candles, or 15:50, then they sell at market classified quote
        defect. W1, SPEC v10 §7.12: a spread wider than 0.30% is a defective quote, so it makes them
        wait like the rest.
        """
        self._settle(now, st)
        for trade in list(self.open_trades(st)):
            if not trade.get("decision_final", True) and self.quote_at is not None \
                    and not self._settle_decision(now, st, trade):
                continue
            sym = trade["symbol"]
            px = self.quote_prices(snaps.get(sym, {}) or {})
            valid, spread, why = _valid_mark(px, self._quote_cfg(), now)
            bid = px.get("bid")
            last = px.get("last")
            if last:
                trade["mark"] = float(last)     # SH1: what the book's deployment counts it at
            sig = signals.get(sym, {}) or {}
            vwap, ema9 = sig.get("vwap"), sig.get("ema9")
            # the candle's close, not a tick: EMA9 and VWAP are judged on a completed one-minute candle
            age = sig.get("bar_age_sec")
            close = sig.get("bar_c") if (age is not None and 0 <= float(age) <= 180) else None

            def protection(level=None):
                """(price, quote_defect, source) for an exit that must not wait for a quote."""
                if valid and bid:
                    return bid, False, "bid"
                if level is not None:
                    return float(level), True, "level, no usable quote"
                if last:
                    return float(last), True, "last trade, no usable quote"
                return None, True, "no price at all"

            a = trade["leg_a"]
            if a["open"]:
                if last and last <= a["stop"]:
                    fill, defect, source = protection(a["stop"])
                    if fill:
                        self._close_leg(st, trade, "a", fill, "stop", now, spread, valid,
                                        quote_defect=defect, fill_source=source)
                elif valid and last and last >= round(float(a["target"]) + 0.01, 2):
                    # a limit sell fills at its own price; only the stop sells at the bid
                    self._close_leg(st, trade, "a", round(float(a["target"]), 2), "target", now, spread, valid)
                elif force_flat:
                    fill, defect, source = protection()
                    if fill:
                        self._close_leg(st, trade, "a", fill, "flat_by_1550", now, spread, valid,
                                        quote_defect=defect, fill_source=source)

            b = trade["leg_b"]
            if b["open"] and b["qty_first"] > 0:
                if last and last <= b["stop"]:
                    fill, defect, source = protection(b["stop"])
                    if fill:
                        self._close_leg(st, trade, "b1", fill, "stop", now, spread, valid,
                                        quote_defect=defect, fill_source=source)
                        # A2B-33: §7 moves the runner to breakeven only AFTER the first half reaches
                        # its target. Before that the original stop covers the whole position, so the
                        # second half exits with the first. It used to stay open with `qty_second`
                        # shares against a stop the market had already traded through, and was booked
                        # at whatever the close gave it.
                        if b["qty_second"] > 0 and not b.get("at_target"):
                            self._close_leg(st, trade, "b2", fill, "stop", now, spread, valid,
                                            quote_defect=defect, fill_source=source)
                elif valid and last and last >= round(float(b["target"]) + 0.01, 2):
                    self._close_leg(st, trade, "b1", round(float(b["target"]), 2), "target_first_half",
                                    now, spread, valid)
                    b["at_target"] = True
                    b["second_stop"] = trade["entry"]
                elif force_flat:
                    fill, defect, source = protection()
                    if fill:
                        self._close_leg(st, trade, "b1", fill, "flat_by_1550", now, spread, valid,
                                        quote_defect=defect, fill_source=source)
            if b["open"] and b["at_target"] and b["qty_second"] > 0:
                if last and last <= b["second_stop"]:
                    fill, defect, source = protection(b["second_stop"])
                    if fill:
                        self._close_leg(st, trade, "b2", fill, "breakeven", now, spread, valid,
                                        quote_defect=defect, fill_source=source)
                else:
                    candle_rule = ("below_ema9" if (ema9 and close and close < ema9)
                                   else "below_vwap" if (vwap and close and close < vwap) else None)
                    if valid:
                        # S2's rule (SPEC v10 §7.12): a good quote ends the wait, so a later defect
                        # counts its three candles afresh
                        trade.pop("quote_defect_candles", None)
                    if candle_rule and valid and bid:
                        self._close_leg(st, trade, "b2", bid, candle_rule, now, spread, valid)
                    elif candle_rule:
                        # W1, §7.12: a wide spread is a defective quote like a missing, crossed or
                        # stale one, so the candle exit waits on it too (it used to sell at the bid)
                        waited = int(trade.get("quote_defect_candles") or 0) + 1
                        trade["quote_defect_candles"] = waited
                        at_close = now.strftime("%H:%M") >= str(self.rule("flat_by", "15:50"))
                        if waited < QUOTE_DEFECT_MAX_CANDLES and not at_close:
                            self._log_refused(trade, now, why, px, spread, waited)
                        else:
                            fill = bid if bid else last
                            if fill:
                                self._close_leg(st, trade, "b2", fill, candle_rule, now, spread, valid,
                                                quote_defect=True,
                                                fill_source="market, quote defect past its bound")

            if b["open"] and b["qty_second"] > 0 and force_flat:
                # GR-23: the second half was only flattened inside the `at_target` branch, so a
                # runner that never reached its target kept half the position open past the close
                # and the trade never reached `_finish`. 15:50 flattens every half.
                fill, defect, source = protection()
                if fill:
                    self._close_leg(st, trade, "b2", fill, "flat_by_1550", now, spread, valid,
                                    quote_defect=defect, fill_source=source)

            a_done = not trade["leg_a"]["open"]
            b_done = not trade["leg_b"]["open"]      # the second half can still be open after the first
            if a_done and b_done:
                self._finish(st, trade, now)
            elif not valid:
                # the quote is not usable and the trade is still open: say so once a minute, and say
                # what does and does not wait on it
                self._log_refused(trade, now, why, px, spread, None)

    def _log_refused(self, trade, now, why, px, spread, waited):
        key = (trade.get("trade_id"), self.stamp(now), why)
        seen = self.__dict__.setdefault("_refused", set())
        if key in seen:
            return
        seen.add(key)
        rec = {"kind": "shadow_leg_refused", "trade_id": trade.get("trade_id"),
               "symbol": trade["symbol"], "reason": why, "bid": px.get("bid"),
               "ask": px.get("ask"), "last": px.get("last"),
               "spread_pct": spread, "t": self.stamp(now),
               "action": "the candle exits wait for a valid quote; the stop and the flatten do not"}
        if waited is not None:
            rec["waited_candles"] = waited
            rec["bound"] = QUOTE_DEFECT_MAX_CANDLES
        self.log(self.LOG, rec)

    def _close_leg(self, st, trade, leg, px, rule, now, spread, valid,
                   quote_defect=False, fill_source=None):
        entry = trade["entry"]
        if leg == "a":
            qty = trade["leg_a"]["qty"]
            trade["leg_a"]["exits"].append({"t": self.stamp(now), "px": px, "qty": qty, "rule": rule,
                                            "spread_pct": round(spread, 3) if spread is not None else None,
                                            "quote_valid": valid, "quote_defect": bool(quote_defect),
                                            "fill_source": fill_source})
            trade["leg_a"]["open"] = False
        elif leg == "b1":
            qty = trade["leg_b"]["qty_first"]
            trade["leg_b"]["exits"].append({"t": self.stamp(now), "px": px, "qty": qty, "rule": rule,
                                            "half": 1,
                                            "spread_pct": round(spread, 3) if spread is not None else None,
                                            "quote_valid": valid, "quote_defect": bool(quote_defect),
                                            "fill_source": fill_source})
            trade["leg_b"]["qty_first"] = 0
            trade["leg_b"]["open"] = bool(trade["leg_b"]["qty_second"])
        else:
            qty = trade["leg_b"]["qty_second"]
            trade["leg_b"]["exits"].append({"t": self.stamp(now), "px": px, "qty": qty, "rule": rule,
                                            "half": 2,
                                            "spread_pct": round(spread, 3) if spread is not None else None,
                                            "quote_valid": valid, "quote_defect": bool(quote_defect),
                                            "fill_source": fill_source})
            trade["leg_b"]["qty_second"] = 0
            trade["leg_b"]["open"] = False
        pnl = (px - entry) * qty
        self.log(self.LOG, {"kind": "shadow_leg_exit", "trade_id": trade["trade_id"],
                            "symbol": trade["symbol"], "rank": trade["rank"], "leg": leg,
                            "t": self.stamp(now), "entry": entry, "exit": px, "qty": qty,
                            "rule": rule, "pnl_before_costs": round(pnl, 2),
                            "spread_pct": round(spread, 3) if spread is not None else None,
                            "quote_valid": valid, "quote_defect": bool(quote_defect),
                            "fill_source": fill_source, "reconstructed": False})

    def _finish(self, st, trade, now):
        entry = trade["entry"]
        a_pnl = sum((x["px"] - entry) * x["qty"] for x in trade["leg_a"]["exits"])
        b_pnl = sum((x["px"] - entry) * x["qty"] for x in trade["leg_b"]["exits"])
        a_after, a_comm, a_slip = net(a_pnl, entry, _avg_exit(trade["leg_a"]), trade["qty"], self.cfg)
        b_qty = sum(x["qty"] for x in trade["leg_b"]["exits"])
        b_after, b_comm, b_slip = net(b_pnl, entry, _avg_exit(trade["leg_b"]), b_qty, self.cfg)
        done = dict(trade,
                    kind="shadow_trade_closed", t_out=self.stamp(now),
                    a={"rules": [x["rule"] for x in trade["leg_a"]["exits"]],
                       "exits": trade["leg_a"]["exits"],
                       "pnl_before_costs": round(a_pnl, 2), "pnl_after_costs": a_after,
                       "commission": a_comm, "slippage": a_slip},
                    b={"rules": [x["rule"] for x in trade["leg_b"]["exits"]],
                       "exits": trade["leg_b"]["exits"],
                       "pnl_before_costs": round(b_pnl, 2), "pnl_after_costs": b_after,
                       "commission": b_comm, "slippage": b_slip})
        self.closed_trades(st).append(done)
        # in place: in the engine `st` is a view built each cycle over the engine's own lists, so
        # rebinding the key left the closed trade in the engine's open list, to be closed again every
        # later minute
        self.open_trades(st)[:] = [t for t in self.open_trades(st)
                                   if t.get("trade_id") != trade["trade_id"]]
        self.log(self.LOG, done)


def _avg_exit(leg):
    qty = sum(x["qty"] for x in leg["exits"])
    if not qty:
        return 0.0
    return sum(x["px"] * x["qty"] for x in leg["exits"]) / qty


# ---------------------------------------------------------------- the daily numbers
def summary(rows):
    """His three daily numbers, from the records themselves: count, would-have-won, result."""
    signals = [r for r in rows if r.get("kind") == "shadow_signal"]
    closed = [r for r in rows if r.get("kind") == "shadow_trade_closed"]
    won = [r for r in signals if r.get("would_win_slot")]
    # SH2: a trade opened before its decision moment and refused by the decision quote itself
    withdrawn = len([r for r in rows if r.get("kind") == "shadow_entry_withdrawn"])
    opened = len([r for r in rows if r.get("kind") == "shadow_entry"]) - withdrawn
    # SH3: a working order whose window closed without a fill is a missed shadow trade, never opened
    unfilled = len([r for r in rows if r.get("kind") == "shadow_entry_unfilled"])
    return {
        "signals": len(signals),
        "would_have_won": len(won),
        "blocked": len([r for r in signals if r.get("blocked")]),
        "trades_opened": opened,
        "trades_withdrawn": withdrawn,
        "trades_unfilled": unfilled,
        "trades_closed": len(closed),
        "still_open": opened - len(closed),
        "a_pnl_before_costs": round(sum(float(r["a"]["pnl_before_costs"]) for r in closed), 2),
        "a_pnl_after_costs": round(sum(float(r["a"]["pnl_after_costs"]) for r in closed), 2),
        "b_pnl_before_costs": round(sum(float(r["b"]["pnl_before_costs"]) for r in closed), 2),
        "b_pnl_after_costs": round(sum(float(r["b"]["pnl_after_costs"]) for r in closed), 2),
        "costs": round(sum(float(r["a"]["commission"]) + float(r["a"]["slippage"]) for r in closed), 2),
        "reconstructed": len([r for r in rows if r.get("reconstructed")]),
    }


def summary_from_log(log_dir):
    path = os.path.join(log_dir, ShadowBook.LOG)
    if not os.path.exists(path):
        return summary([])
    rows = [json.loads(x) for x in open(path) if x.strip()]
    return summary(rows)
