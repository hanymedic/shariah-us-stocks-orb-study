"""Five virtual books on the same signals, each a whole account, and the post-hoc filter.

All five are virtual. They never place an order. Each has its own slots, cash and cooldown, as if it
were a whole account, and all of them use one execution model (SPEC v09 §8.2): the entry is the §6
limit, at each book's own offset, resting against the recorded ask path; the exits sell the bid.

  V0  the approved rules: -0.65% stop, +1.30% target, 20% size, two slots, 40% cap, 30-minute cooldown
  V1  V0 trading only the top twenty names by relative volume at 09:35 (today's first five minutes
      over the mean of the same window on the prior fourteen sessions, that mean built only from
      sessions before the day). The published replication of this filter lost money before costs;
      the book tests the paper, it is not a bet on it.
  V2  V0 with the stop at k times the five-minute ATR14, k calibrated on the whole pool and never on
      the trades; target unchanged at +1.30%, position 20%
  V3  V0 with no target: stop or 15:50
  V4  all changes together: in-play filter, ATR stop, no target
  V5  V0 with the entry offset at 5 bps, cap 6 bps: the account that decides the offset question
  V6a no target; a floor at +1.30% once profit reaches it, then a 40% giveback trail from the
      high-water mark, flat at 15:50
  V6b identical except the floor moves to +0.65%

V6a and V6b differ only in the floor price, so the comparison between them is exactly how much room
the runner gets against how much of the gain is protected. The floor is a resting stop order at the
broker, moved up by patching that leg as the high-water mark rises, so it survives the engine dying;
the trail is engine-managed because a 40% giveback is a fraction of the profit rather than a fixed
distance, and every engine-decided exit goes through the quote gate. Neither is free: a return to the
floor can fill below it through a gap, so each is A plus a small downside, not A plus free upside.

V1 and V4 hold their own slots, cash and cooldown, because skipping a trade frees a slot and changes
every later trade: the filter's effect only shows in a whole portfolio. The post-hoc cut is still
computed from V0's log as a diagnostic, not as the book.

Every book triggers its stop on the last trade price, the way the broker does, and sells at the bid;
each exit records which of the two set it off.

V0 is the anchor the two real accounts are compared against. Every book is declared, with its
parameters, before the first session, and every result is published.
"""
import hashlib
import json
from datetime import timedelta, timezone

from .marketdata import parse_iso, decision_time, decision_view
from . import sizing
from .signals import atr as atr_of, round_half_up
# GR-16: the cost lines are the replay's own constant and function, imported rather than copied. A
# second copy of the cost model is how the live book and the replay drift apart, and the whole point
# of the books is that a live book's result can be read beside the replay's.
from .replay.books import COMMISSION_PER_SHARE as REPLAY_COMMISSION_PER_SHARE, slip_cost as replay_slip_cost
from .replay.books import MIN_BELOW_TICK, TICK, ceil_to_cent
# EA-20: the order-arrival delay the replay prices its entries with, one constant for both
from .replay.engine import ORDER_ARRIVAL_S

# SPEC v10 §7.12: an engine-decided exit whose quote is defective waits at most this many completed
# candles (or until the flatten), then sells at market and is classed quote_defect
QUOTE_DEFECT_MAX_CANDLES = 3


def book_entry_limit(ask, variant, cfg):
    """The §6 limit for one book's entry: (limit, offset_bps, cap_bps), SPEC v09 §8.2.

    V0-V4, V6a and V6b price at the §6 offset: min(max(1c, 2 bps), 3 bps), rounded up to the cent. A
    book that declares its own offset (V5: 5 bps capped at 6 bps) prices at that offset and cap, and
    below $33.33 a widened offset steps in whole cents, 1c -> 2c (§6.2) - the replay's `entry_limit`
    for the widened case, with the book's declared numbers.
    """
    ask = float(ask)
    bps = variant.get("entry_offset_bps")
    if bps:
        bps = float(bps)
        cap_bps = float(variant.get("entry_offset_cap_bps") or bps)
        raw = 2 * TICK if ask < MIN_BELOW_TICK else min(max(TICK, ask * bps / 1e4), ask * cap_bps / 1e4)
    else:
        bps = float(cfg.get("entry_limit_offset_bps", 2))
        cap_bps = float(cfg.get("entry_limit_cap_bps", 3))
        floor = float(cfg.get("entry_limit_floor_cents", 1)) / 100.0
        raw = min(max(floor, ask * bps / 1e4), ask * cap_bps / 1e4)
    return ceil_to_cent(ask + raw), bps, cap_bps


def book_hash(variant):
    return hashlib.sha256(json.dumps(variant, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


class VirtualBook:
    def __init__(self, name, variant, cfg, log, start_capital=None):
        self.name = name
        self.variant = dict(variant)
        self.cfg = cfg
        self.log = log
        self.start_capital = float(start_capital or cfg.get("start_capital", 100000.0))
        self.equity = self.start_capital
        self.cash = self.start_capital
        self.positions = {}
        # SPEC v09 §8.2: a virtual entry is a limit order resting against the recorded ask path. Its
        # window is in the future when it is sent, so it waits here, holding its slot and its cash,
        # until the next cycle reads the path (`settle`).
        self.pending = {}
        self.closed = []
        self.cooldown = {}
        self.stopped = []
        self.realized = 0.0
        self.rejections = {}
        # SPEC v06 §8: each book has its own daily stop, 2% below its equity at the session's open
        self.open_equity = None
        self.day_stop_level = None
        self.halted_for_day = False
        self.day_stop_hits = 0
        # DQ: the latency from the candle's close to the decision (§4.4), handed down by the engine -
        # its measured median once a session has been measured, else the declared 2 s (§10)
        self.latency_s = None

    # ---------------------------------------------------------------- the decision quote
    def decision_latency(self):
        if self.latency_s is not None:
            return float(self.latency_s)
        return float(self.cfg.get("decision_latency_declared_sec", 2.0))

    def decision_quote(self, market, sym, cand, decided, snap=None):
        """(quote, refusal) for one entry: the §4.4 decision quote and §4.2's two execution conditions.

        DQ, SPEC v10 §4.4 and §8.2: the decision quote is the last quote at or before the decision
        moment (the candle's close plus the latency), read from the streamed quote series, and the §5
        guards ask their questions of it - no quote (a missing bid or ask, or nothing at or before the
        decision moment), crossed, older than 5 s at the decision moment, and condition 7's spread -
        and condition 1's ask must clear the opening range on it. These books read the cycle's
        snapshot instead: the quote standing whenever the cycle reached them, a different quote from
        the replay's and from the one the accounts decide on.
        """
        if hasattr(market, "quote_at"):
            view = decision_view(market.quote_at(sym, decided))
        else:                       # a market with no series: its snapshot is the only quote there is
            s = snap if snap is not None else market.snapshot(sym)
            view = {"bid": s.get("bid"), "ask": s.get("ask"), "last": s.get("last"),
                    "quote_ts": s.get("quote_ts")}
        if view is None:
            return None, "no_quote"
        ok, spread, why = quote_valid(view, self.cfg, decided)
        view["spread_pct"] = spread
        if not ok:
            return view, why
        orh = (cand or {}).get("orh")
        if orh is not None and float(view["ask"]) <= float(orh):
            return view, "decision_ask_below_opening_range"
        return view, None

    def _refuse_entry(self, sym, why, view, decided, now, where="decision"):
        self._reject(sym, why)
        self.log("books.jsonl", {"kind": "book_entry_refused", "book": self.name, "symbol": sym,
                                 "reason": why, "at": where,
                                 "decision_time": decided.isoformat() if decided else None,
                                 "bid": (view or {}).get("bid"), "ask": (view or {}).get("ask"),
                                 "quote_ts": (view or {}).get("quote_ts"),
                                 "rule": "the §4.4 decision quote: the last quote at or before the "
                                         "candle's close plus the latency, through the §5 guards",
                                 "t": now.strftime("%H:%M")})

    # ---------------------------------------------------------------- sizing
    def deployed(self):
        # positions at market plus working buys at their limit, as the deployment cap counts them
        return (sum(p["qty"] * p["last"] for p in self.positions.values())
                + sum(o["reserved"] for o in self.pending.values()))

    def slots_used(self):
        return len(self.positions) + len(self.pending)

    def size_for(self, ask):
        # B8: the one sizing rule live and replay share, with the cash guard's reserve on the book's
        # start capital (it was 98% of the current cash, written out here a second time)
        qty, _notional, _why = sizing.size(
            self.equity, self.deployed(), self.cash, ask,
            position_pct=float(self.cfg["position_pct"]),
            deployment_pct=float(self.cfg["max_invested_pct"]),
            cash_guard_pct=float(self.cfg.get("cash_guard_pct", 98.0)),
            start_capital=self.start_capital)
        return qty

    def in_cooldown(self, sym, now):
        t = self.cooldown.get(sym)
        if not t:
            return False
        h, m = [int(x) for x in t.split(":")]
        return (now.hour * 60 + now.minute) - (h * 60 + m) < int(self.cfg.get("cooldown_minutes", 30))

    # ---------------------------------------------------------------- the minute
    def on_minute(self, now, candidates, market, force_flat=False, inplay=None):
        """GR-1 note: this book keeps its own copy of the flatten rule - `force_flat or hhmm >=
        cfg.flat_by` at the exits, and the same at the entry guard. That cfg is the static one this
        object was built with, not the day's calendar close, so on a 13:00 session it is 15:50. It is
        not wrong only because the engine always passes `force_flat`, which it computes from the
        session's own flat time; the safety of these three lines depends on that argument always being
        passed. A fifth reader GR-1 did not unify. If the books are ever driven without `force_flat`,
        this is the line that will be wrong first.
        """
        """Mark and exit what is open, then take what fits. `candidates` are ready signals."""
        if self.variant.get("stop") == "atr" and not self.variant.get("atr_mult"):
            if not getattr(self, "_warned_missing_k", False):
                self._warned_missing_k = True
                self.log("books.jsonl", {"kind": "book_parameter_missing", "book": self.name,
                                         "parameter": "atr_mult",
                                         "action": "no entries until the pool calibration produces k"})
            self.mark()
            return []
        hhmm = now.strftime("%H:%M")
        if self.open_equity is None:
            self.start_session(at=hhmm)
        self.settle(now, market)
        if self._daily_stop(now, market):
            self._cancel_pending(now, market, "daily_stop")
            self.mark()
            return []
        for sym in list(self.positions):
            p = self.positions[sym]
            snap = market.snapshot(sym)
            bid = float(snap.get("bid") or 0)
            last = float(snap.get("last") or 0)
            trigger = last or bid
            if not trigger:
                continue
            p["last"] = trigger
            # N1, SPEC v10 §7.6: the high-water mark is built from trade prints, never from the bid;
            # with no print it does not move
            if last:
                p["high_water"] = max(float(p.get("high_water") or p["entry"]), last)
            # the floor is a resting stop order at the broker, moved up by patching that leg as the
            # high-water mark rises: it survives the engine dying, and a gap through it fills below it
            floor = p.get("profit_floor")
            if floor is not None and float(p["high_water"]) >= float(floor) \
                    and p.get("floor_order_price") != round_half_up(float(floor)):
                before = p.get("floor_order_price")
                # B7: a price, rounded by the one shared half-up function the replay uses too
                p["floor_order_price"] = round_half_up(float(floor))
                self.log("books.jsonl", {"kind": "book_floor_order_moved", "book": self.name, "symbol": sym,
                                         "from": before, "to": p["floor_order_price"],
                                         "where": "resting stop order at the broker", "high_water": p["high_water"],
                                         "t": hhmm})
            rule = None
            # W1, SPEC v10 §7.12: one question for every exit this minute - is the quote missing,
            # crossed, older than the limit or wider than 0.30%? Asked of the whole quote, not its age
            # alone (`_quote_fresh` let a wide, crossed or one-sided quote through).
            qok, _qspread, qwhy = quote_valid(snap, self.cfg, now)
            defect = False
            # A2B-31: a stop triggers on a trade at or below the level and a gap fills at the triggering
            # bar's open (SPEC v06 §7, CL-15), so both are facts about a MINUTE, not about the single
            # last trade in this snapshot. Read on the snapshot they got the wrong answer twice: a
            # minute whose low went through the stop and closed back above it never triggered, and the
            # gap that finally did trigger was priced from the SESSION open - 90 on a name that entered
            # at 100, a 10% loss booked on a 0.65% stop. `trigger` is still the last trade, because the
            # trail is engine-decided, the marks are the last trade and the high-water mark is a print.
            bar = snap.get("last_bar") or {}
            # with no completed minute the last print is the only evidence there is, so it stands in
            # for the low and the high - the same fallback the paired ledger's `observe` makes when a
            # caller has only a last trade - and no gap can be claimed without a bar's open
            # W4, §7.6: with neither a bar nor a last trade there is no print, so no low and no high:
            # a missing low triggers nothing (it read 0.0, under every stop)
            lo = float(bar["l"]) if bar.get("l") is not None else (last or None)
            hi = float(bar["h"]) if bar.get("h") is not None else (last or None)
            bar_open = float(bar["o"]) if bar.get("o") is not None else None
            # a bar that closed at or before the entry cannot decide the entry's exit: its low was
            # printed before the order was sent, and a stop 0.65% under the ask is easily under that
            # low, so without this guard every entry would stop out on the candle it was decided on
            fresh = not bar or bar.get("t") != p.get("entry_bar_t")
            if fresh and lo is not None and lo <= p["stop"]:
                rule = "stop"
            elif fresh and p["target"] is not None and hi is not None \
                    and hi >= round(float(p["target"]) + 0.01, 2):
                # SPEC v06 §8: the target fills only when a trade prints at least a cent above it. A
                # touch alone does not fill a resting limit in the queue.
                rule = "target"
            elif fresh and p.get("profit_floor") is not None and p.get("floor_order_price") is not None \
                    and lo is not None and lo <= float(p["floor_order_price"]):
                # the resting order only exists once the trade has been that far up: before that the
                # only stop is the original one. It fills at the bid, which a gap can put below the floor
                rule = "profit_floor"
            elif p.get("giveback_pct") and p.get("profit_floor") is not None \
                    and float(p["high_water"]) >= float(p["profit_floor"]):
                # a 40% giveback of the gain from the high-water mark, never below the profit floor
                gain = float(p["high_water"]) - float(p["entry"])
                trail = float(p["entry"]) + (1 - float(p["giveback_pct"]) / 100.0) * gain
                # B7: the trail is a price level, rounded half-up by the shared function, and the
                # trigger is judged against that rounded level - the level the replay's floor uses
                trail = round_half_up(max(trail, float(p["profit_floor"])))
                p["trail_level"] = trail
                # N1, §7.6: the trail triggers on a trade print only; a bid alone triggers nothing
                if last and last <= trail:
                    if qok:
                        rule = "trail_giveback"
                    else:
                        # W1, §7.12: an engine-decided exit waits for a valid quote for at most three
                        # completed candles (or the flatten), then sells at market as a quote defect;
                        # the resting floor does not wait
                        waited = int(p.get("quote_defect_candles") or 0) + 1
                        p["quote_defect_candles"] = waited
                        if waited >= QUOTE_DEFECT_MAX_CANDLES:
                            rule, defect = "trail_giveback", True
                        elif not p.get("trail_deferred_logged"):
                            p["trail_deferred_logged"] = True
                            self.log("books.jsonl", {"kind": "trail_deferred_stale_quote", "book": self.name,
                                                     "symbol": sym, "quote_ts": snap.get("quote_ts"),
                                                     "reason": qwhy, "waited_candles": waited,
                                                     "bound": QUOTE_DEFECT_MAX_CANDLES, "t": hhmm})
            if qok:
                # S2's rule for the books: a good quote ends the wait, so a later defect counts afresh
                p.pop("quote_defect_candles", None)
                p.pop("trail_deferred_logged", None)
            if rule is None and (force_flat or hhmm >= self.cfg.get("flat_by", "15:50")):
                rule = "time"
                defect = not qok        # §7.12: the flatten never waits; a defective quote is recorded
            if rule:
                level = float(p["stop"]) if rule in ("stop", "profit_floor") else None
                if rule == "target":
                    # a target is a resting LIMIT sell: it fills at its own price, not at the bid. The
                    # stop is a market order and fills at the bid. The asymmetry is deliberate.
                    self._close(sym, round(float(p["target"]), 2), rule, now,
                                trigger=hi if (fresh and bar) else trigger,
                                trigger_source="bar_high" if (fresh and bar)
                                else ("last_trade" if last else "bid"),
                                exit_source="target level")
                    continue
                if rule == "profit_floor" and p.get("floor_order_price"):
                    level = float(p["floor_order_price"])
                # §7.12, §7.9: with no valid quote a stop fills at its level (or the open on a gap) and
                # a market exit is marked against the last trade - never at a defective quote's bid
                exit_px, source = self._exit_price(rule, level, bid if qok else 0.0, last, bar_open)
                gap = round(float(p["floor_order_price"]) - exit_px, 2) \
                    if rule == "profit_floor" and p.get("floor_order_price") else None
                self._close(sym, exit_px, rule, now,
                            trigger=lo if (fresh and bar) else trigger,
                            trigger_source="bar_low" if (fresh and bar)
                            else ("last_trade" if last else "bid"),
                            exit_source=source,
                            floor_price=p.get("floor_order_price"), floor_gap_cents=gap,
                            quote_defect=defect)
        if force_flat or hhmm >= self.cfg.get("flat_by", "15:50"):
            self.mark()
            return []
        if self.halted_for_day:
            self.mark()
            return []
        if inplay is not None and self.variant.get("inplay_filter"):
            candidates = [c for c in candidates if inplay(c.get("symbol"))]
        taken = []
        for c in sorted(candidates, key=lambda x: -(x.get("rel_strength") or 0)):
            sym = c["symbol"]
            if sym in self.positions or sym in self.pending or sym in self.stopped:
                continue
            if self.in_cooldown(sym, now):
                self._reject(sym, "cooldown")
                continue
            if self.slots_used() >= int(self.cfg.get("max_positions", 2)):
                self._reject(sym, "no_slot")
                continue
            snap = market.snapshot(sym)
            # DQ, SPEC v10 §4.4 and §8.2: the decision is the quote at the candle's close plus the
            # latency, and the order is sent at that moment and arrives 500 ms later - the replay's
            # instants (`entry_window_start_s`, `rest_against_path`), not the cycle's. A cycle that
            # runs before the decision moment holds the order on the newest quote it has, and the
            # cycle that reads the window re-reads the decision quote once the series covers it
            # (`settle`). No quote at or before the decision moment is §5's "No quote": refused.
            latency = self.decision_latency()
            if latency > 60.0:
                self._refuse_entry(sym, "latency_above_60s", None, None, now)
                continue
            decided = decision_time(c, latency, now)
            view, why = self.decision_quote(market, sym, c, decided, snap)
            if why:
                self._refuse_entry(sym, why, view, decided, now)
                continue
            ask = float(view["ask"])
            # SPEC v09 §8.2: the limit rule of §6 against the recorded ask path, each book at its own
            # offset (V5 at 5 bps capped at 6). The order is SENT at the decision moment, meets the
            # quote standing when it arrives (EA-20, 500 ms) and rests for the entry window; what it
            # pays is decided at the next cycle, when that path exists. A2B-29 still holds: a
            # marketable limit pays the ask it meets, never the limit.
            limit_px, bps, cap_bps = book_entry_limit(ask, self.variant, self.cfg)
            qty = self.size_for(ask)
            if qty < 1:
                self._reject(sym, "size")
                continue
            arrival = decided + timedelta(seconds=ORDER_ARRIVAL_S)
            minute_end = arrival.replace(second=0, microsecond=0) + timedelta(minutes=1)
            end = min(arrival + timedelta(seconds=float(self.cfg.get("entry_window_sec", 10))), minute_end)
            reserved = round(qty * limit_px, 2)
            self.cash -= reserved
            self.pending[sym] = {"symbol": sym, "qty": qty, "ask": ask, "limit": limit_px,
                                 "entry_offset_bps": bps, "entry_offset_cap_bps": cap_bps,
                                 "sent": decided.isoformat(), "arrival": arrival.isoformat(),
                                 "decision_quote_ts": view.get("quote_ts"),
                                 "decision_final": decided <= now, "orh": c.get("orh"),
                                 "end": end.isoformat(), "reserved": reserved,
                                 "t_sent": now.strftime("%H:%M"),
                                 # A2B-31: the bar that was already closed when the order was sent
                                 "entry_bar_t": (snap.get("last_bar") or {}).get("t"),
                                 "rank": c.get("rank"), "rel_strength": c.get("rel_strength"),
                                 "atr14": c.get("atr14")}
            if hasattr(market, "pin_quotes"):
                market.pin_quotes(sym)
            taken.append(sym)
            self.log("books.jsonl", {"kind": "book_entry_sent", "book": self.name, "symbol": sym,
                                     "qty": qty, "ask": ask, "limit": limit_px,
                                     "entry_offset_bps": bps, "entry_offset_cap_bps": cap_bps,
                                     "decision_time": decided.isoformat(),
                                     "decision_quote_ts": view.get("quote_ts"),
                                     "decision_latency_sec": latency,
                                     "arrival": arrival.isoformat(), "window_end": end.isoformat(),
                                     "arrival_delay_sec": ORDER_ARRIVAL_S, "t": now.strftime("%H:%M")})
        self.mark()
        return taken

    def settle(self, now, market):
        """Read each sent order's resting window from the recorded quotes, once the window is over.

        The order meets the quote standing at its arrival: at or under the limit, it fills there at
        that ask. Otherwise it rests until the window ends and fills at the first ask at or under the
        limit. Otherwise there is no entry, and that is logged. The same three outcomes, in the same
        order, as the replay's `rest_against_path` (§8.2, §11.3 EA-20).
        """
        for sym in list(self.pending):
            o = self.pending[sym]
            arrival, end = parse_iso(o["arrival"]), parse_iso(o["end"])
            if now < end:
                continue
            if not o.get("decision_final", True) and hasattr(market, "quote_at"):
                # DQ: sent by a cycle that ran before the decision moment, on the newest quote it had.
                # The series now covers that moment, so the decision quote itself is read, guarded
                # and, if it differs, prices the order.
                o["decision_final"] = True
                decided = parse_iso(o["sent"])
                view, why = self.decision_quote(market, sym, {"orh": o.get("orh")}, decided)
                if why:
                    del self.pending[sym]
                    self.cash += o["reserved"]
                    if hasattr(market, "unpin_quotes"):
                        market.unpin_quotes(sym)
                    self._refuse_entry(sym, why, view, decided, now, where="settle")
                    continue
                if (float(view["ask"]) != float(o["ask"])
                        or view.get("quote_ts") != o.get("decision_quote_ts")):
                    limit_px, bps, cap_bps = book_entry_limit(view["ask"], self.variant, self.cfg)
                    self.log("books.jsonl", {"kind": "book_decision_quote_revised", "book": self.name,
                                             "symbol": sym, "decision_time": o["sent"],
                                             "ask_held": o["ask"], "ask": float(view["ask"]),
                                             "limit_held": o["limit"], "limit": limit_px,
                                             "quote_ts": view.get("quote_ts"),
                                             "t": now.strftime("%H:%M")})
                    o.update({"ask": float(view["ask"]), "limit": limit_px, "entry_offset_bps": bps,
                              "entry_offset_cap_bps": cap_bps,
                              "decision_quote_ts": view.get("quote_ts")})
            standing, events = (market.quote_path(sym, arrival, end)
                                if hasattr(market, "quote_path") else (None, []))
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
            del self.pending[sym]
            self.cash += o["reserved"]
            if hasattr(market, "unpin_quotes"):
                market.unpin_quotes(sym)
            window = {"limit": limit, "ask_at_send": o["ask"], "ask_at_arrival": ask0,
                      "high_ask": max(asks) if asks else None, "low_ask": min(asks) if asks else None,
                      "quote_updates": len(events), "fill_how": how,
                      "arrival": o["arrival"], "window_end": o["end"]}
            if fill_px is None:
                self._reject(sym, "unfilled")
                self.log("books.jsonl", dict(window, kind="book_entry_unfilled", book=self.name,
                                             symbol=sym, qty=o["qty"], t_sent=o["t_sent"],
                                             reason=("no recorded quote covers the window"
                                                     if how == "no_quote_path" else
                                                     "the ask never came back to the limit in the window"),
                                             t=now.strftime("%H:%M")))
                continue
            # V5O: the second the order filled, so V0 and V5 on the same send can be compared
            window["fill_t"] = fill_t.isoformat() if hasattr(fill_t, "isoformat") else fill_t
            self._open(sym, o, round(fill_px, 2), fill_t, window)

    def _cancel_pending(self, now, market, why):
        """Working buys withdrawn before their window is read (the book's own daily stop)."""
        for sym in list(self.pending):
            o = self.pending.pop(sym)
            self.cash += o["reserved"]
            if hasattr(market, "unpin_quotes"):
                market.unpin_quotes(sym)
            self.log("books.jsonl", {"kind": "book_entry_unfilled", "book": self.name, "symbol": sym,
                                     "qty": o["qty"], "limit": o["limit"], "reason": why,
                                     "t": now.strftime("%H:%M")})

    def _open(self, sym, o, entry_px, fill_t, window):
        """Book the fill: the levels and the costs from the price paid (§6.4, §6.8, §8.2)."""
        qty = o["qty"]
        stop = self._stop_for(entry_px, {"atr14": o.get("atr14")})
        target = round_half_up(entry_px * (1 + float(self.cfg["take_profit_pct"]) / 100.0)) \
            if self.variant.get("target", True) else None
        floor = (round_half_up(entry_px * (1 + float(self.variant["profit_floor_pct"]) / 100.0))
                 if self.variant.get("profit_floor_pct") else None)
        sent = parse_iso(o["sent"])
        t_in = (fill_t.astimezone(sent.tzinfo) if sent is not None and sent.tzinfo else fill_t
                ).strftime("%H:%M")
        self.positions[sym] = {"symbol": sym, "qty": qty, "entry": entry_px, "stop": stop,
                               "target": target, "last": entry_px, "t_in": t_in,
                               "ask": o["ask"], "limit": o["limit"],
                               "entry_offset_bps": o.get("entry_offset_bps"),
                               "fill_how": window["fill_how"],
                               # A2B-31: the bar that was already closed when the order was sent.
                               # Its low is older than the order, so it cannot decide the exit.
                               "entry_bar_t": o.get("entry_bar_t"),
                               "profit_floor": floor, "giveback_pct": self.variant.get("giveback_pct"),
                               "floor_order_price": None, "high_water": entry_px,
                               "rank": o.get("rank"), "rel_strength": o.get("rel_strength"),
                               "atr": o.get("atr14"), "stop_mode": self.variant.get("stop", "pct")}
        entry_slip = replay_slip_cost(entry_px, qty)
        entry_commission = REPLAY_COMMISSION_PER_SHARE * qty
        self.positions[sym]["entry_slip"] = entry_slip
        self.positions[sym]["entry_commission"] = entry_commission
        self.cash -= qty * entry_px + entry_commission + entry_slip
        self.log("books.jsonl", {"kind": "book_entry", "book": self.name, "symbol": sym, "qty": qty,
                                 "entry": entry_px, "ask": o["ask"], "limit": o["limit"],
                                 "stop": stop, "target": target,
                                 "costs": {"commission": round(entry_commission, 2),
                                           "slippage": round(entry_slip, 2)},
                                 "window": window,
                                 "stop_mode": self.variant.get("stop"), "t": t_in})
        self.mark()

    def _stop_for(self, ask, sig):
        if self.variant.get("stop") == "atr":
            a = sig.get("atr14")
            if a:
                mult = float(self.variant.get("atr_mult", 1.0))
                return round_half_up(ask - mult * float(a))
        return round_half_up(ask * (1 - float(self.cfg["stop_loss_pct"]) / 100.0))

    def _exit_price(self, rule, level, bid, last, bar_open):
        """§7 CL-15 for one exit: where the sell actually got done, and which of the three cases it was.

        A stop or a floor is a market sell triggered by a trade at or below its level, so it fills at
        the triggering bar's open when the bar gapped through the level, else at the bid, never ABOVE
        the level, and at the level itself when there is no usable quote. A bid above the level cannot
        be the price the stop got - the trigger was a trade under it - and booking it there flatters
        every loss. A time or trail exit is not a stop: it goes out at the market, so the bid is the
        price, and the last trade is the fallback when the quote is missing.
        """
        if rule in ("stop", "profit_floor") and level is not None:
            if bar_open is not None and bar_open <= level:
                return round(float(bar_open), 2), "gap open"
            if bid:
                return round(min(float(bid), level), 2), "bid"
            return round(float(level), 2), "level, no quote"
        if bid:
            return round(float(bid), 2), "bid"
        if last:
            return round(float(last), 2), "last_trade"
        return None, "no quote"

    def _quote_fresh(self, snap, now):
        """The gate on every engine-decided exit: a quote older than max_quote_age_sec is not a quote."""
        ts = snap.get("quote_ts")
        if not ts:
            return False
        try:
            ts_dt = parse_iso(ts)
            if ts_dt is None:
                return False
            if ts_dt.tzinfo is None:
                ts_dt = ts_dt.replace(tzinfo=timezone.utc)
            now_utc = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
            age = (now_utc - ts_dt.astimezone(timezone.utc)).total_seconds()
        except Exception:
            return False
        return -5.0 <= age <= float(self.cfg.get("max_quote_age_sec", 60))

    def _close(self, sym, px, rule, now, trigger=None, trigger_source=None, exit_source=None,
               floor_price=None, floor_gap_cents=None, quote_defect=False):
        """Close one position, charging the replay's two cost lines on both executions.

        GR-16: this booked `(px - entry) * qty` and the entry paid `qty * entry_px`, so a live book
        carried no commission and no 0.02% line while the replay's BookAccount charges both. The
        books exist to be read beside the replay's; a gross live book is not that book.
        """
        p = self.positions.pop(sym)
        gross = (px - p["entry"]) * p["qty"]
        entry_slip = float(p.get("entry_slip") or 0.0)
        exit_slip = replay_slip_cost(px, p["qty"])
        exit_commission = REPLAY_COMMISSION_PER_SHARE * p["qty"]
        commission = float(p.get("entry_commission") or 0.0) + exit_commission
        pnl = gross - commission - entry_slip - exit_slip
        self.cash += p["qty"] * px - exit_commission - exit_slip
        self.realized += pnl
        rec = dict(p, exit=px, rule=rule, pnl=round(pnl, 2), gross=round(gross, 2),
                   costs={"commission": round(commission, 2),
                          "slippage": round(entry_slip + exit_slip, 2)},
                   t_out=now.strftime("%H:%M"),
                   trigger_price=trigger, trigger_source=trigger_source, exit_source=exit_source,
                   floor_price=floor_price, floor_gap_cents=floor_gap_cents,
                   quote_defect=bool(quote_defect))
        self.closed.append(rec)
        self.cooldown[sym] = now.strftime("%H:%M")
        if rule == "stop":
            self.stopped.append(sym)
        # A2B-41: the row carries its session date. A reused PT_HOME keeps its log directory, so a
        # report that counted every book_exit in the file published the previous session's trades in
        # the day's totals.
        self.log("books.jsonl", {"kind": "book_exit", "day": now.strftime("%Y-%m-%d"),
                                 "book": self.name, "symbol": sym, "qty": p["qty"],
                                 "entry": p["entry"], "exit": px, "rule": rule, "pnl": round(pnl, 2),
                                 "gross": round(gross, 2), "costs": rec["costs"],
                                 "trigger_price": trigger, "trigger_source": trigger_source,
                                 "exit_source": exit_source, "floor_price": floor_price,
                                 "floor_gap_cents": floor_gap_cents, "t": now.strftime("%H:%M")})

    def mark(self):
        # a working buy's reservation is still the book's money until the order fills or is cancelled
        self.equity = (self.cash + sum(p["qty"] * p["last"] for p in self.positions.values())
                       + sum(o["reserved"] for o in self.pending.values()))

    def start_session(self, at=None):
        """Fix the book's daily stop at 2% below its equity at the session's open.

        SPEC v06 §8: the book's own stop, independent of every other book. It liquidates at the first
        valid bid and takes no entries for the rest of that session.
        """
        self.open_equity = float(self.equity)
        self.day_stop_level = round_half_up(self.open_equity * (1 - float(self.cfg.get("daily_stop_pct", 2.0)) / 100.0))
        self.halted_for_day = False
        self.log("books.jsonl", {"kind": "book_daily_stop_set", "book": self.name,
                                 "open_equity": round(self.open_equity, 2),
                                 "level": self.day_stop_level, "at": at,
                                 "rule": "2% below the book's equity at the session's open; liquidate at "
                                         "the first valid bid, no entries for the rest of the session"})
        return self.day_stop_level

    def _daily_stop(self, now, market):
        """The book's own stop: liquidate at the first valid bid, then take nothing more today."""
        if self.halted_for_day or self.day_stop_level is None:
            return False
        for sym, p in self.positions.items():      # mark at this minute's prices before judging
            snap = market.snapshot(sym) if market else {}
            px = float(snap.get("last") or snap.get("bid") or 0)
            if px:
                p["last"] = px
        self.mark()
        if self.equity > self.day_stop_level:
            return False
        self.halted_for_day = True
        self.day_stop_hits += 1
        hhmm = now.strftime("%H:%M")
        sold = []
        for sym in list(self.positions):
            p = self.positions[sym]
            snap = market.snapshot(sym) if market else {}
            bid = float(snap.get("bid") or 0)
            valid, _spread, why = quote_valid(snap, self.cfg, now)
            level = bid if (valid and bid) else float(p.get("last") or p["entry"])
            # His rule 3, 2026-12-12: the daily stop sells at market immediately, no waiting at all,
            # and is classified quote_defect if the quote is bad. It is a protection tool, like the stop.
            self._close(sym, level, "daily_stop", now, trigger=p.get("last"),
                        trigger_source="last_trade",
                        exit_source="bid" if (valid and bid) else "level, no valid bid",
                        # W1, §7.12: a wide spread is a defective quote like the rest
                        quote_defect=not valid)
            sold.append(sym)
        self.log("books.jsonl", {"kind": "book_daily_stop", "book": self.name, "at": hhmm,
                                 "open_equity": round(self.open_equity, 2),
                                 "level": self.day_stop_level, "equity": round(self.equity, 2),
                                 "liquidated": sold,
                                 "rule": "2% below the session's opening equity: liquidate at the first valid "
                                         "bid, no entries for the rest of the session"})
        return True

    def _reject(self, sym, why):
        self.rejections[why] = self.rejections.get(why, 0) + 1

    def summary(self):
        wins = [c for c in self.closed if c["pnl"] > 0]
        return {"book": self.name, "variant": self.variant, "variant_hash": book_hash(self.variant),
                "equity": round(self.equity, 2), "realized": round(self.realized, 2),
                "trades": len(self.closed), "open": len(self.positions),
                "win_rate": round(len(wins) / len(self.closed) * 100, 1) if self.closed else None,
                "return_pct": round((self.equity / self.start_capital - 1) * 100, 3),
                "rejections": dict(self.rejections)}


class BookSet:
    """The declared books, advanced together on the same minute."""

    def __init__(self, cfg, log, start_capital=None):
        self.cfg = cfg
        self.log = log
        self.books = {name: VirtualBook(name, v, cfg, log, start_capital)
                      for name, v in (cfg.get("books") or {}).items()}
        self.declared = False
        self.latency_s = None       # DQ: the engine's decision latency, handed to every book

    def declare(self, at=None):
        """Write the declaration before the first session. A book added later is not comparable."""
        doc = {name: {"label": b.variant.get("label"), "params": b.variant, "hash": book_hash(b.variant)}
               for name, b in self.books.items()}
        self.log("books.jsonl", {"kind": "books_declared", "at": at, "books": doc,
                                 "note": "all virtual, all enter on the §6 limit against the ask path (V5 at "
                                         "5 bps, cap 6 bps) and sell the bid, each with its own "
                                         "slots, cash and cooldown; every stop triggers on the last trade "
                                         "price and sells at the bid, and each exit records which price "
                                         "set it off; V1 and V4 trade only the top twenty by relative "
                                         "volume at 09:35; V2's k is calibrated on the pool, never on the "
                                         "trades"})
        self.declared = True
        return doc

    def on_minute(self, now, candidates, market, force_flat=False, inplay=None):
        out = {}
        for name, book in self.books.items():
            if book.variant.get("posthoc_only"):
                continue
            book.latency_s = self.latency_s
            out[name] = book.on_minute(now, candidates, market, force_flat=force_flat, inplay=inplay)
        return out

    def summaries(self):
        return {name: b.summary() for name, b in self.books.items()}


def apply_inplay_filter(v0_trades, preopen_by_symbol, cfg):
    """V1 measured from V0's log: keep only the trades whose name was in play that morning.

    `preopen_by_symbol` maps a symbol to its pre-open record (gap_pct, premarket_ratio). A trade
    with no record is removed and counted as such, because an unmeasured name cannot be shown to
    have been in play. This is the only honest way to report a filter that only removes trades.
    """
    rule = cfg.get("inplay") or {}
    min_gap = float(rule.get("min_gap_pct") or 0.0)
    min_ratio = float(rule.get("min_premarket_volume_ratio") or 0.0)

    def in_play(sym):
        rec = preopen_by_symbol.get(sym) or {}
        gap = rec.get("gap_pct")
        ratio = rec.get("premarket_ratio")
        if gap is None:
            return False
        if abs(float(gap)) < min_gap:
            return False
        if ratio is not None and float(ratio) < min_ratio:
            return False
        return True

    kept = [t for t in v0_trades if in_play(t.get("symbol"))]
    removed = [t for t in v0_trades if not in_play(t.get("symbol"))]
    return {"book": "V1", "method": "post-hoc filter over V0's trades",
            "thresholds": {"min_gap_pct": min_gap, "min_premarket_volume_ratio": min_ratio,
                           "decided": bool(rule.get("decided"))},
            "kept": len(kept), "removed": len(removed),
            "pnl_kept": round(sum(float(t.get("pnl") or 0) for t in kept), 2),
            "pnl_removed": round(sum(float(t.get("pnl") or 0) for t in removed), 2),
            "trades": [{"symbol": t.get("symbol"), "pnl": t.get("pnl"), "rule": t.get("rule")} for t in kept]}


MISSED_DECISION_RULE = (
    "DECLARED BEFORE THE FIRST SESSION, NOT TO BE EDITED ONCE RESULTS EXIST. After ten sessions, "
    "each group is judged on its own and each group moves only its own lever; the two are never "
    "combined into one verdict, and neither lever ever moves on the other group's evidence. "
    "ran (the ask never came back to the limit): the lever is the entry offset, one step to 5 bps "
    "with a 6 bps cap. returned (the ask came back inside the window): the lever is the entry "
    "window, one step from 10 s to 20 s, and 20 s is the last step because the window never goes "
    "beyond it. A step is taken only if that group's mean percent return per trade after costs "
    "beats the filled set's by more than one standard error and the group holds at least twenty "
    "trades. Otherwise nothing moves. V5 confirms an offset change as a whole portfolio before it "
    "goes live.")


def lever_steps(cfg=None):
    """Each group's own lever, with the step it may take and where it already sits.

    SPEC v06 §9, DECIDED 12 Dec, corrects v1.20: widening the offset for both groups made the missed
    book measure a strategy nobody agreed to. The returned group's lever is the window (10 s -> 20 s,
    and 20 s is the last step); the ran group's lever is the offset (to V5's 5 bps, cap 6 bps).
    """
    ex = ((cfg or {}).get("execution") or {})
    off0 = float(ex.get("entry_limit_offset_bps", 2) or 0)
    cap0 = float(ex.get("entry_limit_cap_bps", 3) or 0)
    win0 = float(ex.get("entry_window_sec", 10) or 0)
    return {
        "ran": {"lever": "entry offset",
                "from": {"entry_offset_bps": off0, "entry_offset_cap_bps": cap0},
                "to": {"entry_offset_bps": 5, "entry_offset_cap_bps": 6},
                "at_final_step": off0 >= 5,
                "note": "one step, to V5's 5 bps with a 6 bps cap"},
        "returned": {"lever": "entry window",
                     "from": {"entry_window_sec": win0},
                     "to": {"entry_window_sec": 20},
                     "at_final_step": win0 >= 20,
                     "note": "one step, 10 s -> 20 s; 20 s is the last step, the window never goes beyond it"},
        "unclear": None,
    }


class MissedBook:
    """The counterfactual book for entries cancelled unfilled, priced where the market actually was.

    An unfilled order is not a neutral event: the ones that miss are the ones where price ran. This
    book therefore does not credit the miss at its limit price, which the market never reached. It
    prices the virtual entry at the first ask after the cancellation, which is what a wider limit
    would have paid, and follows it under both real exit rules, A's and B's, with the same stop, the
    same target, the same spread gate, the same 15:50 and the same costs.

    Results are compared in percent of notional per trade, never in dollars, because position sizes
    differ. And a wider limit would have taken a slot, so the trade that actually took that slot is
    displaced: its result is recorded against the missed trade and subtracted when the portfolios are
    compared. The comparison is portfolio against portfolio, not trade against trade.

    The ask path after each cancellation is recorded for a short window, and for three candidate
    offsets (3, 5 and 10 basis points) the book records whether the order would have filled and at
    what price, so the answer is how wide we would need to go rather than yes or no.
    """

    BOOK = "M"
    CANDIDATE_BPS = (3, 5, 10)

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        # every missed trade that did NOT become a row, and why. Three places used to drop one
        # without a record (`if ask <= 0: return None`, a duplicate register, `qty < 1`), and the
        # summary then reported `count: len(rows)` as the missed trades - so a minute of missing
        # quotes shrank the denominator and quietly raised every would_have_filled / of ratio.
        self.dropped = []
        self.windows_seen = {}
        self.positions = {}
        self.closed = []
        self.pending = []
        self.ask_path = {}
        self.declared = False
        self.sessions_seen = 0

    # ---------------------------------------------------------------- declaration
    def declare(self, at=None):
        if self.declared:
            return
        self.declared = True
        self.log("books.jsonl", {"kind": "missed_book_declared", "book": self.BOOK, "at": at,
                                 "decision_rule": MISSED_DECISION_RULE,
                                 "entry_price": "first ask after the cancellation, not the limit price",
                                 "exits": "identical to the real book: A rules and B rules, same stop, target, "
                                          "spread gate, 15:50 and costs",
                                 "comparison": "mean percent of notional per trade after costs, missed against "
                                               "filled, portfolio against portfolio, displaced trade subtracted",
                                 "why_v5_decides": "every signal sends an order, so the missed set already holds every "
                                                   "unfilled order, winners and losers alike; V5 is needed because slot "
                                                   "occupancy, cash, cooldown and the ordering of later trades are only "
                                                   "visible in a whole portfolio, and because the missed entry price is "
                                                   "estimated while a wider limit fills inside the window at its own price",
                                 "levers": lever_steps(self.cfg),
                                 "candidate_offsets_bps": list(self.CANDIDATE_BPS)})

    # ---------------------------------------------------------------- registration
    def _drop(self, rec, reason, now):
        """A missed trade that will not be priced, recorded rather than discarded."""
        row = {"symbol": (rec or {}).get("symbol"), "order_id": (rec or {}).get("order_id"),
               "reason": reason, "at": now.strftime("%H:%M") if hasattr(now, "strftime") else str(now),
               "qty": (rec or {}).get("qty"), "decision_ask": (rec or {}).get("decision_ask")}
        self.dropped.append(row)
        self.log("decisions.jsonl", dict(row, kind="missed_dropped", book=self.BOOK))
        return None

    def register(self, rec, now, market, windows=None):
        """Queue a missed entry. It opens once the window record says which group it belongs to."""
        for oid, w in (windows or {}).items():
            if isinstance(w, dict):
                self.windows_seen[oid] = w
        if any(p["symbol"] == rec.get("symbol") for p in self.pending) or rec.get("symbol") in self.positions:
            return self._drop(rec, "already_pending_or_positioned", now)
        self.pending.append(dict(rec, cancel_at=now.strftime("%H:%M")))
        return self._try_open(rec.get("symbol"), now, market, windows)

    def _try_open(self, sym, now, market, windows=None):
        rec = next((p for p in self.pending if p["symbol"] == sym), None)
        if rec is None or market is None:
            return None
        w = (windows or {}).get(rec.get("order_id"))
        if w is None and rec.get("require_window", True) and windows is not None:
            return None                     # the window is still open: the group is not known yet
        mech = (w or {}).get("mechanism") or {}
        if mech.get("quote_unknown"):
            # a window with no ask in it says nothing about the limit, so it is not grouped at all:
            # the group is what the report turns into a lever, and an outage must not become one
            group, px_rule = "quote_unknown", "no ask in the window, so no price and no group"
        elif mech.get("returned_to_limit"):
            # SPEC v06 §9: a cancelled entry opens the missed position at the FIRST ASK AFTER THE
            # CANCEL, for both groups. Pricing the returned group at the limit would quietly assume
            # the fill the cancel is evidence we did not get: the missed book measures what the trade
            # would have cost when we would have acted, not the price we hoped for.
            group, px_rule = ("returned", "first ask after the cancellation (the ask came back, but "
                              "the fill is not assumed)")
        elif mech.get("ask_never_approached"):
            group, px_rule = "ran", "first ask after the cancellation (the market never came back)"
        else:
            group, px_rule = "unclear", "first ask after the cancellation (ambiguous window)"
        snap = market.snapshot(sym)
        ask = float(snap.get("ask") or 0)
        after = (w or {}).get("after_cancel_samples") or []
        entry_ask = float((after[0] if after else {}).get("ask") or 0) or ask
        if group == "returned" and not entry_ask:
            entry_ask = float(rec.get("limit_price") or 0)
        ask = entry_ask or ask
        if ask <= 0:
            self.pending.remove(rec)
            return self._drop(rec, "no_price", now)
        qty = int(rec.get("qty") or 0)
        if qty < 1:
            self.pending.remove(rec)
            return self._drop(rec, "qty_below_one", now)
        decision_ask = float(rec.get("decision_ask") or ask)
        stop, target = rec.get("stop"), rec.get("target")
        if stop is None or target is None:
            stop, target = entry_levels_for(decision_ask, self.cfg)
        pos = {"symbol": sym, "order_id": rec.get("order_id"), "group": group,
               "entry_rule": px_rule, "qty": qty, "entry": ask, "decision_ask": decision_ask,
               "stop": float(stop), "target": float(target), "last": ask,
               "t_in": now.strftime("%H:%M"), "cancel_at": rec.get("cancel_at"),
               "notional": round(qty * ask, 2),
               "a": {"open": True, "exits": []},
               "b": {"first_open": True, "second_open": True, "at_target": False,
                     "qty_first": qty // 2, "qty_second": qty - qty // 2,
                     "second_stop": float(stop), "exits": []},
               "asks": [], "candidates": {str(b): {"filled": False, "price": None, "t": None}
                                          for b in self.CANDIDATE_BPS},
               "displaced": None}
        self.positions[sym] = pos
        self.pending.remove(rec)
        self.ask_path[sym] = []
        self.log("books.jsonl", {"kind": "book_entry", "book": self.BOOK, "symbol": sym, "qty": qty,
                                 "entry": ask, "stop": stop, "target": target, "t": pos["t_in"],
                                 "group": group, "entry_rule": px_rule,
                                 "note": "entry cancelled unfilled; priced by its group"})
        return pos

    # ---------------------------------------------------------------- the minute
    def on_minute(self, now, market, force_flat=False, signals=None, windows=None):
        hhmm = now.strftime("%H:%M")
        for sym in list(self.pending):
            self._try_open(sym, now, market, windows)
        for sym in list(self.positions):
            p = self.positions[sym]
            snap = market.snapshot(sym) if market else {}
            bid = float(snap.get("bid") or 0)
            last = float(snap.get("last") or 0)
            ask = float(snap.get("ask") or 0)
            path = self.ask_path.setdefault(sym, [])
            if ask:
                path.append({"t": hhmm, "ask": ask, "bid": bid or last})
            self._candidates(p, ask, hhmm)
            valid, _spread, _why = quote_valid(snap, self.cfg, now)
            mark = bid if (valid and bid) else (last or bid)
            if not mark:
                continue
            p["last"] = mark
            sig = (signals or {}).get(sym) or {}
            self._exit_a(p, mark, last, hhmm, force_flat)
            self._exit_b(p, mark, last, sig, hhmm, force_flat)
            if not p["a"]["open"] and not p["b"]["first_open"] and not p["b"]["second_open"]:
                self._finish(p, hhmm)

    def _candidates(self, p, ask, hhmm):
        if not ask:
            return
        for bps in self.CANDIDATE_BPS:
            c = p["candidates"][str(bps)]
            if c["filled"]:
                continue
            limit = round(p["decision_ask"] * (1 + bps / 10000.0), 4)
            if ask <= limit:
                c.update({"filled": True, "price": ask, "t": hhmm, "limit": round(limit, 2)})

    def _exit_a(self, p, mark, last, hhmm, force_flat):
        a = p["a"]
        if not a["open"]:
            return
        rule = None
        # the trigger is the last trade; `mark` is only the price of the market sale (SPEC v06 §7, §8)
        if last and last <= p["stop"]:
            rule = "stop"
        elif last and last >= round(float(p["target"]) + 0.01, 2):
            rule = "target"
        elif force_flat or hhmm >= (self.cfg.get("flat_by") or "15:50"):
            rule = "time"
        if rule:
            a["open"] = False
            # the target is a limit sell and fills at its own price; a stop is a market sell at the
            # bid. A stop can never fill above its own level: when the bid at the touch sits above the
            # level (the print went through it), the fill is min(bid, level). With no quote the mark is
            # the level itself, and on a gap the mark is the open, which is already below it.
            if rule == "target":
                px = round(float(p["target"]), 2)
            elif rule == "stop":
                px = round(min(float(mark), float(p["stop"])), 2)
            else:
                px = round(mark, 2)
            a["exits"].append({"t": hhmm, "px": px, "qty": p["qty"], "rule": rule})

    def _exit_b(self, p, mark, last, sig, hhmm, force_flat):
        b = p["b"]
        target_hit = round(float(p["target"]) + 0.01, 2)
        # EMA9 and VWAP are judged on the completed candle's close, never on a tick through them
        age = sig.get("bar_age_sec")
        close = sig.get("bar_c") if (age is not None and 0 <= float(age) <= 180) else None
        if b["first_open"]:
            if last and last <= p["stop"]:
                self._b_exit(p, "first", mark, "stop", hhmm)
            elif last and last >= target_hit:
                self._b_exit(p, "first", round(float(p["target"]), 2), "target", hhmm)
                b["at_target"] = True
                b["second_stop"] = p["entry"]
            elif force_flat:
                self._b_exit(p, "first", mark, "time", hhmm)
        if b["second_open"]:
            if b["at_target"]:
                if last and last <= b["second_stop"]:
                    self._b_exit(p, "second", mark, "breakeven", hhmm)
                elif close and sig.get("ema9") and close < float(sig["ema9"]):
                    self._b_exit(p, "second", mark, "close_below_ema9", hhmm)
                elif close and sig.get("vwap") and close < float(sig["vwap"]):
                    self._b_exit(p, "second", mark, "close_below_vwap", hhmm)
                elif force_flat:
                    self._b_exit(p, "second", mark, "time", hhmm)
            elif last and last <= p["stop"]:
                self._b_exit(p, "second", mark, "stop", hhmm)
            elif force_flat:
                self._b_exit(p, "second", mark, "time", hhmm)

    def _b_exit(self, p, half, mark, rule, hhmm):
        b = p["b"]
        qty = b["qty_first"] if half == "first" else b["qty_second"]
        # the target is a limit sell at its own price; every stop-type exit is a market sell that can
        # never fill above its level, so the fill is min(bid, level) - the same rule as A's stop
        if rule == "target":
            px = round(float(p["target"]), 2)
        elif rule in ("stop", "breakeven"):
            level = float(b["second_stop"] if half == "second" else p["stop"])
            if rule == "breakeven":
                level = float(p["entry"])
            px = round(min(float(mark), level), 2)
        else:
            px = round(mark, 2)
        b["exits"].append({"t": hhmm, "px": px, "qty": qty, "rule": rule, "half": half})
        if half == "first":
            b["first_open"] = False
        else:
            b["second_open"] = False

    # ---------------------------------------------------------------- results
    def _finish(self, p, hhmm):
        entry = p["entry"]
        qty = p["qty"]
        a_pnl = sum((x["px"] - entry) * x["qty"] for x in p["a"]["exits"])
        b_pnl = sum((x["px"] - entry) * x["qty"] for x in p["b"]["exits"])
        a_net = net_of_costs(a_pnl, entry, p["a"]["exits"], qty, self.cfg)
        b_net = net_of_costs(b_pnl, entry, p["b"]["exits"], sum(x["qty"] for x in p["b"]["exits"]), self.cfg)
        out = dict(p, t_out=hhmm, asks=p["asks"], group=p.get("group"))
        out.update({"a": {"exits": p["a"]["exits"], "pnl": round(a_pnl, 2), "net": round(a_net, 2),
                          "pct": round(a_net / p["notional"] * 100, 4) if p["notional"] else None},
                    "b": {"exits": p["b"]["exits"], "pnl": round(b_pnl, 2), "net": round(b_net, 2),
                          "pct": round(b_net / p["notional"] * 100, 4) if p["notional"] else None},
                    "ask_path": self.ask_path.get(p["symbol"], [])})
        out.pop("asks", None)
        self.closed.append(out)
        self.positions.pop(p["symbol"], None)
        self.log("books.jsonl", {"kind": "book_exit", "book": self.BOOK, "symbol": p["symbol"],
                                 "order_id": p.get("order_id"),
                                 "qty": qty, "entry": entry, "exit": out["a"]["exits"][-1]["px"] if out["a"]["exits"] else None,
                                 "rule": out["a"]["exits"][-1]["rule"] if out["a"]["exits"] else None,
                                 "pnl": out["a"]["pnl"], "pct": out["a"]["pct"],
                                 "b_pct": out["b"]["pct"], "candidates": out["candidates"],
                                 "group": p.get("group"), "entry_rule": p.get("entry_rule"),
                                 "ask_path": out["ask_path"], "displaced": p.get("displaced"),
                                 "t": hhmm})

    def summary(self, filled_pcts=None, displaced_pcts=None):
        filled_pcts = filled_pcts or []
        displaced_pcts = displaced_pcts or {}
        missed = [c for c in self.closed]
        mp = [c["a"]["pct"] for c in missed if c["a"]["pct"] is not None]
        displaced = [displaced_pcts[c["displaced"]] for c in missed
                     if c.get("displaced") and c["displaced"] in displaced_pcts]
        net_pcts = list(mp)
        # portfolio against portfolio: a wider limit that took the slot displaces the trade that took it
        for c in missed:
            d = c.get("displaced")
            if d and d in displaced_pcts:
                net_pcts.append(-float(displaced_pcts[d]))
        def stats(v):
            n = len(v)
            if not n:
                return {"n": 0, "mean": None, "stderr": None}
            m = sum(v) / n
            if n < 2:
                return {"n": n, "mean": round(m, 4), "stderr": None}
            var = sum((x - m) ** 2 for x in v) / (n - 1)
            return {"n": n, "mean": round(m, 4), "stderr": round((var / n) ** 0.5, 4)}
        m_stats = stats(mp)
        f_stats = stats([float(x) for x in filled_pcts])
        net_stats = stats(net_pcts)
        evaluable = m_stats["n"] >= 20 and f_stats["n"] > 0 and m_stats["stderr"] is not None
        by_group = [{"group": c.get("group"), "pct": c["a"]["pct"]} for c in missed]
        cancelled_unfilled = [oid for oid, w in self.windows_seen.items()
                              if isinstance(w, dict) and w.get("cancel_time") is not None
                              and not (w.get("mechanism") or {}).get("filled")]
        reconcile = reconcile_missed(len(missed), self.dropped, cancelled_unfilled)
        return {"book": self.BOOK, "label": "missed entries, priced at the first ask after the cancellation",
                "count": len(missed), "open": len(self.positions), "pending": len(self.pending),
                # what the count is a count OF: rows priced, plus the trades that never became rows
                "dropped": len(self.dropped), "dropped_detail": self.dropped,
                "population": len(missed) + len(self.dropped),
                "reconcile": reconcile,
                "missed": m_stats, "filled": f_stats, "missed_net_of_displacement": net_stats,
                "displaced_trades": len(displaced),
                "evaluable": evaluable,
                "groups": summarise_missed_groups(by_group, filled_pcts, self.cfg),
                "decision_rule": MISSED_DECISION_RULE,
                "candidates": {str(b): {"would_have_filled": len([c for c in missed if c["candidates"][str(b)]["filled"]]),
                                        "of": len(missed)} for b in self.CANDIDATE_BPS},
                "trades": [{"symbol": c["symbol"], "entry": c["entry"], "decision_ask": c["decision_ask"],
                            "a_pct": c["a"]["pct"], "b_pct": c["b"]["pct"],
                            "displaced": c.get("displaced"),
                            "candidates": c["candidates"]} for c in missed]}


def reconcile_missed(priced, dropped, cancelled_unfilled):
    """Missed rows plus dropped must account for every cancelled-unfilled entry window.

    The engine already writes an `entry_window` record for every entry it cancels unfilled, and the
    missed book is supposed to price each one. Nothing compared the two, so a trade that fell out of
    the book without a record was invisible, and the report's percentages were computed over the
    survivors. `unaccounted` positive means trades disappeared; negative means more than one account
    recorded the same window (A and B can both miss the same name), which is a duplicate, not a loss.
    """
    n = int(priced) + len(dropped)
    total = len(cancelled_unfilled)
    unaccounted = total - n
    by_reason = {}
    for d in dropped:
        by_reason[d.get("reason")] = by_reason.get(d.get("reason"), 0) + 1
    return {"ok": unaccounted == 0, "missed": int(priced), "dropped": len(dropped),
            "dropped_by_reason": by_reason, "cancelled_unfilled": total,
            "unaccounted": unaccounted,
            "detail": ("%d priced + %d dropped = %d, against %d cancelled-unfilled entry windows%s"
                       % (int(priced), len(dropped), n, total,
                          "" if unaccounted == 0 else
                          ("; %d MISSING" % unaccounted if unaccounted > 0 else
                           "; %d duplicated across accounts" % -unaccounted)))}


def entry_levels_for(decision_ask, cfg):
    return (round_half_up(float(decision_ask) * (1 - float(cfg["stop_loss_pct"]) / 100.0)),
            round_half_up(float(decision_ask) * (1 + float(cfg["take_profit_pct"]) / 100.0)))


def quote_valid(snap, cfg, now=None):
    from .signals import quote_check
    return quote_check(snap, cfg, now)


def net_of_costs(pnl, entry, exits, qty, cfg):
    """Commission on both sides plus the modelled slippage, as the real books count them."""
    commission = 2.0 * float(qty) * float(cfg.get("commission_per_share", 0.005))
    avg_exit = (sum(x["px"] * x["qty"] for x in exits) / qty) if exits and qty else entry
    slip = float(cfg.get("slippage_pct", 0.02)) / 100.0 * (entry + avg_exit) * float(qty)
    return pnl - commission - slip


def mean_stats(values):
    vals = [float(v) for v in values if v is not None]
    n = len(vals)
    if not n:
        return {"n": 0, "mean": None, "stderr": None}
    m = sum(vals) / n
    if n < 2:
        return {"n": n, "mean": round(m, 4), "stderr": None}
    var = sum((x - m) ** 2 for x in vals) / (n - 1)
    return {"n": n, "mean": round(m, 4), "stderr": round((var / n) ** 0.5, 4)}


def summarise_missed(rows, filled_pcts=None, displaced_pcts=None, cfg=None):
    """The report's view of the missed book, from its own log records."""
    filled_pcts = [float(x) for x in (filled_pcts or []) if x is not None]
    displaced_pcts = displaced_pcts or {}
    pcts = [float(r["pct"]) for r in rows if r.get("pct") is not None]
    net = list(pcts) + [-float(displaced_pcts[r["displaced"]]) for r in rows
                        if r.get("displaced") and r["displaced"] in displaced_pcts]
    m, f = mean_stats(pcts), mean_stats(filled_pcts)
    evaluable = m["n"] >= 20 and f["n"] > 0 and m["stderr"] is not None
    return {"book": "M", "count": len(rows), "missed": m, "filled": f,
            "missed_net_of_displacement": mean_stats(net),
            "displaced_trades": len([r for r in rows if r.get("displaced")]),
            "evaluable": evaluable,
            "groups": summarise_missed_groups(rows, filled_pcts, cfg),
            "decision_rule": MISSED_DECISION_RULE,
            "candidates": {str(b): {"would_have_filled": len([r for r in rows
                                                              if (r.get("candidates") or {}).get(str(b), {}).get("filled")]),
                                    "of": len(rows)} for b in MissedBook.CANDIDATE_BPS},
            "trades": [{"symbol": r.get("symbol"), "entry": r.get("entry"), "pct": r.get("pct"),
                        "b_pct": r.get("b_pct"), "displaced": r.get("displaced"),
                        "candidates": r.get("candidates")} for r in rows]}


def summarise_missed_groups(rows, filled_pcts=None, cfg=None):
    """Two groups, two levers, each judged on its own and never combined.

    returned: the ask came back to the limit after the cancellation. Those are the orders a longer
    window would have filled, and the fills are adverse-selection fills: they happen because the
    price came back to us. If this group beats the filled set, the window is too short, so its lever
    is the window, one step from 10 s to 20 s, and 20 s is the last step.
    ran: the ask never approached the limit. If this group beats the filled set, the offset is too
    tight, so its lever is the entry offset, one step to 5 bps with a 6 bps cap.
    Each group moves only its own lever. The groups diagnose; V5 (the wider offset run as a whole
    account) confirms an offset change before it goes live.
    """
    filled = mean_stats(filled_pcts or [])
    steps = lever_steps(cfg)
    out = {}
    for g in ("returned", "ran", "unclear"):
        gr = [r for r in rows if (r.get("group") or "unclear") == g]
        pcts = [float(r["pct"]) for r in gr if r.get("pct") is not None]
        st = mean_stats(pcts)
        evaluable = st["n"] >= 20 and filled["n"] > 0 and st["stderr"] is not None
        beats = bool(evaluable and filled["mean"] is not None and (st["mean"] - filled["mean"]) > (st["stderr"] or 0))
        step = steps.get(g)
        out[g] = {"n": st["n"], "mean": st["mean"], "stderr": st["stderr"], "evaluable": evaluable,
                  "beats_filled": beats,
                  "lever": (step["lever"] if (beats and step) else None),
                  "step": ({"from": step["from"], "to": step["to"], "note": step["note"]}
                           if (beats and step) else None),
                  "at_final_step": bool(step and step.get("at_final_step")),
                  "moves": (step["lever"] if (beats and step and not step.get("at_final_step")) else None)}
    out["filled"] = filled
    out["levers"] = {g: steps[g] for g in ("ran", "returned") if steps.get(g)}
    out["reading"] = ("each group moves only its own lever: returned extends the window (10 s -> 20 s, "
                      "20 s final), ran widens the offset (to 5 bps, cap 6 bps). V5, the wider offset "
                      "run as a whole account, confirms an offset change. Group results are never "
                      "combined into one number.")
    return out
