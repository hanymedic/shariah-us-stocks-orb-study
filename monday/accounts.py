"""The two paper accounts, A and B: same signal, same minute, different exit.

A holds the whole position in one bracket. B splits it: the first half in a bracket, the second
half in a stop-only order whose stop moves to the entry once the target is touched. Each account is
a whole account: its own keys, equity, cash, slots, daily stop and cooldown. One engine drives both
over one data connection.

Orders (his decision, recorded in the task that commissioned this build):
  entry      a day-only LIMIT order at the decision ask plus `entry_limit_offset_cents` (1 cent by
             default, 2 the outer bound), no extended hours, carrying the bracket legs
  levels     stop -0.65% and target +1.30% of the decision ask, computed and logged before sending
  B split    first half a bracket; second half a stop-only order; an odd share goes to the second half
  target     when B's first half fills at the target, the second half's stop is moved to the entry

The engine never assumes an order filled. Every order is read back, and a cancel that comes back
`filled` is recorded as an execution, not as a cancellation.
"""
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))

from . import marketdata as _md_mod
from . import sizing
from .signals import round_half_up                                     # noqa: E402

TRADE_API = "https://paper-api.alpaca.markets"
# `replaced` is terminal for the order it describes: the broker retired it and a NEW order id holds
# the shares. Leaving it out made a replaced leg look live to the 15:52 check and unconfirmed to
# `cancel_exit_legs`, which is the pair of answers that stops a flatten.
TERMINAL = ("filled", "canceled", "rejected", "expired", "done_for_day", "replaced")
# FL-1: how many times a leg's status is read after a DELETE the broker accepted, and how long
# between the reads. The cancel is asynchronous at Alpaca - the order passes through
# `pending_cancel` and a read can still show it live while it holds the shares - so one read is not
# an answer. Five reads at 0.2 s is at most a second per leg, which the flatten can afford; the cap
# is what keeps this a poll and not a wait.
LEG_CANCEL_READS = 5
LEG_CANCEL_READ_DELAY = 0.2
# FC-1 (SPEC v17 §7.16): how long the flatten keeps cancelling and re-reading a symbol's sell orders
# before it sells what the broker has freed. Long enough for an OCO's group cancel to land, short
# enough that the flatten still ends well before the close.
FLATTEN_SETTLE_SECONDS = 15.0
FLATTEN_SETTLE_DELAY = 0.5
# F7: after a POST that timed out, how many times the order is asked for by its client_order_id, and
# how long between the asks. A 404 ends it at once: the broker does not have the order.
ORDER_LOOKUP_TRIES = 3
ORDER_LOOKUP_DELAY = 0.5


def client_order_id(tag, sym):
    """The id an order is known by before the broker answers, and the one it is found by after a timeout."""
    return "%s-%s-%d" % (tag, sym, int(time.time() * 1000))


def now_et():
    return datetime.now(timezone.utc).astimezone(ET)


def _close_iso(bar_ts):
    """The candle's close as an ISO time: its open plus the minute it covers."""
    if not bar_ts:
        return None
    try:
        t = _md_mod.parse_iso(bar_ts)
    except Exception:
        return bar_ts
    return (t + timedelta(seconds=60)).isoformat()


def stamp(dt=None):
    return (dt or now_et()).strftime("%Y-%m-%d %H:%M:%S ET")


def refuse_network_under_test(what):
    """NET: under the test suite's guard (PT_TEST_NO_NETWORK=1) no real broker client is built.

    The suite runs beside the real paper keys; a test that forgot its fake client would otherwise
    reach the real paper accounts. The refusal is recorded in PT_TEST_NET_LOG so that a caller who
    swallows the exception (a calendar read with a fallback) still fails the test that made it.
    """
    if os.environ.get("PT_TEST_NO_NETWORK") != "1":
        return
    path = os.environ.get("PT_TEST_NET_LOG")
    if path:
        try:
            with open(path, "a") as f:
                f.write("client pid=%d blocked %r\n" % (os.getpid(), what))
        except OSError:
            pass
    raise RuntimeError("test network guard: %s refused under PT_TEST_NO_NETWORK=1" % what)


class AlpacaClient:
    """One paper account's REST client. Keys come from that account's own creds file."""

    def __init__(self, key_id, secret, base=TRADE_API, timeout=20):
        refuse_network_under_test("AlpacaClient(%s)" % base)
        self.key_id = key_id
        self.secret = secret
        self.base = base
        self.timeout = timeout

    def _call(self, method, path, params=None, body=None, data=False):
        url = ("https://data.alpaca.markets" if data else self.base) + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"APCA-API-KEY-ID": self.key_id, "APCA-API-SECRET-KEY": self.secret,
                   "accept": "application/json"}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=payload, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read().decode()
                return r.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"raw": raw}
        except Exception as e:
            return 0, {"error": str(e)}

    def get(self, path, params=None, data=False):
        return self._call("GET", path, params=params, data=data)

    def post(self, path, body):
        return self._call("POST", path, body=body)

    def delete(self, path):
        return self._call("DELETE", path)

    def patch(self, path, body):
        return self._call("PATCH", path, body=body)


# and it is NOT live: a replaced order has been superseded, so counting it here made the 15:52
# confirmation alarm about an order that no longer exists
def _age_limit(value, fallback):
    """A configured quote-age limit, or `fallback` when the value is not a usable number.

    The second half's limit is read between the two submissions, where a raise leaves half a position
    on with no second leg. So this never raises: null, a non-number, NaN, infinity, zero and negative
    values are not limits, and the session's own value is used instead - exactly the behaviour of a
    tree that does not set the key at all. (Rejecting the config at startup is the other safe shape;
    it is not this one, and this one cannot fail late.)
    """
    if isinstance(value, bool):
        # `float(True)` is 1.0: a boolean in a numeric field would silently become a one-second limit
        return fallback, False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return fallback, False
    if not math.isfinite(v) or v <= 0:
        return fallback, False
    return v, True


NON_TERMINAL = ("new", "accepted", "pending_new", "held", "partially_filled", "done_for_day",
                "accepted_for_bidding", "calculated")


def broker_open_orders(client, limit=500):
    """Every order the broker still considers live, asked of the broker. Returns (ok, rows, error).

    `status=open` does NOT return held legs - proved on the paper account: a bracket with two held
    legs came back as the parent alone, while `status=all` returned all three. So the confirmation asks
    for `all` and filters by status itself. A failed read is (False, [], error): a confirmation that
    cannot read the broker must fail, never pass on the engine's own memory.
    """
    code, rows = client.get("/v2/orders", {"status": "all", "limit": limit, "direction": "desc"})
    if code != 200 or not isinstance(rows, list):
        return False, [], {"code": code, "body": str(rows)[:300]}
    return True, [o for o in rows if str(o.get("status") or "").lower() in NON_TERMINAL], None


def flatten_orders(rows):
    """Every order in a broker list, with each order's nested `legs` as rows of their own.

    F4 (SPEC v10 §7.14): `nested=true` rolls a bracket's or an OCO's legs up under the parent and does
    not list them again, so a reader of the top level alone never sees the stop and target of a filled
    buy. A leg keeps its parent's id in `parent_id` (filled in when the broker leaves it out), which is
    how an exit is tied to the entry it belongs to. An id that appears twice - a flat list that also
    carries `legs` - is read once.
    """
    out, seen = [], set()

    def _add(o, parent=None):
        if not isinstance(o, dict):
            return
        oid = o.get("id")
        if oid and oid in seen:
            return
        if oid:
            seen.add(oid)
        row = {k: v for k, v in o.items() if k != "legs"}
        if parent and not row.get("parent_id"):
            row["parent_id"] = parent
        out.append(row)
        for leg in (o.get("legs") or []):
            _add(leg, parent=oid)

    for o in (rows or []):
        _add(o)
    return out


def entry_levels(decision_ask, cfg):
    stop = round_half_up(float(decision_ask) * (1 - float(cfg["stop_loss_pct"]) / 100.0))
    target = round_half_up(float(decision_ask) * (1 + float(cfg["take_profit_pct"]) / 100.0))
    return stop, target


def ceil_to_cent(price):
    """Round up to the whole cent, which is the tick prices above $1 trade in."""
    return math.ceil(round(float(price) * 100.0, 6)) / 100.0


def limit_quote(decision_ask, cfg, stop=None):
    """The limit price (SPEC v06 §6): ask plus min(max(one cent, 2 bps), 3 bps), then rounded up to the cent.

    The rounding up is not cosmetic. Below $33.33 the 3 bps cap is under a cent, so rounding to the
    nearest cent would leave the order at the ask itself: last in the queue, no entry advantage. The
    one-cent tick wins there, and the price of it is recorded: the effective offset in cents, in bps
    of the ask, and as a fraction of R (the entry-to-stop risk), because on a $10 name one cent is
    10 bps and about 15% of the trade's risk.
    """
    ask = float(decision_ask)
    floor = float(cfg.get("entry_limit_floor_cents", 1)) / 100.0
    pct = ask * float(cfg.get("entry_limit_offset_bps", 2)) / 10000.0
    cap = ask * float(cfg.get("entry_limit_cap_bps", 3)) / 10000.0
    raw = max(floor, pct)
    offset = min(cap, raw)
    term = "cap" if raw > cap else ("cent_floor" if floor >= pct else "percent")
    # SPEC v06 §6: below $33.33 a widened offset (§9) steps in whole cents, 1c -> 2c. The offset is
    # quantised up to the cent there, so the ladder can only be one cent or two, never 1.5c.
    raw_offset = offset
    quantised = False
    if ask < 33.33:
        whole = ceil_to_cent(offset)
        quantised = round(whole, 4) != round(offset, 4)
        offset = whole
    limit = ceil_to_cent(ask + offset)
    effective = round(limit - ask, 4)               # what the tick rounding actually bought
    r = None
    if stop is not None:
        risk = ask - float(stop)
        r = round(effective / risk, 4) if risk > 0 else None
    return {"price": round(limit, 2), "offset_cents": round(offset * 100, 4),
            "offset_bps": round(offset / ask * 10000, 3) if ask else None, "term": term,
            "effective_offset_cents": round(effective * 100, 3),
            "effective_offset_bps": round(effective / ask * 10000, 3) if ask else None,
            "offset_fraction_of_R": r,
            "below_33_33": ask < 33.33,
            "offset_whole_cents": quantised,
            "tick_rounded": round(limit, 2) != round(ask + raw_offset, 2)}


def limit_price(decision_ask, cfg):
    return limit_quote(decision_ask, cfg)["price"]


def split_qty(qty):
    """B's halves. An odd share goes to the second half, as his rule states."""
    first = int(qty) // 2
    return first, int(qty) - first


READINESS_TAG = "readiness_check"     # EA-16: the 09:30:30 check's own orders, named at the source


def bracket_body(sym, qty, ask, stop, target, cfg, tag):
    return {"symbol": sym, "qty": str(int(qty)), "side": "buy", "type": "limit",
            "limit_price": str(limit_quote(ask, cfg)["price"]), "time_in_force": cfg.get("time_in_force", "day"),
            "extended_hours": bool(cfg.get("extended_hours", False)), "order_class": "bracket",
            "take_profit": {"limit_price": str(target)}, "stop_loss": {"stop_price": str(stop)},
            "client_order_id": client_order_id(tag, sym)}


def stop_only_body(sym, qty, ask, stop, cfg, tag):
    """The second half: entry plus one stop leg (OTO), no target."""
    return {"symbol": sym, "qty": str(int(qty)), "side": "buy", "type": "limit",
            "limit_price": str(limit_quote(ask, cfg)["price"]), "time_in_force": cfg.get("time_in_force", "day"),
            "extended_hours": bool(cfg.get("extended_hours", False)), "order_class": "oto",
            "stop_loss": {"stop_price": str(stop)},
            "client_order_id": client_order_id(tag, sym)}


def oco_body(sym, qty, stop, target, cfg, tag):
    """What replaces a bracket whose legs never activated because the entry did not fill at once."""
    return {"symbol": sym, "qty": str(int(qty)), "side": "sell", "type": "limit",
            "limit_price": str(target), "time_in_force": cfg.get("time_in_force", "day"),
            "order_class": "oco", "stop_loss": {"stop_price": str(stop)},
            "take_profit": {"limit_price": str(target)},
            "client_order_id": client_order_id(tag, sym)}


class Account:
    """One paper account: broker state, the orders it owns, and the exits the engine decides."""

    def __init__(self, name, client, cfg, chain, log, clock=None, sleep=time.sleep):
        self.name = name
        self.client = client
        self.cfg = cfg
        self.chain = chain
        self.log = log
        self.clock = clock or now_et
        self.sleep = sleep
        # CL-9: trades whose bracket legs could not be moved to the fill price, for the report
        self.levels_unadjusted = []
        self.equity = float(cfg.get("start_capital", 100000.0))
        self.cash = self.equity
        self.positions = []
        self.entries = {}
        self.pending = []
        self.halted = False
        self.realized = 0.0
        self.closed = []
        self.blocked = {}
        self.stopped = []
        self.divergences = []
        # every broker leg that can close a position, so a stop or target that fills there is seen
        self.exit_legs = []
        self.confirming = False             # true while a confirmation is booking, never posting
        self.suppressed_protection = []     # positions a confirmation found uncovered and did not cover
        self._leg_recorded = set()
        self.equity_ok = False              # set by refresh(); the pre-open will not guess an equity
        self.positions_ok = False           # set by refresh(); a failed read is not an empty account

    # ---------------------------------------------------------------- broker state
    def refresh(self):
        code, acct = self.client.get("/v2/account")
        # a failed read keeps the last equity, which on a fresh process is `start_capital` - so an
        # unreadable account would fix the day's stop at 2% below a number nobody measured. The flag
        # is what the pre-open checks before it records an opening equity.
        # A2B-20: the flag is "an equity was MEASURED", not "the answer was a dict". An empty 200 body
        # is a dict, so it used to set equity_ok while `acct.get("equity")` was None and the old value
        # was kept - the guard satisfied by a read that measured nothing. A real 0.00 had the mirror
        # problem: `acct.get("equity") or self.equity` reads a zero as missing.
        equity = None
        if code == 200 and isinstance(acct, dict) and acct.get("equity") is not None:
            try:
                equity = float(acct["equity"])
            except (TypeError, ValueError):
                equity = None
        self.equity_ok = equity is not None
        if self.equity_ok:
            self.equity = equity
            if acct.get("cash") is not None:
                try:
                    self.cash = float(acct["cash"])
                except (TypeError, ValueError):
                    pass
        code, pos = self.client.get("/v2/positions")
        # a failed read keeps the last positions, which is right for a mark and wrong for a check that
        # asks "is the account empty". The confirmation reads this flag.
        self.positions_ok = bool(code == 200 and isinstance(pos, list))
        if self.positions_ok:
            self.positions = pos
        return self.equity, self.cash

    def _is_readiness(self, sym):
        """EA-16: was this symbol entered by the 09:30:30 readiness check rather than by the strategy?"""
        return sym in (self.__dict__.get("_readiness_symbols") or set())

    def _block_exit(self, sym, order=None):
        """Stamp the cooldown for `sym` with seconds, from the broker's fill time when it says one.

        EA-50: it was `clock().strftime("%H:%M")` and the engine subtracted whole minutes, so an exit
        at 10:00:59 blocked until 10:30:00 - 29m01s - and the clock was the engine's notice time, not
        the fill's.
        """
        ts = None
        if isinstance(order, dict):
            ts = order.get("filled_at") or order.get("updated_at")
        when = None
        if ts:
            try:
                when = _md_mod.parse_iso(ts)
            except Exception:
                when = None
        self.blocked[sym] = (when or self.clock()).isoformat()

    def held(self):
        return {p["symbol"]: p for p in self.positions}

    def open_symbols(self):
        """Held plus working buys: a working buy can fill at any moment and holds its slot."""
        s = set(self.held())
        for p in self.pending:
            if (p.get("side") or "").lower() == "buy":
                s.add(p["symbol"])
        return s

    def deployed(self):
        total = sum(abs(float(p.get("market_value") or 0)) for p in self.positions)
        for p in self.pending:
            if (p.get("side") or "").lower() == "buy":
                total += float(p.get("qty") or 0) * float(p.get("limit_price") or p.get("ask") or 0)
        return total

    # ---------------------------------------------------------------- entries
    def size_for(self, decision_ask):
        # EA-12: the rule is `sizing.size`, which the replay book calls too. It used to be written out
        # here and, differently, there: the live engine shrank to fit the 40% cap and the replay refused
        # at it, so the two trees lost different trades and every comparison carried the difference.
        # A2B-21: the cap is checked against `deployed()`, which values a working buy at its LIMIT, so
        # the new order has to be sized at that same limit. Sized at the ask, an accepted order could
        # push deployment past the cap the moment it was recorded (20,000 + 200 x 100.02 = 40,004 on a
        # 40,000 cap). The replay has always sized at the price it pays (replay/engine.py:352).
        try:
            valuation_price = float(limit_quote(decision_ask, self.cfg)["price"])
        except Exception:                          # noqa: BLE001 - the ask is the only fallback
            valuation_price = decision_ask
        qty, notional, _reason = sizing.size(
            self.equity, self.deployed(), self.cash, valuation_price,
            position_pct=float(self.cfg["position_pct"]),
            deployment_pct=float(self.cfg["max_invested_pct"]),
            cash_guard_pct=float(self.cfg.get("cash_guard_pct", 98.0)),
            # B8: the guard's reserve is a share of the account's start capital, not of its cash
            start_capital=float(self.cfg.get("start_capital", 100000.0)))
        return qty, notional

    def _quote_age_at_send(self, sig):
        """The decision quote's age, measured NOW, at the moment an order is sent.

        EA-19 put this measurement at the send rather than at the cycle; A2B-18 needs it at EVERY send,
        because B's second half is a second submission and the limit is on each one.
        """
        from . import marketdata as _md
        dq = (sig or {}).get("decision_quote") or {}
        if not dq.get("quote_ts"):
            return None
        try:
            return round((self.clock() - _md.parse_iso(dq["quote_ts"])).total_seconds(), 3)
        except Exception:                          # noqa: BLE001 - an unreadable stamp is no age
            return None

    def enter(self, sym, decision_ask, sig, qty=None, tag=None):
        """Send this account's entry. A: one bracket. B: bracket + stop-only.

        `tag` names the order's owner in its `client_order_id`. The 09:30:30 readiness check passes
        `readiness_check`, which is how its trade is kept out of A's numbers: the check proves the write
        path before the open, and A's P&L, costs and trade count must not carry a trade the strategy did
        not make.
        """
        # EA-19: the quote's age is measured when the ORDER IS SENT, not when the cycle started. Two
        # reconciles, 190 signals, REST snapshots, A's orders and B's runner exits each waiting up to
        # 3 s all happen between the decision and this line, and the age at the decision is not the age
        # at the send. The old record wrote the cycle's age as if it were this one.
        dq = (sig or {}).get("decision_quote") or {}
        send_age = self._quote_age_at_send(sig)
        limit = float(self.cfg.get("max_quote_age_sec", 5))
        if send_age is not None and send_age > limit:
            self.log("decisions.jsonl", {"kind": "entry_refused_stale_at_send", "account": self.name,
                                         "symbol": sym, "quote_ts": dq.get("quote_ts"),
                                         "age_at_send_sec": send_age, "age_at_decision_sec": dq.get("age_sec"),
                                         "limit_sec": limit,
                                         "rule": "a quote that aged past the limit between the decision and "
                                                 "the send is not sent: the price is no longer the price",
                                         "at": stamp(self.clock())})
            return {"ok": False, "reason": "quote_stale_at_send", "age_at_send_sec": send_age}
        qty = int(qty if qty is not None else self.size_for(decision_ask)[0])
        if qty < 1:
            return {"ok": False, "reason": "size_zero"}
        if tag == READINESS_TAG:
            self.__dict__.setdefault("_readiness_symbols", set()).add(sym)
        stop, target = entry_levels(decision_ask, self.cfg)
        lq = limit_quote(decision_ask, self.cfg, stop=stop)
        rec = {"kind": "entry_sent", "account": self.name, "symbol": sym, "decision_ask": decision_ask,
               "decision_ts": stamp(self.clock()),
               # the stage times of SPEC v06 §6. The 10 s lifetime is counted from accepted_ts.
               # EA-44: the candle's CLOSE, not its open. `bar_ts` is the open, so a latency measured
               # from it was 60 s too long. The open is kept beside it so nothing is lost.
               "bar_open_ts": (sig or {}).get("bar_ts"),
               "signal_close_ts": _close_iso((sig or {}).get("bar_ts")),
               "snapshot_ts": (sig or {}).get("snapshot_ts"),
               "snapshot_ms": (sig or {}).get("snapshot_ms"),
               "sent_ts": stamp(self.clock()),
               "offset_term": lq["term"],
               "offset_cents": lq["offset_cents"], "offset_bps": lq["offset_bps"],
               "effective_offset_cents": lq["effective_offset_cents"],
               "effective_offset_bps": lq["effective_offset_bps"],
               "offset_fraction_of_R": lq["offset_fraction_of_R"],
               "below_33_33": lq["below_33_33"], "tick_rounded": lq["tick_rounded"],
               "cycle": getattr(self, "cycle", None),
               "limit_price": limit_price(decision_ask, self.cfg), "stop": stop, "target": target,
               "qty": qty, "rank": (sig or {}).get("rank"), "rel_strength": (sig or {}).get("rel_strength"),
               "conditions": (sig or {}).get("cond"), "ts_et": stamp(self.clock()),
               # EA-19: the age at the SEND. The decision's own age is in the entry_decision record.
               "quote_age_at_send_sec": send_age,
               "quote_age_at_decision_sec": dq.get("age_sec")}
        second_order = None
        if self.name == "A":
            body = bracket_body(sym, qty, decision_ask, stop, target, self.cfg, tag or "ma")
            code, resp = self._post_order(body)
            rec.update({"order_body": body, "http": code, "order_id": (resp or {}).get("id"),
                        "status": (resp or {}).get("status"), "split": "whole",
                        "accepted_ts": stamp(self.clock()) if code in (200, 201) else None,
                        "broker_created_at": (resp or {}).get("created_at")})
            self._after_post(rec, code, resp, sym, qty, stop, target, decision_ask, first=False)
        elif qty < 2:
            # a single share cannot be split into halves: it is held whole and exits under A's rule
            body = bracket_body(sym, qty, decision_ask, stop, target, self.cfg, tag or "mbw")
            code, resp = self._post_order(body)
            rec.update({"order_body": body, "http": code, "order_id": (resp or {}).get("id"),
                        "status": (resp or {}).get("status"), "split": "whole_single_share",
                        "accepted_ts": stamp(self.clock()) if code in (200, 201) else None,
                        "broker_created_at": (resp or {}).get("created_at"),
                        "note": "one share cannot be halved: held whole under A's rule, and logged"})
            self.log("decisions.jsonl", {"kind": "b_single_share_held_whole", "symbol": sym, "qty": qty,
                                         "rule": "a 1-share position exits under A's rule: full exit at the "
                                                 "target, stop at -0.65%",
                                         "at": stamp(self.clock())})
            self._after_post(rec, code, resp, sym, qty, stop, target, decision_ask, first=False)
        else:
            first, second = split_qty(qty)
            body1 = bracket_body(sym, first, decision_ask, stop, target, self.cfg, tag or "mb1")
            code1, resp1 = self._post_order(body1)
            rec.update({"order_body": body1, "http": code1, "order_id": (resp1 or {}).get("id"),
                        "status": (resp1 or {}).get("status"), "split": "first_half",
                        "first_qty": first, "second_qty": second,
                        "accepted_ts": stamp(self.clock()) if code1 in (200, 201) else None,
                        "broker_created_at": (resp1 or {}).get("created_at")})
            self._after_post(rec, code1, resp1, sym, first, stop, target, decision_ask, first=True)
            if code1 in (200, 201) and second > 0:
                # A2B-18: the age was tested once, before the FIRST post. B's second half is a second
                # submission, and §5's five-second limit is on each submission: a slow first response
                # put the second one past the limit on a quote that was no longer the price, and both
                # halves became pending. The check is repeated here, at this send, on this clock.
                second_age = self._quote_age_at_send(sig)
                # The second half is the one submission with its own limit: the user asked for 6 s
                # there and 5 s everywhere else (2026-12-14). It comes from its own key, and when that
                # key is absent the limit is the session's, so an unconfigured tree behaves exactly as
                # it does today. Nothing else reads this value: the first submission, the signal
                # checks and the exits all keep `max_quote_age_sec`.
                second_limit, usable = _age_limit(self.cfg.get("second_half_max_quote_age_sec"), limit)
                if not usable and "second_half_max_quote_age_sec" in self.cfg:
                    self.log("system.jsonl", {"event": "second_half_limit_fallback", "account": self.name,
                                              "configured": repr(self.cfg.get("second_half_max_quote_age_sec")),
                                              "using": limit,
                                              "action": "an unusable second-half age limit is not a limit: "
                                                        "the session's value is used",
                                              "at": stamp(self.clock())})
                if second_age is not None and second_age > second_limit:
                    self.log("decisions.jsonl", {
                        "kind": "second_half_refused_stale_at_send", "account": "B", "symbol": sym,
                        "qty": second, "age_at_send_sec": second_age, "limit_sec": second_limit,
                        "first_limit_sec": limit,
                        "first_half_order": (resp1 or {}).get("id"),
                        "rule": "the quote's age is tested at each submission, not once per decision: a "
                                "second half whose quote aged past the limit during the first post is "
                                "not sent, and the first half keeps its own bracket",
                        "at": stamp(self.clock())})
                    second = 0
            if code1 in (200, 201) and second > 0:
                body2 = stop_only_body(sym, second, decision_ask, stop, self.cfg, tag or "mb2")
                code2, resp2 = self._post_order(body2)
                self.log("decisions.jsonl", {
                    "kind": "entry_sent_second_half", "account": "B", "symbol": sym, "qty": second,
                    "order_id": (resp2 or {}).get("id"), "http": code2,
                    "status": (resp2 or {}).get("status"), "stop": stop,
                    "order_body": body2, "parent": (resp1 or {}).get("id")})
                if code2 == 422:
                    # EA-9: this posted a MARKET SELL for the second half when the second half's BUY
                    # was refused. Those shares were never bought, so the "protection" was a naked
                    # short. A refused second half means the half does not exist: log it and leave the
                    # first half's bracket alone.
                    self.log("decisions.jsonl", {
                        "kind": "second_half_refused", "account": "B", "symbol": sym, "qty": second,
                        "http": code2, "resp": str(resp2)[:200], "stop": stop,
                        "rule": "a refused second-half BUY leaves nothing to protect: no protective sell "
                                "is posted for shares that were never bought",
                        "at": stamp(self.clock())})
                if code2 in (200, 201):
                    p2 = {"order_id": resp2.get("id"), "symbol": sym, "side": "buy",
                          "qty": second, "stop": stop, "target": None,
                          "decision_ask": decision_ask, "decision_ts": rec.get("decision_ts"),
                          "limit_price": limit_price(decision_ask, self.cfg),
                          "cycle": getattr(self, "cycle", None),
                          "half": 2, "parent": resp1.get("id"),
                          "legs": [l.get("id") for l in (resp2.get("legs") or [])],
                          "stop_leg": next((l.get("id") for l in (resp2.get("legs") or [])
                                            if l.get("type") in ("stop", "stop_limit")), None)}
                    if (resp2 or {}).get("status") == "filled":
                        self._record_fill(p2, resp2)
                    else:
                        self.pending.append(p2)
                        second_order = {"order_id": resp2.get("id"), "qty": second,
                                        "limit_price": p2.get("limit_price"),
                                        "accepted_ts": stamp(self.clock()),
                                        "status": (resp2 or {}).get("status")}
        self.log("decisions.jsonl", rec)
        return {"ok": rec.get("http") in (200, 201), "order_id": rec.get("order_id"), "qty": qty,
                "stop": stop, "target": target, "limit_price": rec["limit_price"], "record": rec,
                "accepted_ts": rec.get("accepted_ts"), "sent_ts": rec.get("sent_ts"),
                "signal_close_ts": rec.get("signal_close_ts"), "snapshot_ts": rec.get("snapshot_ts"),
                "snapshot_ms": rec.get("snapshot_ms"), "second": second_order}

    def _after_post(self, rec, code, resp, sym, qty, stop, target, ask, first):
        if code not in (200, 201):
            return
        legs = (resp or {}).get("legs") or []
        stop_leg = next((l.get("id") for l in legs if l.get("side") == "sell" and l.get("type") in ("stop", "stop_limit")), None)
        target_leg = next((l.get("id") for l in legs if l.get("side") == "sell" and l.get("type") == "limit"), None)
        p = {"order_id": resp.get("id"), "symbol": sym, "side": "buy", "qty": qty,
             "stop": stop, "target": target, "limit_price": rec["limit_price"],
             "decision_ask": ask, "decision_ts": rec.get("decision_ts"),
             # L5: the cycle the order was sent in. `reconcile` cancels a buy from an earlier cycle
             # and `end_of_cycle` reports the ones still working; both keyed on this field, and
             # nothing wrote it, so the second safety net was dead code.
             "cycle": getattr(self, "cycle", None),
             "half": 1 if self.name == "B" else None, "legs": [l.get("id") for l in legs],
             "stop_leg": stop_leg, "target_leg": target_leg}
        if (resp or {}).get("status") == "filled":
            self._record_fill(p, resp)          # filled at once: complete it here, not next cycle
        else:
            self.pending.append(p)

    # ---------------------------------------------------------------- the one way an order is sent
    def _post_order(self, body):
        """POST an order. A timeout is not an answer: the order is looked up before it is called lost.

        F7 (SPEC v10 §6.9): `AlpacaClient` answers a timeout or a dropped connection with status 0,
        and the broker may have accepted the order before the answer was lost. Read as "not placed",
        a bracket that filled was missing from the book and an exit that sold left no closed row. So
        on status 0 the order is asked for by its own `client_order_id`: found, the broker's order is
        returned as the answer, with 200, and is booked as any accepted order is; not found after the
        lookup, the original failure stands and the timeout is logged with an alert.
        """
        code, resp = self.client.post("/v2/orders", body)
        if code != 0:
            return code, resp
        coid = (body or {}).get("client_order_id")
        lookups = []
        if coid:
            for attempt in range(ORDER_LOOKUP_TRIES):
                if attempt:
                    self.sleep(ORDER_LOOKUP_DELAY)
                try:
                    lc, lo = self.client.get("/v2/orders:by_client_order_id", {"client_order_id": coid})
                except Exception as e:                 # noqa: BLE001 - a raised read is a failed read
                    lc, lo = 0, {"error": str(e)[:200]}
                lookups.append(lc)
                if lc == 200 and isinstance(lo, dict) and lo.get("id"):
                    self.log("system.jsonl", {"event": "order_post_timeout_found", "kind": "order_post_timeout_found",
                                              "account": self.name, "symbol": body.get("symbol"),
                                              "side": body.get("side"), "client_order_id": coid,
                                              "order_id": lo.get("id"), "status": lo.get("status"),
                                              "post_error": str(resp)[:200], "lookups": lookups,
                                              "at": stamp(self.clock()),
                                              "action": "the POST timed out but the broker holds the order: it "
                                                        "is booked as accepted"})
                    return 200, lo
                if lc == 404:
                    break
        self.log("system.jsonl", {"event": "order_post_timeout_not_placed", "kind": "order_post_timeout_not_placed",
                                  "account": self.name, "symbol": (body or {}).get("symbol"),
                                  "side": (body or {}).get("side"), "client_order_id": coid,
                                  "post_error": str(resp)[:200], "lookups": lookups, "alert": True,
                                  "at": stamp(self.clock()),
                                  "action": "the POST timed out and the broker did not return the order by "
                                            "its client_order_id: treated as not placed"})
        return code, resp

    # ---------------------------------------------------------------- reconciliation
    def read_order(self, order_id):
        code, o = self.client.get("/v2/orders/%s" % order_id)
        return (o if code == 200 and isinstance(o, dict) else None), code

    def adopt_open_orders(self):
        """Take the broker's own working orders into `pending`. Returns (adopted, error).

        A process that did not send the orders does not know them: `attach_accounts` starts every
        Account with an empty `pending`, so `cancel_all` cancels nothing and `exit_position` cannot
        see a buy that may still fill. That is the manual close: it force-sells around a live buy and
        records nothing, which looks like a clean record and is not one. The broker is the source for
        what is working, so it is asked here, before the cancel and before the flatten.
        """
        ok, rows, err = broker_open_orders(self.client)
        if not ok:
            self.log("system.jsonl", {"event": "open_orders_unavailable", "account": self.name,
                                      "error": err, "action": "no orders adopted; the flatten runs "
                                      "without knowing what is working at the broker"})
            return 0, err
        known = {p.get("order_id") for p in self.pending}
        adopted = 0
        for o in rows:
            oid = o.get("id")
            if not oid or oid in known:
                continue
            self.pending.append({"order_id": oid, "symbol": o.get("symbol"),
                                 "side": (o.get("side") or "").lower(), "qty": o.get("qty"),
                                 "type": o.get("type"), "limit_price": o.get("limit_price"),
                                 "cycle": None, "adopted": True,
                                 "status": o.get("status")})
            known.add(oid)
            adopted += 1
        if adopted:
            self.log("system.jsonl", {"event": "orders_adopted", "account": self.name,
                                      "count": adopted,
                                      "orders": [p["order_id"] for p in self.pending if p.get("adopted")],
                                      "action": "the broker's working orders are in pending, so the "
                                                "cancel and the exit can see them"})
        return adopted, None

    def reconcile(self, cancel=True):
        """Read every working order once and apply what the broker says. Never assumes a fill.

        EA-17: `cancel=False` is the confirmation's path. The confirmation has no business cancelling
        anything - it runs after the close - and an order it reads as still working must stay in the
        book as unresolved rather than be cancelled out from under the ledger.
        """
        still = []
        before = list(self.pending)
        for p in before:
            o, code = self.read_order(p["order_id"])
            if o is None:
                self.log("system.jsonl", {"event": "order_status_unavailable", "account": self.name,
                                          "order_id": p["order_id"], "symbol": p["symbol"], "http": code,
                                          "action": "kept pending; read again next cycle"})
                still.append(p)
                continue
            status = o.get("status")
            if cancel and status in ("accepted", "new", "pending_new") and (
                    p.get("cancel_requested") or (p.get("cycle") is not None and p.get("cycle") != getattr(self, "cycle", None))):
                self.client.delete("/v2/orders/%s" % p["order_id"])
                p["cancel_requested"] = True
                still.append(p)
                continue
            if status == "filled":
                self._record_fill(p, o)
            elif status in ("canceled", "rejected", "expired"):
                if (p.get("side") or "").lower() == "buy":
                    if float(o.get("filled_qty") or 0) > 0:
                        self._settle_partial(p, o)
                    else:
                        self._measure_fill(p, o, filled=False, reason="unfilled_" + status)
                self.log("fills.jsonl", {"account": self.name, "order_id": p["order_id"], "symbol": p["symbol"],
                                         "side": p["side"], "status": status, "reconciled": True})
            elif status == "partially_filled":
                settled = self._settle_partial(p, o)
                if settled is None:
                    still.append(p)
            else:
                still.append(p)
        # GR-8: `_settle_partial` adds the OCO that protects a partial fill to `pending` while this
        # loop runs, and rebuilding `pending` from `still` dropped it: the OCO was posted and then
        # never read again. Anything added during the loop is kept.
        added = [p for p in self.pending if p not in before]
        self.pending = still + added
        self._check_exit_legs()
        return self.pending

    def _measure_fill(self, p, o, filled=True, reason=None, qty=None):
        self.missed = getattr(self, "missed", [])
        """How the limit entry actually behaved: filled or not, how long, and at what price.

        The offset is one cent today. Whether that is right is a measurement, not an opinion: this
        record is what decides it after a few sessions.
        """
        ask = float(p.get("decision_ask") or p.get("limit_price") or 0)
        fill = float(o.get("filled_avg_price") or 0) if o else 0.0
        secs = None
        if o and o.get("filled_at") and p.get("decision_ts"):
            try:
                # the decision stamp is ET wall clock and the broker's filled_at is UTC: both are made
                # aware before subtracting, or the difference comes out about five hours long
                t0 = datetime.fromisoformat(p["decision_ts"].replace(" ET", "")).replace(tzinfo=ET)
                t1 = datetime.fromisoformat(str(o["filled_at"]).replace("Z", "+00:00"))
                if t1.tzinfo is None:
                    t1 = t1.replace(tzinfo=timezone.utc)
                secs = round((t1 - t0).total_seconds(), 1)
            except Exception:
                secs = None
        slip_bps = None
        if fill and ask:
            slip_bps = round((fill / ask - 1) * 10000, 3)
        modelled_bps = float(self.cfg.get("slippage_pct", 0.02)) * 100.0
        n = (qty if qty is not None else p.get("qty")) or 0
        self.log("decisions.jsonl", {"kind": "entry_fill_measure", "account": self.name,
                                     "symbol": p.get("symbol"), "order_id": p.get("order_id"),
                                     "decision_ask": ask, "limit_price": p.get("limit_price"),
                                     "fill": fill or None, "filled": bool(filled),
                                     "qty": qty if qty is not None else p.get("qty"),
                                     "seconds_to_fill": secs,
                                     "diff_cents": round((fill - ask) * 100, 2) if fill and ask else None,
                                     # SPEC v06 §6: the actual slippage against the NBBO is logged
                                     # beside the modelled figure. The NBBO for a buy at send is the
                                     # ask the limit was built from; the modelled line is a cost line
                                     # and never moves the price.
                                     "slippage_actual_cents": round((fill - ask) * 100, 3) if fill and ask else None,
                                     "slippage_actual_bps": slip_bps,
                                     "slippage_modelled_bps": modelled_bps,
                                     "slippage_modelled_dollars": round(float(fill or 0) * float(n) * modelled_bps / 10000.0, 4),
                                     "slippage_actual_dollars": round((fill - ask) * float(n), 4) if fill and ask else None,
                                     "slippage_nbbo": "the ask at send (decision_ask); actual is fill - NBBO, "
                                                      "modelled is 0.02% of notional as a cost line",
                                     "fill_ts": (str(o.get("filled_at")) if o and o.get("filled_at") else None),
                                     "reason": reason})
        if not filled and p.get("side", "buy") == "buy":
            # an unfilled entry is not neutral: the ones that miss are the ones where price ran.
            self.missed.append({"symbol": p.get("symbol"), "order_id": p.get("order_id"),
                                "limit_price": p.get("limit_price"),
                                "decision_ask": ask, "stop": p.get("stop"), "target": p.get("target"),
                                "qty": p.get("qty"), "t": stamp(self.clock()),
                                "cycle": p.get("cycle"), "reason": reason})

    def _record_fill(self, p, o):
        # one order is recorded once: a second reconcile of the same order must not double its fills,
        # which would corrupt the weighted entry price every level is derived from
        seen = self.__dict__.setdefault("_recorded_orders", set())
        if p.get("order_id") in seen:
            return
        seen.add(p.get("order_id"))
        qty = float(o.get("filled_qty") or p.get("qty") or 0)
        px = float(o.get("filled_avg_price") or 0)
        self._measure_fill(p, o, filled=True, qty=qty)
        self.log("fills.jsonl", {"account": self.name, "order_id": p["order_id"], "symbol": p["symbol"],
                                 "side": p["side"], "qty": qty, "planned_qty": p.get("qty"),
                                 "fill": px, "limit_price": p.get("limit_price"),
                                 "half": p.get("half"), "reconciled": True,
                                 "client_order_id": o.get("client_order_id")})
        if p["side"] == "sell" and qty > 0 and px > 0:
            # L8: the sell filled on a later reconcile, not inside the wait. Complete it here, so the
            # position closes, the cooldown starts and a stop still bans re-entry.
            sym = p["symbol"]
            e = self.entries.get(sym) or {}
            entry = float(e.get("entry") or 0)
            if not entry:
                held = self.held().get(sym) or {}
                entry = float(held.get("avg_entry_price") or 0)
            pnl = (px - entry) * qty if entry else 0.0
            self.realized += pnl
            self.closed.append({"symbol": sym, "qty": qty, "entry": entry, "exit": px,
                                "pnl": round(pnl, 2), "rule": p.get("rule"),
                                "readiness_check": self._is_readiness(sym),
                                "reason": p.get("reason"), "quote_defect": p.get("quote_defect"),
                                "quote_reason": p.get("quote_reason"), "reconciled": True,
                                "ts_et": stamp(self.clock())})
            if self._is_readiness(sym):
                self.realized_readiness = float(getattr(self, "realized_readiness", 0.0)) + pnl
                self.__dict__.get("_readiness_symbols", set()).discard(sym)
            self.entries.pop(sym, None)
            self._block_exit(sym, o)
            if p.get("rule") == "stop":
                self.mark_stopped(sym)
            self.log("decisions.jsonl", {"kind": "exit_filled", "account": self.name, "symbol": sym,
                                         "qty": qty, "fill": px, "rule": p.get("rule"),
                                         "reconciled": True, "order_id": p.get("order_id")})
        if p["side"] == "buy" and qty > 0 and px > 0:
            # the owner's rule (2026-12-12): the stop and target are the FILL price's, not the decision
            # ask's, so R is exactly 0.65% of what the position actually paid
            self._relevel_from_fill(p, px)
            e = self.entries.setdefault(p["symbol"], {})
            # EA-3: the send wrote the PLANNED quantity into `qty` (engine.py, entry_decision), and
            # this added the filled quantity to it and divided one fill's value by the sum. A single
            # fill of 100 shares became qty 200 and an entry of half the price, which moved every
            # later P&L and every R multiple on that trade.
            if not e.get("fills") and e.get("qty"):
                e["planned_qty"] = int(e["qty"])
            # F3 (SPEC v09 §7.14): the fill carries its order id, so an exit can be tied to this entry by its parent
            e.setdefault("fills", []).append({"qty": qty, "px": px, "t": o.get("filled_at"),
                                              "order_id": p.get("order_id")})
            filled = sum(float(f["qty"]) for f in e["fills"])
            e["qty"] = int(filled)
            e["entry"] = round(sum(f["qty"] * f["px"] for f in e["fills"]) / filled, 4)
            if p.get("stop") is not None:
                e["stop"] = p.get("stop")
            if p.get("target") is not None:
                e["target"] = p.get("target")
            e.setdefault("halves", {})
            if self.name == "B" and p.get("half"):
                e["halves"][p["half"]] = {"symbol": p["symbol"],   # EA-8: `_unprotected` posted
                                          # {"symbol": null} because the half never carried one
                                          "qty": int(qty), "entry": px, "stop": p.get("stop"),
                                          "target": p.get("target"), "open": True,
                                          "stop_leg": p.get("stop_leg"),
                                          "target_leg": p.get("target_leg"),
                                          "order_id": p["order_id"], "at_target": False}
            self._watch_legs(p, px, int(qty))
            self.log("decisions.jsonl", {"kind": "entry_filled", "account": self.name, "symbol": p["symbol"],
                                         "qty": qty, "fill": px, "stop": p.get("stop"),
                                         "target": p.get("target"), "half": p.get("half"),
                                         "decision_ask": p.get("decision_ask"),
                                         "fill_minus_ask_cents": (round((px - float(p["decision_ask"])) * 100, 3)
                                                                  if p.get("decision_ask") else None),
                                         # SPEC v06 §6 stage times: ... -> fill -> legs replaced
                                         "fill_ts": (str(o.get("filled_at")) if o and o.get("filled_at") else None),
                                         "legs_replaced_ts": p.get("levels_adjusted_ts"),
                                         "levels_from": "the fill price (his rule, 2026-12-12)"})

    def _settle_partial(self, p, o):
        """A buy that will not fill in full: keep what filled, and make sure it has a stop.

        GR-8. This used to begin with a cancel of an order that was already terminal - the watcher
        cancels the parent at the ten-second deadline - so the DELETE was refused, `cancel` returned
        None, and the method returned before posting anything. Whether the filled shares had a stop
        then depended on what Alpaca does with a bracket's legs when a partly filled parent is
        cancelled, which nothing here read. The order is read first now, then its legs: an OCO is
        posted only when there is no live stop leg for what filled, and a refused OCO (L6) sells the
        shares through `_unprotected` instead of leaving them naked.
        """
        if getattr(self, "confirming", False):
            # This method CANCELS the parent and POSTS an OCO. Both are broker mutations, and a
            # confirmation does neither: the order stays pending, the run fails as
            # unresolved_ledger_orders, and a trading process settles it. The guard sits here, at the
            # top, because the cancel below runs before the post and would otherwise slip past a guard
            # placed around the OCO alone.
            self.log("decisions.jsonl", {"kind": "settle_suppressed_confirmation", "account": self.name,
                                         "symbol": p.get("symbol"), "order_id": p.get("order_id"),
                                         "status": str(o.get("status") or "").lower(),
                                         "filled_qty": float(o.get("filled_qty") or 0), "alert": True,
                                         "rule": "the confirmation does not cancel and does not post: a "
                                                 "partial fill found here is recorded and left to a "
                                                 "trading process",
                                         "at": stamp(self.clock())})
            return None
        qf = float(o.get("filled_qty") or 0)
        px = float(o.get("filled_avg_price") or 0)
        status = str(o.get("status") or "").lower()
        if status not in TERMINAL:
            oc = self.cancel(p["order_id"])
            if oc is None:
                return None                      # the broker has not confirmed: read again next cycle
            o = oc
            status = str(o.get("status") or "").lower()
            qf = float(o.get("filled_qty") or qf)
            px = float(o.get("filled_avg_price") or px)
        if qf < 1 or not px:
            self.log("decisions.jsonl", {"kind": "entry_partial_nothing_filled", "account": self.name,
                                         "symbol": p["symbol"], "order_id": p["order_id"],
                                         "status": status})
            return {"cancelled": True}
        self._log_partial_fill(p, o, qf, px, status)
        live = self.live_exit_legs(p)
        if live:
            # the broker kept the bracket's legs for what filled: they are the protection. A second
            # sell for the same shares would be refused, and a stop left on a flat position can open
            # a short.
            # M3 (§6.4, §6.8): the legs were posted from the decision ask; what filled keeps the
            # AVERAGE fill's levels, so they are replaced as a full fill's are (§6.5), before the
            # watch reads their ids - a replace gives each leg a new one.
            self._relevel_from_fill(p, px)
            self._watch_legs(p, px, int(qf))
            self.entries.setdefault(p["symbol"], {}).update({"qty": int(qf), "entry": px,
                                                              "stop": p.get("stop"),
                                                              "target": p.get("target"),
                                                              "settled_partial": True})
            self.log("decisions.jsonl", {"kind": "entry_partial_legs_live", "account": self.name,
                                         "symbol": p["symbol"], "filled_qty": qf, "avg_fill": px,
                                         "live_legs": live,
                                         "rule": "a partly filled entry whose bracket legs are still live "
                                                 "needs no second sell: the legs are the stop and the "
                                                 "target, and they are watched from here"})
            return {"cancelled": True, "filled_qty": qf, "legs_live": live}
        stop, target = entry_levels(px, self.cfg)
        code, resp = self._post_order(oco_body(p["symbol"], int(qf), stop, target, self.cfg, "mo"))
        self.log("decisions.jsonl", {"kind": "entry_partial_settled", "account": self.name,
                                     "symbol": p["symbol"], "planned_qty": p.get("qty"),
                                     "filled_qty": qf, "avg_fill": px, "stop": stop, "target": target,
                                     "oco_http": code, "oco_id": (resp or {}).get("id"),
                                     "rule": "partial buy: remainder cancelled, levels from the average fill, OCO for what filled"})
        self.entries.setdefault(p["symbol"], {}).update({"qty": int(qf), "entry": px, "stop": stop,
                                                          "target": target, "settled_partial": True})
        if code in (200, 201):
            legs = (resp.get("legs") or [])
            # GR-9: the OCO is a SELL that protects a position, not a buy. Tracked as a buy, its
            # target filling was read as an entry (the fill added to the entry quantity, no exit, no
            # cooldown) and its stop filling was logged as an unfilled entry in the missed record.
            settled = {"order_id": resp.get("id"), "symbol": p["symbol"], "side": "sell",
                       "kind": "oco_exit", "rule": "target",
                       "qty": int(qf), "stop": stop, "target": target,
                       "limit_price": limit_price(px, self.cfg), "half": p.get("half"),
                       "legs": [l.get("id") for l in legs],
                       "stop_leg": next((l.get("id") for l in legs if l.get("type") in ("stop", "stop_limit")), None),
                       "target_leg": next((l.get("id") for l in legs if l.get("type") == "limit"), None)}
            self.pending.append(settled)
            self._watch_legs(settled, px, int(qf))
        else:
            # L6: the OCO was refused, so the filled shares have no stop. They are sold at once,
            # through the same path a rejected stop takes, with the prices logged.
            self.log("decisions.jsonl", {"kind": "entry_partial_oco_refused", "account": self.name,
                                         "symbol": p["symbol"], "filled_qty": qf, "avg_fill": px,
                                         "stop": stop, "target": target, "oco_http": code,
                                         "resp": str(resp)[:200],
                                         "rule": "an OCO refused leaves the filled shares unprotected, so "
                                                 "they are sold at once and the refusal is logged"})
            self._unprotected(p["symbol"], int(qf), stop, "oco_refused_%s" % code)
        return {"cancelled": True, "filled_qty": qf, "stop": stop, "target": target, "oco_http": code}

    def _log_partial_fill(self, p, o, qf, px, status):
        """P3 (SPEC v10 §6.8, §12): the shares a partly filled entry bought are a fill in fills.jsonl.

        The settle logged `entry_partial_settled` in decisions.jsonl and nothing in fills.jsonl, so the
        fills log under-counted every partial entry: its only row for the order was the reconcile's
        quantity-less `status: canceled` line. One row per order, the filled quantity at its average
        price, keyed on the same `_recorded_orders` set `_record_fill` uses (and the state persists),
        so a second settle or a later full-fill read of the same order never writes it twice.
        """
        seen = self.__dict__.setdefault("_recorded_orders", set())
        if p.get("order_id") in seen:
            return
        seen.add(p.get("order_id"))
        # EFM (SPEC v10 §6.8): a partial fill is an execution, so its actual slippage is measured
        # like a full fill's - the filled quantity at its average price, once per order (the same
        # `seen` set), or the report's slippage numbers leave out every partial entry
        self._measure_fill(p, dict(o or {}, filled_avg_price=px, filled_qty=qf), filled=True, qty=qf,
                           reason="partial_fill")
        self.log("fills.jsonl", {"account": self.name, "order_id": p["order_id"], "symbol": p["symbol"],
                                 "side": p.get("side") or "buy", "qty": qf, "planned_qty": p.get("qty"),
                                 "fill": px, "limit_price": p.get("limit_price"),
                                 "half": p.get("half"), "reconciled": True, "partial": True,
                                 "status": status, "client_order_id": (o or {}).get("client_order_id")})

    def live_exit_legs(self, p):
        """The legs of this order the broker still has live, read from the order itself.

        GR-8's question, asked of the broker rather than assumed: does a bracket that was partly
        filled and then cancelled still carry its stop? Nothing else in the engine looks.
        """
        live = []
        for leg in (p.get("legs") or []):
            if not leg or leg == p.get("order_id"):
                continue
            o, _code = self.read_order(leg)
            if o and str(o.get("status") or "").lower() in ("new", "accepted", "pending_new",
                                                            "partially_filled", "held"):
                live.append(leg)
        return live

    def _relevel_from_fill(self, p, px):
        """Stop and target are -0.65% and +1.30% of the price that filled. His rule, 2026-12-12.

        The bracket has to carry its legs at the moment it is posted, before the fill is known, so the
        legs are placed from the decision ask and moved here the instant the fill is read. He chose
        this after seeing the trade-off, replacing the rules export's "ask at decision time": R is
        then exactly 0.65% of what the position actually paid. The ask, the fill and the difference
        are logged on every trade so the cost of the choice stays visible.
        """
        stop, target = entry_levels(px, self.cfg)
        old_stop, old_target = p.get("stop"), p.get("target")
        rec = {"kind": "entry_levels_from_fill", "account": self.name, "symbol": p.get("symbol"),
               "order_id": p.get("order_id"), "fill": px, "decision_ask": p.get("decision_ask"),
               "from_stop": old_stop, "stop": stop, "from_target": old_target, "target": target,
               "adjusted_ts": stamp(self.clock()),
               "accepted_ts": p.get("accepted_ts"),
               # CL-9, approved by him 2026-12-12: the bracket is posted from the ask so the position
               # is never unprotected for a moment, then the levels move to the execution price
               "rule": "the stop and the target are set from the fill price; the bracket is posted "
                       "from the decision ask because the legs must exist before the fill is known. "
                       "CL-9, approved by him 2026-12-12"}
        moved_stop = moved_target = True
        if p.get("stop_leg") and (old_stop is None or abs(float(old_stop) - stop) >= 0.005):
            moved_stop, code, new_leg = self._replace_leg(p, "stop", p["stop_leg"],
                                                          {"stop_price": str(stop)}, old_stop, stop)
            rec["stop_http"] = code
            if moved_stop and new_leg and new_leg != p["stop_leg"]:
                rec["stop_leg_replaced"] = {"from": p["stop_leg"], "to": new_leg}
                p["stop_leg"] = self._repoint_leg(p["stop_leg"], new_leg)
        if p.get("target_leg") and (old_target is None or abs(float(old_target) - target) >= 0.005):
            moved_target, code, new_leg = self._replace_leg(p, "target", p["target_leg"],
                                                            {"limit_price": str(target)}, old_target, target)
            rec["target_http"] = code
            if moved_target and new_leg and new_leg != p["target_leg"]:
                rec["target_leg_replaced"] = {"from": p["target_leg"], "to": new_leg}
                p["target_leg"] = self._repoint_leg(p["target_leg"], new_leg)
        if moved_stop:
            p["stop"] = stop
        if moved_target:
            p["target"] = target
        if "stop_http" in rec or "target_http" in rec:
            self.log("decisions.jsonl", rec)
            # the stage time the report reads: the legs are back at the fill's levels
            p["levels_adjusted_ts"] = stamp(self.clock())
        return p["stop"], p["target"]

    def _replace_leg(self, p, which, leg_id, body, old_level, new_level):
        """Replace one bracket leg with the fill's level, retrying once, as CL-9 requires.

        A rejected replace leaves the ask-based leg in force, because it is still protecting the
        position: the position is never sold for this. The rejection is logged with the stop, the
        bid, the ask and the last trade, the replace is retried once, and if the retry fails too the
        trade is flagged for the report.
        """
        if self._confirming_refusal("replace_suppressed_confirmation", p.get("symbol"),
                                    {"leg": which, "leg_id": leg_id, "kept_level": old_level,
                                     "wanted_level": new_level}):
            return False, None, leg_id
        snap = {}
        try:
            if getattr(self, "market", None) is not None:
                snap = self.market.snapshot(p.get("symbol")) or {}
        except Exception:
            snap = {}
        codes = []
        for attempt in (1, 2):
            code, resp = self.client.patch("/v2/orders/%s" % leg_id, body)
            codes.append(code)
            if code in (200, 201, 204):
                # Alpaca's replace does not edit the order: it retires it and returns a NEW id, which
                # is why the response's `id` is the only place the live leg can be found. Discarding it
                # left every reader of the old id looking at a `replaced` order for ever - the engine
                # stopped watching the protection the moment the stop moved.
                new_id = (resp or {}).get("id") if isinstance(resp, dict) else None
                return True, code, (new_id or leg_id)
            self.log("decisions.jsonl", {"kind": "levels_adjustment_rejected", "account": self.name,
                                         "symbol": p.get("symbol"), "leg": which, "http": code,
                                         "attempt": attempt, "kept_level": old_level, "wanted_level": new_level,
                                         "stop_price": p.get("stop"), "bid": snap.get("bid"),
                                         "ask": snap.get("ask"), "last": snap.get("last"),
                                         "resp": str(resp)[:200], "at": stamp(self.clock()),
                                         "rule": "a rejected replace leaves the ask-based leg in force and is "
                                                 "logged with the stop, bid, ask and last trade; retried once"})
            self.sleep(0.2)
        flagged = {"symbol": p.get("symbol"), "account": self.name, "leg": which,
                   "kept_level": old_level, "wanted_level": new_level, "http": codes,
                   "at": stamp(self.clock())}
        self.__dict__.setdefault("levels_unadjusted", []).append(flagged)
        self.log("decisions.jsonl", dict(flagged, kind="levels_adjustment_failed",
                                         rule="both attempts rejected: the trade keeps the ask-based legs and is "
                                              "flagged in the report"))
        return False, codes[-1], leg_id

    def _watch_legs(self, p, px, qty):
        """Watch every broker leg that can close this position.

        A's bracket closes at the broker through its stop or target leg and B's halves do the same.
        Nothing in the engine sees those fills unless it reads the legs, and an unread fill means a
        trade missing from fills.jsonl and from every report built on it, no cooldown, and a name
        that can be bought again straight after a stop. `_check_exit_legs` reads each leg once a
        cycle; `_leg_filled` records what it finds.
        """
        for leg, kind in ((p.get("stop_leg"), "stop"), (p.get("target_leg"), "target")):
            if not leg or any(r.get("leg_id") == leg for r in self.exit_legs):
                continue
            self.exit_legs.append({"symbol": p["symbol"], "leg_id": leg, "kind": kind, "qty": qty,
                                   "half": p.get("half"), "entry": px, "order_id": p.get("order_id"),
                                   "stop": p.get("stop"), "target": p.get("target")})

    def _half_of(self, sym, leg_id):
        """Which of B's halves a leg belongs to, when the engine still has that record."""
        for n, h in (((self.entries.get(sym) or {}).get("halves")) or {}).items():
            if leg_id in (h.get("stop_leg"), h.get("target_leg")):
                return n
        return None

    def _uncovered_halves(self, sym):
        """B's open halves whose own legs do not protect them: [(half, record)], in half order.

        F1 (SPEC v09 §7.14): one OCO per half. The guard and the re-protect used to ask which leg
        KINDS the symbol had, so the first half's stop and target answered for the runner too, and a
        runner whose stop was gone was called protected. Each half is asked about its own legs: a
        stop always, and a target unless it is the runner or already past its target - the shape
        `_reprotect` posts. A leg not tied to a half protects no half.
        """
        halves = ((self.entries.get(sym) or {}).get("halves")) or {}
        out = []
        for n, h in sorted(halves.items()):
            if not h.get("open") or not h.get("qty"):
                continue
            have = {r.get("kind") for r in self.exit_legs
                    if r.get("symbol") == sym and r.get("half") == n}
            need = {"stop"} if (n == 2 or h.get("at_target")) else {"stop", "target"}
            if not need <= have:
                out.append((n, h))
        return out

    def _open_halves(self, sym):
        halves = ((self.entries.get(sym) or {}).get("halves")) or {}
        return [n for n, h in halves.items() if h.get("open") and h.get("qty")]

    def _repair_halves(self, sym, leg_id, kind, qty):
        """Tie an adopted leg to the half it belongs to, so a fill on it can still be read.

        The halves carry their legs' ids from the entry, and an id the broker no longer has is not a
        leg: after a re-protect the halves kept the entry's ids, so a fill on the first half's target
        could not be tied to half 1 and the runner never armed.
        """
        halves = ((self.entries.get(sym) or {}).get("halves") or {})
        if not halves:
            return None
        key = "stop_leg" if kind == "stop" else "target_leg"
        try:
            want = int(float(qty or 0))
        except (TypeError, ValueError):
            want = 0
        cands = [(n, h) for n, h in halves.items() if int(float(h.get("qty") or 0)) == want]
        if not cands:
            return None
        for n, h in cands:
            if not h.get(key):
                h[key] = leg_id
                return n
        n, h = cands[0]
        h[key] = leg_id
        return n

    def adopt_exit_legs(self, only=None):
        """Learn the broker's own exit orders, and record the exits it already performed.

        2026-12-14: `exit_legs` starts empty in a new process, so the guard read a protected position
        as unprotected, posted a second sell for shares an order already held, and took a 403 every
        minute while the portal published no target. The broker is the source for what holds the
        shares and for what it already sold, so it is asked here before anything is cancelled or
        posted.
        """
        code, rows = self.client.get("/v2/orders", {"status": "all", "limit": 500,
                                                    "direction": "desc", "nested": "true"})
        if code != 200 or not isinstance(rows, list):
            self.log("system.jsonl", {"event": "open_orders_unavailable", "account": self.name,
                                      "http": code, "action": "leg ids not adopted; nothing cancelled"})
            return 0
        # F4 (SPEC v10 §7.14): with `nested=true` Alpaca returns a bracket as one row - the buy
        # parent - with its stop and target only inside `legs`. Reading the top level alone skipped
        # every leg of a filled bracket, so each order's legs are read as rows of their own.
        rows = flatten_orders(rows)
        held = self.held() or {}
        known = {r.get("leg_id") for r in self.exit_legs}
        # a leg list restored from the state file carries the ids but not always the half they belong
        # to: repair the tie before deciding anything, or a fill on half 1's target cannot arm the runner
        for r in self.exit_legs:
            if r.get("half") is None:
                r["half"] = self._repair_halves(r.get("symbol"), r.get("leg_id"), r.get("kind"), r.get("qty"))
        adopted = 0
        for o in rows:
            sym = o.get("symbol")
            if only and sym != only:
                continue
            if (o.get("side") or "").lower() != "sell":
                continue
            status = str(o.get("status") or "").lower()
            # an exit the broker performed while this process was not watching is a trade: record it,
            # or the position stays in the engine's book and the portal keeps a target for it
            if status == "filled" and sym not in held:
                leg_id = o.get("id")
                if leg_id in self._leg_recorded or sym not in self.entries:
                    continue
                if not self._owns_exit(sym, o):
                    continue
                e = self.entries.get(sym) or {}
                kind = "stop" if (o.get("type") or "").lower() in ("stop", "stop_limit") else "target"
                self._leg_filled({"symbol": sym, "leg_id": leg_id, "kind": kind,
                                  "qty": float(o.get("filled_qty") or o.get("qty") or 0),
                                  "entry": e.get("entry"), "half": self._half_of(sym, leg_id),
                                  "order_id": o.get("id"), "stop": e.get("stop"),
                                  "target": e.get("target")}, o)
                continue
            if status not in NON_TERMINAL or sym not in held:
                continue
            e = self.entries.setdefault(sym, {})
            if not e.get("entry"):
                try:
                    e["entry"] = float(held[sym].get("avg_entry_price") or 0) or None
                except (TypeError, ValueError):
                    e["entry"] = None
            recs = []
            # each leg is a row of its own after `flatten_orders`, so only the row itself is read
            if o.get("id"):
                if (o.get("type") or "").lower() in ("stop", "stop_limit"):
                    recs.append((o.get("id"), "stop", o.get("stop_price")))
                elif o.get("limit_price"):
                    recs.append((o.get("id"), "target", o.get("limit_price")))
            for leg_id, kind, level in recs:
                try:
                    if kind == "stop" and level:
                        e["stop"] = float(level)
                    if kind == "target" and level:
                        e["target"] = float(level)
                except (TypeError, ValueError):
                    pass
                if leg_id in known:
                    continue
                _qty = float(o.get("qty") or held[sym].get("qty") or 0)
                self.exit_legs.append({"symbol": sym, "leg_id": leg_id, "kind": kind,
                                       "qty": _qty,
                                       "half": (self._half_of(sym, leg_id)
                                                or self._repair_halves(sym, leg_id, kind, _qty)),
                                       "entry": e.get("entry"), "order_id": o.get("id"),
                                       "stop": e.get("stop"), "target": e.get("target"),
                                       "adopted": True})
                known.add(leg_id)
                adopted += 1
        if adopted:
            self.log("decisions.jsonl", {"kind": "exit_legs_adopted", "account": self.name,
                                         "count": adopted,
                                         "legs": [r["leg_id"] for r in self.exit_legs if r.get("adopted")],
                                         "at": stamp(self.clock()),
                                         "rule": "a leg this process did not post is still a leg: it is "
                                                 "adopted from the broker before anything is cancelled "
                                                 "or posted"})
        return adopted

    def _owns_exit(self, sym, o):
        """Is this filled sell an exit of the position the engine holds in `entries` today?

        F3 (SPEC v09 §7.14): the order list read by `adopt_exit_legs` is the broker's last 500 orders, not today's,
        and not this position's. Yesterday's stop, or the exit of an earlier round trip, was adopted
        as a fill for a later entry decision that never filled - a phantom trade, and a phantom stop
        that banned the name. A sell is this position's only when its entry filled and the sell is
        tied to it: by its own id or its parent's among the orders this entry is known by, or by a
        fill stamped in today's session at or after the entry's first fill. Anything else is not
        adopted.
        """
        e = self.entries.get(sym) or {}
        fills = e.get("fills") or []
        if not fills:
            return False                           # an entry decision that never filled has no exit
        ids = {f.get("order_id") for f in fills}
        for h in (e.get("halves") or {}).values():
            ids.update((h.get("order_id"), h.get("stop_leg"), h.get("target_leg")))
        for r in self.exit_legs:
            if r.get("symbol") == sym:
                ids.update((r.get("leg_id"), r.get("order_id"), r.get("replaced_from")))
        for p in self.pending:
            if p.get("symbol") == sym:
                ids.add(p.get("order_id"))
                ids.update(p.get("legs") or [])
        ids.discard(None)
        if o.get("id") in ids or o.get("parent_id") in ids:
            return True

        def _t(ts):
            try:
                return _md_mod.parse_iso(ts).astimezone(ET) if ts else None
            except Exception:                      # noqa: BLE001 - an unreadable stamp is no time
                return None
        when = _t(o.get("filled_at"))
        starts = [_t(f.get("t")) for f in fills]
        if when is None or not starts or None in starts:
            return False
        if when.date() != self.clock().astimezone(ET).date():
            return False                           # not today's session
        return when >= min(starts)

    def _check_exit_legs(self):
        """Read every watched leg once. A leg that filled is a trade the broker already made."""
        self.adopt_exit_legs()
        for rec in list(self.exit_legs):
            o, code = self.read_order(rec["leg_id"])
            if not o:
                if code == 404:
                    # 2026-12-14: a leg the broker does not have is not a leg. Keeping it watched made
                    # the position look protected forever; that is the other half of the 09:42 naked run.
                    self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != rec["leg_id"]]
                    self.log("decisions.jsonl", {"kind": "leg_lost_unattributed", "account": self.name,
                                                 "symbol": rec.get("symbol"), "leg_id": rec["leg_id"],
                                                 "leg": rec.get("kind"), "broker_status": "404",
                                                 "alert": True, "at": stamp(self.clock()),
                                                 "rule": "a watched leg the broker no longer has is a lost leg: "
                                                         "the position is re-protected at once"})
                    self._reprotect(rec.get("symbol"))
                    continue
                self.log("system.jsonl", {"event": "leg_status_unavailable", "account": self.name,
                                          "order_id": rec["leg_id"], "symbol": rec.get("symbol"),
                                          "http": code, "action": "kept watched; read again next cycle"})
                continue
            st = o.get("status")
            if st == "replaced":
                new_id = o.get("replaced_by") or o.get("replaces")
                if new_id:
                    rec["leg_id"] = self._repoint_leg(rec["leg_id"], new_id)
                    continue
                self.log("system.jsonl", {"event": "leg_replaced_without_successor",
                                          "account": self.name, "order_id": rec["leg_id"],
                                          "symbol": rec.get("symbol"), "alert": True})
                continue
            if st == "filled":
                self._leg_filled(rec, o)
            elif st in ("canceled", "expired", "rejected"):
                # a bracket is OCO: the sibling leg dies with the fill, and a leg the engine cancelled
                # itself is dropped by exit_position. Neither is a trade.
                # 2026-12-14: a leg that comes back terminal WITHOUT the engine's own cancel record was
                # taken by something else. Dropping it silently is how both accounts went naked at
                # 09:42 ET with no record and no alert.
                if st == "canceled" and rec["leg_id"] not in getattr(self, "cancelled_leg_ids", set()):
                    # F5 (SPEC v10 §7.14): a bracket is OCO, so the broker cancels the stop when the
                    # target fills. The stop is read first, so its partner's fill had not been booked
                    # yet and the cancel read as a lost leg - an alert and a re-protect on a normal
                    # exit. The partner is read: if it filled, that fill is booked (which retires this
                    # leg with it) and nothing was lost.
                    sib = self._filled_sibling(rec)
                    if sib is not None:
                        srec, so = sib
                        self._leg_filled(srec, so)
                        self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != rec["leg_id"]]
                        self.log("decisions.jsonl", {"kind": "leg_cancelled_by_oco_fill", "account": self.name,
                                                     "symbol": rec.get("symbol"), "leg_id": rec["leg_id"],
                                                     "leg": rec.get("kind"), "filled_leg": srec.get("leg_id"),
                                                     "filled_kind": srec.get("kind"), "half": rec.get("half"),
                                                     "at": stamp(self.clock()),
                                                     "rule": "a leg the broker cancelled because its OCO partner "
                                                             "filled is the exit, not a lost leg"})
                        continue
                self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != rec["leg_id"]]
                if rec["leg_id"] not in getattr(self, "cancelled_leg_ids", set()):
                    self.log("decisions.jsonl", {"kind": "leg_lost_unattributed", "account": self.name,
                                                 "symbol": rec.get("symbol"), "leg_id": rec["leg_id"],
                                                 "leg": rec.get("kind"), "broker_status": st,
                                                 "alert": True, "at": stamp(self.clock()),
                                                 "rule": "a leg that goes terminal without the engine's own "
                                                         "cancel is not dropped silently: the position is "
                                                         "re-protected at once and the loss is recorded"})
                    self._reprotect(rec.get("symbol"))
        self.ensure_protected()
        return None

    def _confirming_refusal(self, kind, sym, detail, exposure=False):
        """F6 (SPEC v10 §7.13): while a confirmation books, nothing is sent to the broker.

        `781a560` put this guard on `_settle_partial` and `_reprotect`. Every other write the
        confirmation's reconcile can reach - a leg replaced from a fill, a runner's stop moved, a
        protective market sell - asks here first. Returns True when the caller must not send; the
        refusal is logged with an alert, and a position left without the order it needed is recorded
        as exposure, which fails the confirmation and leaves it to a trading process.
        """
        if not getattr(self, "confirming", False):
            return False
        if exposure and sym:
            suppressed = self.__dict__.setdefault("suppressed_protection", [])
            if not any(item.get("symbol") == sym for item in suppressed):
                suppressed.append({"symbol": sym, "qty": (self.held() or {}).get(sym, {}).get("qty"),
                                   "watched": [r.get("kind") for r in self.exit_legs
                                               if r.get("symbol") == sym],
                                   "at": stamp(self.clock())})
        self.log("decisions.jsonl", dict(detail or {}, kind=kind, account=self.name, symbol=sym,
                                         alert=True, at=stamp(self.clock()),
                                         rule="the confirmation books what the broker reports and sends "
                                              "nothing: this write is left to a trading process"))
        return True

    def _filled_sibling(self, rec):
        """The OCO partner of a watched leg, when the broker says it filled: (record, order) or None.

        The partner is the other kind of leg on the same symbol and the same half, the shape both the
        bracket and `_reprotect` post. A runner's stop has no partner, so it never finds one.
        """
        for r in list(self.exit_legs):
            if r is rec or r.get("leg_id") == rec.get("leg_id"):
                continue
            if r.get("symbol") != rec.get("symbol") or r.get("half") != rec.get("half"):
                continue
            if r.get("kind") == rec.get("kind") or r.get("leg_id") in self._leg_recorded:
                continue
            o, _code = self.read_order(r.get("leg_id"))
            if o and str(o.get("status") or "").lower() == "filled":
                return r, o
        return None

    def _reprotect(self, sym):
        """One OCO pair on a position the engine still holds: a stop and a target that share the shares."""
        pos = (self.held() or {}).get(sym)
        if not pos:
            return False
        qty = pos.get("qty")
        if getattr(self, "confirming", False):
            # A confirmation reads and books; it does not open positions. Re-protecting here would post
            # an OCO during a run whose job is to establish that the day is over.
            suppressed = self.__dict__.setdefault("suppressed_protection", [])
            if not any(item.get("symbol") == sym for item in suppressed):
                # One entry per symbol per run. The guard is reached once per missing leg and again from
                # the guard pass, and three identical rows in the alert read as three exposures where
                # there is one. The first entry is kept: it is the one that still knows which legs the
                # position had.
                suppressed.append(
                    {"symbol": sym, "qty": (self.held() or {}).get(sym, {}).get("qty"),
                     "watched": [r.get("kind") for r in self.exit_legs if r.get("symbol") == sym],
                     "at": stamp(self.clock())})
            self.log("decisions.jsonl", {"kind": "reprotect_suppressed_confirmation", "account": self.name,
                                         "symbol": sym, "alert": True,
                                         "rule": "the confirmation does not post orders: a missing leg "
                                                 "found here is recorded and left to a trading process",
                                         "at": stamp(self.clock())})
            return False
        if ((getattr(self, "flatten_blocked", None) or {}).get(sym) or {}).get("legs"):
            # FL-3: a symbol whose flatten could not confirm its own legs is not re-protected. A fresh
            # leg holds the shares the next attempt needs to sell, so re-arming it every cycle is what
            # turns one unconfirmed cancel into a loop that ends with the position still held and one
            # more leg on it each minute. The guard sits after the confirmation's, deliberately: a
            # confirmation that finds this position still records the exposure through
            # `suppressed_protection` and fails the run, and it is not this map's business to hide it.
            # A flatten that failed for any other reason - the legs gone and the sell refused - is not
            # in this map, because a naked position still wants a stop.
            self.log("decisions.jsonl", {"kind": "reprotect_suppressed_flatten_blocked",
                                         "account": self.name, "symbol": sym,
                                         "legs_unconfirmed": (self.flatten_blocked.get(sym) or {}).get("legs"),
                                         "alert": True, "at": stamp(self.clock()),
                                         "rule": "the flatten could not free this position's legs, so a "
                                                 "fresh leg is not posted for shares it is trying to sell"})
            return False

        # 2026-12-14: the shares may already be reserved by a live order this process did not post.
        # Adopt it first. A position the broker already has a stop and a target on is protected, and
        # nothing is cancelled; shares held for an order the engine cannot see are left alone too,
        # because cancelling there sells protection it cannot replace.
        self.adopt_exit_legs(only=sym)
        kinds = {r.get("kind") for r in self.exit_legs if r.get("symbol") == sym}
        # F1 (SPEC v09 §7.14): B's halves are asked one by one. A half whose own legs are live is
        # protected and is left alone - its legs are not cancelled - and only the halves that are not
        # get an order. The symbol's kinds answered for both halves before, so the first half's OCO
        # hid a runner with no stop.
        open_halves = self._open_halves(sym)
        bare = self._uncovered_halves(sym) if open_halves else []
        covered = set(open_halves) - {n for n, _h in bare}
        if (open_halves and not bare) or (not open_halves and {"stop", "target"} <= kinds):
            self.log("decisions.jsonl", {"kind": "reprotect_skipped_protected", "account": self.name,
                                         "symbol": sym, "qty": qty, "at": stamp(self.clock()),
                                         "rule": "a position the broker already has a stop and a target on "
                                                 "is protected: nothing is cancelled and nothing is posted"})
            return False
        need_qty = sum(float(h.get("qty") or 0) for _n, h in bare) if covered else float(qty)
        try:
            avail = float(pos.get("qty_available"))
        except (TypeError, ValueError):
            avail = None
        if avail is not None and avail < need_qty:
            self.log("decisions.jsonl", {"kind": "reprotect_refused_shares_held", "account": self.name,
                                         "symbol": sym, "qty": qty, "qty_available": avail, "alert": True,
                                         "at": stamp(self.clock()),
                                         "rule": "shares already held by a live order are not re-protected: "
                                                 "the engine cancels nothing it cannot replace"})
            return False
        lv = self.entries.get(sym) or {}
        stop, target = lv.get("stop"), lv.get("target")
        if not stop or not target:
            try:
                px = float(pos.get("avg_entry_price") or 0.0)
                stop, target = entry_levels(px, self.cfg) if px else (None, None)
            except Exception:
                stop, target = None, None
        if not stop or not target:
            self.log("decisions.jsonl", {"kind": "reprotect_no_levels", "account": self.name, "symbol": sym,
                                         "qty": qty, "alert": True, "at": stamp(self.clock()),
                                         "rule": "no stored levels and none computable: left to the 15:50 flatten"})
            return False
        # free the shares first: a resting stop holds them, and an OCO for the same shares is refused
        # F1: a half that is protected keeps its legs; only the rest are cancelled to free the shares
        freed = self.cancel_exit_legs(sym, keep_halves=covered)
        self.refresh()
        if sym not in (self.held() or {}):
            return False
        tif = self.cfg.get("time_in_force", "day")
        # SPEC v08 section 7: B's entry is split in two, an odd share goes to the second half, the
        # first half exits at the target and the second half runs. Re-protecting B as one order for
        # the whole quantity collapses that split - which is what happened to B's PEP on 2026-12-14,
        # where a single 146-share OCO sold the whole position at the first target and the runner
        # never existed. One order per open half: the first half an OCO, the runner a stop, no target.
        parts = []
        for n, h in sorted((((self.entries.get(sym) or {}).get("halves")) or {}).items()):
            if not h.get("open") or not h.get("qty") or n in covered:
                continue
            try:
                pstop = float(h.get("stop") or stop)
                ptarget = float(h.get("target") or target)
            except (TypeError, ValueError):
                continue
            stop_only = (n == 2) or bool(h.get("at_target"))
            parts.append((n, float(h.get("qty")), pstop, ptarget, stop_only))
        if not parts and not covered:
            parts = [(None, float(qty), float(stop), float(target), False)]
        ok_all = True
        for half, pqty, pstop, ptarget, stop_only in parts:
            if stop_only:
                body = {"symbol": sym, "qty": str(int(pqty)), "side": "sell", "type": "stop",
                        "stop_price": "%.2f" % pstop, "time_in_force": tif,
                        "client_order_id": client_order_id("mrs", sym)}
            else:
                body = {"symbol": sym, "qty": str(int(pqty)), "side": "sell", "type": "limit",
                        "limit_price": "%.2f" % ptarget, "time_in_force": tif, "order_class": "oco",
                        "take_profit": {"limit_price": "%.2f" % ptarget},
                        "stop_loss": {"stop_price": "%.2f" % pstop},
                        "client_order_id": client_order_id("mro", sym)}
            code, resp = self._post_order(body)
            legs = ((resp or {}).get("legs") or []) if isinstance(resp, dict) else []
            ids = [l.get("id") for l in legs if isinstance(l, dict) and l.get("id")]
            own = (resp or {}).get("id") if isinstance(resp, dict) else None
            if stop_only and own:
                ids = [own]
            rec = {"kind": "reprotect", "account": self.name, "symbol": sym, "qty": pqty, "half": half,
                   "shape": "stop_only" if stop_only else "oco",
                   "stop": pstop, "target": None if stop_only else ptarget, "http": code,
                   "oco_id": own, "legs": ids, "freed": (freed or {}).get("cancelled"),
                   "resp": json.dumps(resp)[:300] if code not in (200, 201) else None,
                   "at": stamp(self.clock()),
                   "rule": "a held position carries one order per half: the first half an OCO pair, the "
                           "runner a stop with no target (SPEC v08 section 7)"}
            self.log("decisions.jsonl", rec)
            want = 1 if stop_only else 2
            if code not in (200, 201) or len(ids) != want:
                ok_all = False
                continue
            # RW (SPEC v11 §7.14): the leg carries the entry of the shares it protects. It was written
            # with `entry: None`, and `_leg_filled` books (fill - entry) x qty only for a non-zero
            # entry, so every exit through a re-protected leg was booked at 0.00 - B's WM second half
            # on 15 Dec 2026 lost 66.12 and was counted flat.
            pentry = self._entry_for(sym, half, pos)
            if stop_only:
                self.exit_legs.append({"symbol": sym, "leg_id": own, "kind": "stop", "qty": pqty,
                                       "half": half, "entry": pentry, "stop": pstop, "target": None})
            else:
                for l in legs:
                    self.exit_legs.append({"symbol": sym, "leg_id": l.get("id"),
                                           "kind": "stop" if (l.get("type") or "").lower() == "stop" else "target",
                                           "qty": pqty, "half": half, "entry": pentry,
                                           "stop": pstop, "target": ptarget})
            h = (((self.entries.get(sym) or {}).get("halves")) or {}).get(half) if half else None
            if h is not None:
                if stop_only:
                    h["stop_leg"] = own
                    h["target_leg"] = None
                else:
                    for l in legs:
                        if (l.get("type") or "").lower() == "stop":
                            h["stop_leg"] = l.get("id")
                        else:
                            h["target_leg"] = l.get("id")
        return ok_all

    def _entry_for(self, sym, half=None, pos=None):
        """The entry price of the shares a leg protects: the half's own fill, then the position's
        blended entry, then the broker's average entry. None when nothing knows it (RW)."""
        e = self.entries.get(sym) or {}
        h = ((e.get("halves") or {}).get(half)) if half else None
        for v in ((h or {}).get("entry"), e.get("entry"), (pos or {}).get("avg_entry_price")):
            try:
                if v is not None and float(v) > 0:
                    return float(v)
            except (TypeError, ValueError):
                continue
        return None

    def ensure_protected(self):
        """The guard: every held position must have a watched leg. If not, re-protect it now."""
        held = self.held() or {}
        kinds = {}
        for r in self.exit_legs:
            kinds.setdefault(r.get("symbol"), set()).add(r.get("kind"))
        for sym in held:
            # a short is not a position this long-only engine protects, and a sell stop on it would add
            # to the short: the one signature of an oversell is a negative quantity, so it is skipped
            # rather than "protected". `flatten_oversold` is what records how it happened.
            if float(held[sym].get("qty") or 0) <= 0:
                continue
            have = kinds.get(sym) or set()
            # SPEC v08 section 7: the runner carries a stop and no target, so a position whose open
            # halves have all reached the target needs a stop only. Demanding a target there is what
            # would put a target back on a runner.
            halves = ((self.entries.get(sym) or {}).get("halves") or {})
            # F1 (SPEC v09 §7.14): B's open halves are each asked about their own legs. The symbol's
            # kinds let the first half's stop and target stand for a runner whose stop was gone.
            open_halves = self._open_halves(sym)
            if open_halves:
                if not self._uncovered_halves(sym):
                    continue
            else:
                need_target = any(h.get("open") and not h.get("at_target") for h in halves.values()) \
                    if halves else True
                if "stop" in have and (not need_target or "target" in have):
                    continue
            # never re-protect a symbol that is being exited or has already closed today: a leg that
            # outlives its position is the same defect from the other side (GR-6 test, 2026-12-14)
            if any((p.get("side") or "").lower() == "sell" and p.get("symbol") == sym for p in self.pending):
                continue
            # F1: a closed row for B's first half is not the position closing. While a half is still
            # open on a held position its shares want a stop, whatever closed before it.
            if not open_halves and any((c.get("symbol") == sym) for c in (self.closed or [])):
                continue
            if True:
                self.log("decisions.jsonl", {"kind": "position_unprotected", "account": self.name,
                                             "symbol": sym, "qty": held[sym].get("qty"), "alert": True,
                                             "at": stamp(self.clock()),
                                             "rule": "a held position with no watched leg is unprotected; it is "
                                                     "re-protected before anything else this cycle"})
                self._reprotect(sym)
        return None

    def _leg_filled(self, rec, o):
        """Record an exit the broker performed: fills row, closed record, cooldown, stop ban."""
        leg = rec["leg_id"]
        if leg in self._leg_recorded:
            return None
        self._leg_recorded.add(leg)
        sym = rec.get("symbol")
        kind = rec.get("kind")
        half = rec.get("half")
        e = self.entries.get(sym) or {}
        h = (e.get("halves") or {}).get(half) if half else None
        # B's runner stopped at its entry is a different exit from a -0.65% stop-out: it is a
        # breakeven, it does not ban re-entry, and the cooldown still starts
        rule = "breakeven" if (kind == "stop" and h and h.get("at_target")) else kind
        px = float(o.get("filled_avg_price") or rec.get("target") or rec.get("stop") or 0)
        qty = float(o.get("filled_qty") or o.get("qty") or rec.get("qty") or 0)
        # RW: a leg written without its entry is booked from the half or the position that still knows
        # it. One that nothing can price is flagged, not booked as a flat trade.
        entry = float(rec.get("entry") or 0) or float(self._entry_for(sym, half) or 0)
        entry_unknown = not entry
        if entry_unknown:
            self.log("decisions.jsonl", {"kind": "exit_entry_unknown", "account": self.name, "symbol": sym,
                                         "leg": kind, "order_id": leg, "qty": qty, "fill": px,
                                         "half": half, "alert": True, "at": stamp(self.clock()),
                                         "rule": "an exit whose entry price nothing recorded cannot be "
                                                 "priced: its P&L is missing from realized, not zero"})
        pnl = (px - entry) * qty if entry and px else 0.0
        self.realized += pnl
        self.closed.append({"symbol": sym, "qty": qty, "entry": entry, "exit": px,
                            "pnl": round(pnl, 2), "rule": rule,
                            **({"entry_unknown": True} if entry_unknown else {}),
                            # EA-16: this is the third way a position closes, and a readiness-check
                            # position can close here too - a stop or target leg the broker filled.
                            # The same tag and the same exclusion apply as on the engine's own exits.
                            "readiness_check": self._is_readiness(sym),
                            "reason": "the broker's %s leg filled" % kind,
                            "leg_order_id": leg, "half": rec.get("half"),
                            "ts_et": stamp(self.clock())})
        if self._is_readiness(sym):
            self.realized_readiness = float(getattr(self, "realized_readiness", 0.0)) + pnl
            self.__dict__.get("_readiness_symbols", set()).discard(sym)
        self.log("fills.jsonl", {"account": self.name, "order_id": leg, "symbol": sym, "side": "sell",
                                 "qty": qty, "fill": px, "rule": rule, "status": "filled",
                                 "leg": kind, "half": rec.get("half"), "parent": rec.get("order_id"),
                                 "reconciled": True, "client_order_id": o.get("client_order_id")})
        self.log("decisions.jsonl", {"kind": "exit_leg_filled", "account": self.name, "symbol": sym,
                                     "leg": kind, "rule": rule, "order_id": leg, "qty": qty, "fill": px,
                                     "entry": entry, "pnl": round(pnl, 2), "half": rec.get("half"),
                                     # the explanation must not overwrite the rule it explains: a
                                     # duplicate "rule" key made every broker leg fill read as its own
                                     # rule text
                                     "rule_text": "a stop or target that fills at the broker is a trade: it "
                                                  "is recorded, it starts the cooldown, and a stop bans re-entry"})
        self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != leg]
        # the other leg of the same bracket is OCO: it is dead now and will never fill
        self.exit_legs = [r for r in self.exit_legs
                          if not (r.get("symbol") == sym and r.get("half") == half)]
        if half:
            h = h if h is not None else {}
            h["open"] = False
            h.pop("quote_defect_candles", None)     # S2 (SPEC v10 §7.12): a closed half waits on nothing
            h["exit"] = px
            h["exit_rule"] = rule
            if kind == "target":
                h["at_target"] = True
        if rule == "stop":
            self.mark_stopped(sym)
        self._block_exit(sym, o)
        if half == 1 and kind == "target":
            h2 = (e.get("halves") or {}).get(2)
            if h2:
                # the second half only becomes a runner once the first half has hit its target: the
                # engine's runner exits are gated on this flag
                h2["at_target"] = True
                # L7: the second half's stop moves to ITS OWN entry, not the blended one. Two halves
                # filled at different prices have a blended entry that is neither half's price, so
                # moving to it put the runner's stop at a level the runner never paid.
                runner_entry = h2.get("entry") if h2.get("entry") is not None else e["entry"]
                moved = self.move_stop(h2, runner_entry)
                self.log("decisions.jsonl", {"kind": "b_second_half_stop_moved", "account": "B",
                                             "symbol": sym, "from": h2.get("stop"), "to": runner_entry,
                                             "blended_entry": e.get("entry"),
                                             "ok": moved,
                                             "rule": "after the target, the second half's stop moves to the "
                                                     "entry price"})
        if not any(r.get("symbol") == sym for r in self.exit_legs):
            self.entries.pop(sym, None)
        return {"symbol": sym, "rule": kind, "fill": px, "qty": qty, "pnl": round(pnl, 2)}

    def move_stop(self, half, new_stop):
        """Move a half's stop at the broker, and only then believe it.

        Two defects lived here. The recorded stop was moved BEFORE the PATCH, so a refused move left
        the engine believing the position was protected at a level the broker never accepted. And the
        response was discarded, so a successful replace - which retires the old order and returns a
        NEW id - left the half pointing at a dead order and the new one unwatched.
        """
        leg = half.get("stop_leg")
        if not leg:
            return False
        if self._confirming_refusal("move_stop_suppressed_confirmation",
                                    half.get("symbol") or half.get("_symbol"),
                                    {"leg_id": leg, "from": half.get("stop"), "to": new_stop},
                                    exposure=True):
            return False
        code, resp = self.client.patch("/v2/orders/%s" % leg, {"stop_price": str(round(float(new_stop), 2))})
        half["stop_replace_http"] = code
        if code == 422:
            # `_unprotected` posts a protective order for the shares; it needs a symbol, and B's
            # halves carry none, which is how `{"symbol": null}` reached the broker
            self._unprotected(half.get("symbol") or half.get("_symbol"),
                              int(half.get("qty") or 0), float(new_stop), "stop_patch_422")
            return False
        if code not in (200, 201, 204):
            return False
        new_id = (resp or {}).get("id") if isinstance(resp, dict) else None
        if new_id and new_id != leg:
            half["stop_leg"] = self._repoint_leg(leg, new_id)
        half["stop"] = new_stop
        return True

    def _repoint_leg(self, old_id, new_id):
        """Follow a replaced leg everywhere it is remembered, and return the id now in force."""
        for rec in self.exit_legs:
            if rec.get("leg_id") == old_id:
                rec["leg_id"] = new_id
                rec["replaced_from"] = old_id
        self.log("system.jsonl", {"event": "leg_replaced", "account": self.name,
                                  "from": old_id, "to": new_id,
                                  "rule": "a replace returns a new order id; every reader follows it"})
        return new_id

    def _unprotected(self, sym, qty, stop, why):
        """A stop Alpaca refuses because its price is at or above the market leaves the position naked.

        The rule is that it is never left unprotected: sell it at once, through the engine, and log
        the stop, the bid, the ask and the last trade at that moment so how often this happens, and
        what it cost, is measured rather than guessed.
        """
        if self._confirming_refusal("unprotected_sell_suppressed_confirmation", sym,
                                    {"qty": int(qty), "stop_price": stop, "why": why}, exposure=True):
            return False
        snap = {}
        try:
            if getattr(self, "market", None) is not None:
                snap = self.market.snapshot(sym) or {}
        except Exception:
            snap = {}
        if not sym:
            # EA-8: this used to post {"symbol": None}. A protective sell that cannot name its symbol
            # is not protection, and the broker's 422 for it looks like a refusal of the stop.
            self.log("system.jsonl", {"event": "unprotected_without_symbol", "account": self.name,
                                      "qty": int(qty), "stop_price": stop, "why": why, "alert": True})
            return False
        body = {"symbol": sym, "qty": str(int(qty)), "side": "sell", "type": "market",
                "time_in_force": self.cfg.get("time_in_force", "day"),
                "client_order_id": client_order_id("mu", sym)}
        code, resp = self._post_order(body)
        self.log("decisions.jsonl", {"kind": "stop_rejected_422", "account": self.name, "symbol": sym,
                                     "qty": int(qty), "stop_price": stop, "why": why,
                                     "bid": snap.get("bid"), "ask": snap.get("ask"), "last": snap.get("last"),
                                     "sell_http": code, "sell_order_id": (resp or {}).get("id"),
                                     "rule": "a stop Alpaca refuses leaves the position unprotected, so it is "
                                             "sold at once by the engine and every case is logged with its prices",
                                     "at": stamp(self.clock())})
        return code in (200, 201)

    # ---------------------------------------------------------------- cancels and exits
    def _mark_cancelled(self, order_id):
        """Remember a leg id this engine cancelled itself, so a later terminal read is not a mystery."""
        if not hasattr(self, "cancelled_leg_ids"):
            self.cancelled_leg_ids = set()
        if order_id:
            self.cancelled_leg_ids.add(order_id)

    def cancel(self, order_id, tries=8, delay=0.25):
        code, body = self.client.delete("/v2/orders/%s" % order_id)
        if code not in (200, 204):
            self.log("system.jsonl", {"event": "cancel_failed", "account": self.name, "order_id": order_id,
                                      "http": code, "resp": str(body)[:200]})
            return None
        for _ in range(tries):
            o, c = self.read_order(order_id)
            if o and o.get("status") in TERMINAL:
                self.log("system.jsonl", {"event": "cancel_confirmed", "account": self.name,
                                          "order_id": order_id, "status": o.get("status"),
                                          "filled_qty": o.get("filled_qty")})
                return o
            self.sleep(delay)
        o, c = self.read_order(order_id)
        self.log("system.jsonl", {"event": "cancel_unconfirmed", "account": self.name,
                                  "order_id": order_id, "status": (o or {}).get("status")})
        return None

    def cancel_exit_legs(self, sym, keep_halves=()):
        """Cancel every broker leg that can close this symbol, and confirm each is terminal.

        GR-6. A leg that filled while it was being cancelled is recorded through `_leg_filled`, and
        its quantity comes back in `filled_qty` so the caller sells only what is still held. A leg
        the broker has not confirmed terminal comes back in `unconfirmed`, and the caller must not
        sell: the shares are still held for it.
        """
        out = {"cancelled": [], "filled": [], "unconfirmed": [], "dropped": [], "filled_qty": 0.0}
        # F1 (SPEC v09 §7.14): `keep_halves` names B's halves whose own protection is live; a
        # re-protect of the other half leaves their legs alone
        keep = set(keep_halves or ())
        for rec in [r for r in self.exit_legs if r.get("symbol") == sym
                    and not (keep and r.get("half") in keep)]:
            o, code, read_code = self.cancel_leg(rec["leg_id"], sym)
            if code in (200, 204):
                self._mark_cancelled(rec["leg_id"])
            if o is None and read_code != 404:
                # a read that failed is not evidence that the leg is gone. It stays watched, and the
                # caller must not sell: the shares may still be held for a live order. This used to
                # drop the leg, sell the whole position, have the sell refused, and leave nothing that
                # would ever try to cancel that leg again before the close.
                out["unconfirmed"].append(rec["leg_id"])
                continue
            status = str((o or {}).get("status") or "").lower()
            if status == "":
                # 404: the broker has no such leg any more: nothing holds the shares, so it is dropped
                self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != rec["leg_id"]]
                out["dropped"].append(rec["leg_id"])
                continue
            if status == "filled":
                self._leg_filled(rec, o)
                out["filled"].append(rec["leg_id"])
                out["filled_qty"] += float((o or {}).get("filled_qty") or rec.get("qty") or 0)
                continue
            if status in TERMINAL:
                self.exit_legs = [r for r in self.exit_legs if r.get("leg_id") != rec["leg_id"]]
                out["cancelled"].append(rec["leg_id"])
            else:
                out["unconfirmed"].append(rec["leg_id"])
        if out["cancelled"] or out["filled"] or out["unconfirmed"] or out["dropped"]:
            self.log("decisions.jsonl", {"kind": "exit_legs_cancelled", "account": self.name,
                                         "symbol": sym, "cancelled": out["cancelled"],
                                         "filled_while_cancelling": out["filled"],
                                         "filled_qty": out["filled_qty"],
                                         "unconfirmed": out["unconfirmed"],
                                         "dropped_unknown": out["dropped"],
                                         "at": stamp(self.clock())})
        return out

    def cancel_leg(self, leg_id, sym=None, tries=None, delay=None):
        """One DELETE and a bounded run of reads for a leg. Returns (order_or_None, http, read_http).

        GR-6's deadline, and it is a live-path fix, not a test fix: `cancel()` polls eight times at a
        quarter of a second waiting for a confirmation, which is right for an entry that must be gone
        before the position is sold and wrong for a leg. Against a broker that answers slowly for a
        leg it has forgotten, that made every exit cost two seconds a leg - and the 15:50 flatten is
        the one path that exists to close the position before the close. A flatten that takes minutes
        is the same outcome as a flatten that fails.

        So: one DELETE, then at most `tries` reads `delay` seconds apart. A DELETE the broker accepts
        is taken as the cancellation, and the reads are there to catch the leg that filled instead -
        and to give an asynchronous cancel the moment it needs to appear. FL-1: a single read used to
        be the answer, so a leg the broker had accepted the cancel for but not yet retired came back
        live, `cancel_exit_legs` called it unconfirmed, and the flatten refused to sell a position it
        could have sold. The cap is what keeps this a poll and not a wait. A DELETE it refuses is
        followed by a single read, to tell a fill from a leg the broker does not know: no further read
        can change a refused cancel.
        """
        tries = LEG_CANCEL_READS if tries is None else max(1, int(tries))
        delay = LEG_CANCEL_READ_DELAY if delay is None else float(delay)
        code, _body = self.client.delete("/v2/orders/%s" % leg_id)
        accepted = code in (200, 204)
        o, read_code, error = None, None, None
        for attempt in range(tries):
            if attempt:
                self.sleep(delay)
            error = None
            try:
                o, read_code = self.read_order(leg_id)
            except Exception as e:
                # a read that raises is a read that failed: the leg's state is unknown, not absent
                o, read_code, error = None, None, e
            if o is not None:
                status = str(o.get("status") or "").lower()
                if status == "filled" or status in TERMINAL:
                    return o, code, read_code          # the broker answered: filled, or terminal
                if not accepted:
                    return o, code, read_code          # a refused DELETE: the leg is live
                continue                               # accepted, not retired yet: read again
            if read_code == 404:
                self.log("system.jsonl", {"event": "exit_leg_unknown", "account": self.name,
                                          "symbol": sym, "order_id": leg_id, "delete_http": code,
                                          "read_http": read_code,
                                          "action": "dropped: the broker has no such leg, so it holds "
                                                    "no shares",
                                          "at": stamp(self.clock())})
                return None, code, 404
            if not accepted:
                return None, code, read_code
            # a failed read is not evidence that the leg is gone: read again, inside the cap
        if o is None:
            self.log("system.jsonl", {"event": "exit_leg_unreadable", "account": self.name,
                                      "symbol": sym, "order_id": leg_id, "delete_http": code,
                                      "read_http": read_code, "reads": tries,
                                      "error": (str(error)[:200] if error else None),
                                      "action": "kept watched: every read inside the budget failed, so "
                                                "whether the leg is live is unknown and the exit does not "
                                                "proceed on it",
                                      "at": stamp(self.clock())})
            return None, code, read_code
        self.log("system.jsonl", {"event": "exit_leg_unconfirmed", "account": self.name,
                                  "symbol": sym, "order_id": leg_id, "delete_http": code,
                                  "read_http": read_code, "reads": tries,
                                  "status": str(o.get("status") or "").lower(),
                                  "action": "kept watched: the broker accepted the cancel and had not "
                                            "retired the leg inside the read budget",
                                  "at": stamp(self.clock())})
        return o, code, read_code

    def end_of_cycle(self):
        """Buys sent in an earlier cycle that are still working. The caller cancels them.

        An entry rests for its ten-second window, not longer: the watcher (monday/entrywatch.py)
        cancels it at the deadline, and this is the second net for the case where the watcher did
        not. It is asked at the start of the next cycle, after `cycle` has moved on, so what it
        returns is what survived the boundary; asked inside the cycle that sent them it could only
        ever name orders that are still inside their own window.
        """
        return [p["order_id"] for p in self.pending
                if (p.get("side") or "").lower() == "buy"
                and p.get("cycle") != getattr(self, "cycle", None)]

    def cancel_all(self, why, only=None):
        """Cancel every working order, or only the ids in `only`, and wait for the broker's answer.

        Every order is cancelled before anything is closed. `only` is the cycle boundary: the buys an
        earlier cycle left working, cancelled through the same path so a fill the broker already
        recorded is recorded here rather than cancelled out from under it.
        """
        keep = None if only is None else set(only)
        left = []
        snapshot = list(self.pending)
        before = len(self.pending)
        # A2B-23: what the broker CONFIRMED, not what was asked for. The summary used to report
        # `0 if only is None else len(only)`, so cancelling every working order with no selection
        # logged zero cancelled, and a selection logged the ids requested whether or not the broker
        # accepted the cancel. The row is the only record of the cycle boundary.
        canceled = 0
        filled = 0
        for p in snapshot:
            if keep is not None and p["order_id"] not in keep:
                left.append(p)
                continue
            o = None
            for _ in range(2):
                o = self.cancel(p["order_id"])
                if o is not None:
                    break
            if o is None:
                # a cancel is refused when the order is already terminal, and a filled order is a
                # trade, not a cancellation: read it and record it rather than leave it working
                o2, _code = self.read_order(p["order_id"])
                if o2 is not None and str(o2.get("status") or "").lower() == "filled":
                    self._record_fill(p, o2)
                    continue
                left.append(p)
            elif o.get("status") == "filled":
                self._record_fill(p, o)
                filled += 1
            else:
                if (p.get("side") or "").lower() == "buy":
                    settled = self._settle_partial(p, o)
                    if settled is not None and (o.get("status") or "") in ("canceled", "rejected", "expired") \
                            and float(o.get("filled_qty") or 0) < 1:
                        # reconcile records the miss when it reads a dead buy; a buy cancelled here has
                        # not been through reconcile yet, so record it here or the measurement is lost
                        self._measure_fill(p, o, filled=False, reason="unfilled_" + o["status"])
                if str(o.get("status") or "").lower() in ("canceled", "cancelled", "rejected", "expired"):
                    canceled += 1
        left.extend([p for p in self.pending if p not in snapshot])   # a settle's OCO is kept
        self.pending = left
        self.log("decisions.jsonl", {"kind": "cancel_all", "account": self.name, "why": why,
                                     "pending_before": before,
                                     "canceled": canceled, "filled": filled,
                                     "requested": None if keep is None else len(keep),
                                     "still_pending": len(left)})
        return left

    def _free_to_sell(self, sym):
        """The shares the broker says can be sold now: its position less what its own orders hold.

        `qty_available` is the broker's answer, not the engine's arithmetic, and it is the number that
        makes a sell safe while a leg's state is unknown: the broker refuses a sell of shares a live
        order holds. Absent or unreadable, the answer is zero, not the position: the whole quantity is
        exactly the number that would be wrong if a leg is still holding the shares, and it is the
        only branch where the ENGINE, rather than the broker, could create the oversell. With no
        measured free quantity the flatten blocks and escalates, which is the same branch as free < 1.

        F2 (SPEC v09 §7.11 FL-2): "the shares the broker says are free" is the broker's answer NOW,
        after the cancels, not the positions read from the top of the cycle. That read was taken
        while every leg still held the shares, so it said 0 free and the flatten sold nothing though
        the broker had released all but the stuck leg's shares. The positions are read again here,
        and a read that fails is no measurement: the answer is zero.
        """
        self.refresh()
        if not self.positions_ok:
            return 0.0
        pos = (self.held() or {}).get(sym) or {}
        try:
            qty = float(pos.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        try:
            avail = float(pos.get("qty_available"))
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(avail, qty))

    def _settle_holds(self, sym, budget=None, delay=None):
        """FC-1: cancel every live sell order the broker lists for `sym`, by its group, until the
        shares are free or the budget runs out. Returns {"free", "held", "live", "rounds"}.

        The CMI defect, 17 Dec 2026 15:50:58 ET: the flatten cancelled an OCO, one leg (the stop) came
        back unconfirmed, the broker kept all 23 shares held for it, `qty_available` read 0, and the
        flatten sent no sell; the position was held overnight. On 18 Dec the same OCO refused a DELETE
        of its stop leg with 422, because an OCO is cancelled as one group, through its parent.

        So this asks the broker, not the engine's memory, which sell orders are live for the symbol,
        cancels each group through its parent (and the order itself when the parent refuses, as a
        filled buy of a bracket does), and re-reads the orders and the position until nothing live
        holds the shares or `budget` seconds have passed. A leg that fills meanwhile shrinks the
        position, and the caller sells what the broker then says is held and free.
        """
        budget = FLATTEN_SETTLE_SECONDS if budget is None else float(budget)
        delay = FLATTEN_SETTLE_DELAY if delay is None else max(0.01, float(delay))
        deleted, live_ids, rounds, waited = set(), [], 0, 0.0
        free, held = 0.0, 0.0
        while True:
            rounds += 1
            ok, rows, _err = broker_open_orders(self.client)
            live = []
            if ok:
                live = [o for o in flatten_orders(rows)
                        if o.get("symbol") == sym and str(o.get("side") or "").lower() == "sell"
                        and str(o.get("status") or "").lower() in NON_TERMINAL]
            for o in live:
                oid_, root = o.get("id"), (o.get("parent_id") or o.get("id"))
                if root and root not in deleted:
                    deleted.add(root)
                    code, _b = self.client.delete("/v2/orders/%s" % root)
                    if code not in (200, 204) and oid_ and oid_ != root and oid_ not in deleted:
                        deleted.add(oid_)
                        self.client.delete("/v2/orders/%s" % oid_)
            free = self._free_to_sell(sym)
            pos = (self.held() or {}).get(sym) or {}
            try:
                held = float(pos.get("qty") or 0)
            except (TypeError, ValueError):
                held = 0.0
            live_ids = [o.get("id") for o in live]
            if ok and held <= 0:
                break
            if ok and self.positions_ok and free >= held:
                break
            if waited >= budget:
                break
            self.sleep(delay)
            waited += delay
        rec = {"kind": "flatten_settled", "account": self.name, "symbol": sym, "rounds": rounds,
               "waited_s": round(waited, 2), "cancelled_groups": sorted(x for x in deleted if x),
               "live_at_last_read": live_ids, "free_to_sell": free, "held": held,
               "at": stamp(self.clock()),
               "rule": "the flatten cancels every live sell order of the symbol by its group and waits "
                       "for the broker to free the shares before it sells (FC-1)"}
        self.log("decisions.jsonl", rec)
        return {"free": free, "held": held, "live": live_ids, "rounds": rounds}

    def _mark_flatten_blocked(self, sym, legs, free):
        """Remember that the flatten tried this symbol and could not free it, with the reason."""
        rec = {"symbol": sym, "legs": list(legs or []), "free_to_sell": free,
               "at": stamp(self.clock())}
        self.__dict__.setdefault("flatten_blocked", {})[sym] = rec
        return rec

    def exit_position(self, sym, reason, rule, qty=None, force=False):
        """An exit the engine decides: cancel this symbol's working orders and legs, then sell what is held.

        GR-6: the stop and target of a FILLED position are live orders at the broker, not entries in
        `pending`, and they hold the shares. Cancelling only `pending` and then selling the whole
        quantity got the sell refused ("insufficient qty available"), so the 15:50 flatten and the
        daily stop failed on every filled position; the legs are day orders and expired at the close,
        which is how a position could be carried overnight with no stop. If a leg filled while it was
        being cancelled that fill is a trade and is recorded as one, and only the shares still held
        are sold.
        """
        # EA-14: an unconfirmed cancel is not a cancelled order. This used to drop the buy from
        # `pending` whether or not the broker had answered, and sell the position anyway - a sell
        # while a buy may still fill is how a position goes short. `cancel_exit_legs` already blocks
        # the sell on an unconfirmed leg; the same rule applies to the working orders.
        unconfirmed = []
        for p in [x for x in self.pending if x.get("symbol") == sym]:
            o = self.cancel(p["order_id"])
            if o is None:
                o, _code = self.read_order(p["order_id"])     # a refused cancel: terminal already
            if o is None:
                unconfirmed.append(p["order_id"])
                continue
            if o.get("status") == "filled":
                self._record_fill(p, o)
            elif str(o.get("status") or "").lower() in NON_TERMINAL:
                # the cancel was refused and the broker still lists the order as WORKING: it can fill
                # after the sell. Treating a readable "accepted" as handled is how a live buy is sold
                # around with a clean record - the absence of a warning that means nothing was wrong.
                unconfirmed.append(p["order_id"])
                continue
            # the bracket's own legs are separate orders at the broker: cancel them too, or a stop
            # can fire after the engine has already sold the position
            for leg in p.get("legs") or []:
                if leg and leg != p.get("order_id"):
                    lo = self.cancel(leg)
                    if lo is None:
                        lo, _lc = self.read_order(leg)
                    if lo is None:
                        unconfirmed.append(leg)
            self.pending = [x for x in self.pending if x.get("order_id") != p["order_id"]]
        if unconfirmed:
            # EA-14, the other side of the deadline. "Never sell around a buy that may still fill" is
            # right during the session and wrong at the flatten: `run_session` attempts the flatten
            # ONCE, so blocking there means one broker hiccup leaves the position held overnight with
            # no stop. After the deadline the sell goes out, and the record says it went out around an
            # order that might still have filled.
            if not force:
                self.log("decisions.jsonl", {"kind": "exit_blocked_by_unconfirmed_orders",
                                             "account": self.name, "symbol": sym, "rule": rule,
                                             "reason": reason, "orders_unconfirmed": unconfirmed,
                                             "action": "no sell sent: a buy that may still fill cannot "
                                                       "be sold around",
                                             "at": stamp(self.clock())})
                return None
            self.log("decisions.jsonl", {"kind": "forced_flatten_over_unconfirmed",
                                         "account": self.name, "symbol": sym, "rule": rule,
                                         "reason": reason, "orders_unconfirmed": unconfirmed,
                                         "action": "the flatten deadline passed, so the sell goes out "
                                                   "around orders the broker never confirmed: an "
                                                   "unprotected position overnight is the worse risk",
                                         "at": stamp(self.clock())})
        legs = self.cancel_exit_legs(sym)
        sell_qty = None
        if legs["unconfirmed"]:
            # the shares are still held for a live leg: a market sell of the whole position would be
            # refused, and a sell that did go through would leave a live sell-stop on a flat position
            if not force:
                self.log("decisions.jsonl", {"kind": "exit_blocked_by_live_legs", "account": self.name,
                                             "symbol": sym, "rule": rule, "reason": reason,
                                             "legs_unconfirmed": legs["unconfirmed"],
                                             "action": "no sell sent; the legs are cancelled and confirmed first",
                                             "at": stamp(self.clock())})
                return None
            # FL-2: at the flatten that same answer cannot be the end of it. `run_session` attempts the
            # flatten once, so "the broker did not confirm the cancel" left the position held into the
            # close - and the next cycle's re-protect posted a fresh leg, so a retry got no closer.
            # What is safe to sell is the shares the broker itself says are free: a sell of shares a
            # live leg holds is refused at the broker, and a sell of the rest cannot leave a live stop
            # on a flat position. So the free quantity goes out, and what cannot go out is escalated.
            free = self._free_to_sell(sym)
            held_qty = float((self.held().get(sym) or {}).get("qty") or 0)
            if free < held_qty:
                # FC-1: the legs that would not confirm are cancelled again by their group and the
                # broker is read until it frees the shares; only then is "free" the answer
                settled = self._settle_holds(sym)
                free, held_qty = settled["free"], settled["held"]
                if held_qty < 1:
                    return None                      # a leg filled meanwhile: nothing is left to sell
            if free < 1:
                self.log("decisions.jsonl", {"kind": "exit_blocked_by_live_legs", "account": self.name,
                                             "symbol": sym, "rule": rule, "reason": reason,
                                             "legs_unconfirmed": legs["unconfirmed"],
                                             "free_to_sell": free, "held": held_qty, "alert": True,
                                             "action": "the flatten could not free the shares: no sell sent, "
                                                       "and the confirmation must fail on this position",
                                             "at": stamp(self.clock())})
                self._mark_flatten_blocked(sym, legs["unconfirmed"], free)
                return None
            self.log("decisions.jsonl", {"kind": "exit_sold_available_under_live_legs",
                                         "account": self.name, "symbol": sym, "rule": rule,
                                         "reason": reason, "legs_unconfirmed": legs["unconfirmed"],
                                         "free_to_sell": free, "held": held_qty, "alert": True,
                                         "action": "the flatten sells the shares the broker says are free, and "
                                                   "records the legs it could not confirm",
                                         "at": stamp(self.clock())})
            if free < held_qty:
                self._mark_flatten_blocked(sym, legs["unconfirmed"], free)
            sell_qty = free
        held = self.held().get(sym)
        if not held:
            return None
        held_qty = float(held.get("qty") or 0)
        if sell_qty is not None:
            q = sell_qty
        else:
            q = float(qty if qty is not None else held.get("qty") or 0) - legs["filled_qty"]
        if q < 1:
            return None
        # His rule 3, 2026-12-12: the daily stop and the 15:50 flatten sell at market immediately,
        # with no waiting at all. They are protection tools, like the stop. If the quote is bad the
        # exit is still taken and classified quote_defect.
        # S1 (SPEC v10 §7.12): the quote is defective when it is missing, crossed, older than the
        # limit or wider than 0.30%. `spread_wide` used to be let through as a valid quote, so a
        # flatten or a daily stop into a wide market recorded no defect. These exits never wait; the
        # defect is recorded, not waited on. A market that answers nothing is a missing quote; an
        # account with no market object has no evidence either way and records none.
        qd, qd_why = False, None
        has_market = getattr(self, "market", None) is not None
        try:
            snap = self.market.snapshot(sym) if has_market else {}
        except Exception:
            snap = {}
        if snap:
            from . import signals as _sig
            ok, _sp, why = _sig.quote_check(snap, self.cfg, self.clock())
            qd, qd_why = (not ok), why
        elif has_market:
            qd, qd_why = True, "no_quote"
        snap = snap or {}
        self.log("decisions.jsonl", {"kind": "exit", "account": self.name, "symbol": sym, "qty": q,
                                     "rule": rule, "reason": reason,
                                     "quote_defect": qd, "quote_reason": qd_why,
                                     "waited": False})
        if qd:
            # v06 §7: the refused quote is logged in quotes.jsonl, and the exit is marked against the
            # last trade. The sell is posted anyway: these are the exits that never wait.
            self.log("quotes.jsonl", {"account": self.name, "symbol": sym, "bid": snap.get("bid"),
                                      "ask": snap.get("ask"), "last": snap.get("last"),
                                      "reason": qd_why, "exit_rule": rule,
                                      "action": "refused quote on an engine exit: the exit is taken at "
                                                "market, marked against the last trade, and classified "
                                                "quote defect"})
        body = {"symbol": sym, "qty": str(int(q)), "side": "sell", "type": "market",
                "time_in_force": "day", "extended_hours": False,
                "client_order_id": client_order_id("mx-%s" % self.name.lower(), sym)}
        code, resp = self._post_order(body)
        if code not in (200, 201):
            self.log("fills.jsonl", {"account": self.name, "symbol": sym, "side": "sell",
                                     "error": resp, "status": "rejected"})
            if force:
                # FL-2, the other half: the broker refused the flatten's own sell, so the position is
                # still held. That is not a sell that quietly did not happen; it is the confirmation's
                # problem, and it is recorded where an operator and the backstop look.
                self.log("decisions.jsonl", {"kind": "flatten_sell_refused", "account": self.name,
                                             "symbol": sym, "qty": int(q), "http": code,
                                             "resp": str(resp)[:200],
                                             "legs_unconfirmed": legs["unconfirmed"], "alert": True,
                                             "at": stamp(self.clock()),
                                             "rule": "the flatten's market sell was refused, so the position "
                                                     "is still held: the legs that may be holding it are "
                                                     "named and the confirmation fails on this account"})
                self._mark_flatten_blocked(sym, legs["unconfirmed"], 0.0)
            return None
        o = self.await_fill(resp.get("id"))
        fill = float(o.get("filled_avg_price") or 0)
        qf = float(o.get("filled_qty") or 0)
        if sell_qty is not None and qf > 0:
            # FL-2's assumption, checked instead of trusted: the sell was sized on the broker's own
            # `qty_available`, and a broker that does not hold shares back for a live leg will let it
            # through. The signature of that is a short position, so it is read rather than assumed -
            # one positions read, on the only path that sells under an unconfirmed leg.
            self.refresh()
            left = float((self.held().get(sym) or {}).get("qty") or 0)
            if left < 0:
                self.log("decisions.jsonl", {"kind": "flatten_oversold", "account": self.name,
                                             "symbol": sym, "held": held_qty, "sold": qf,
                                             "position_now": left, "order_id": resp.get("id"),
                                             "legs_unconfirmed": legs["unconfirmed"], "alert": True,
                                             "at": stamp(self.clock()),
                                             "rule": "the flatten sold more than the position: the broker "
                                                     "accepted a sell of shares a live leg was holding, so "
                                                     "the account is short and a human has to settle it"})
                self._mark_flatten_blocked(sym, legs["unconfirmed"], qf)
        self.log("fills.jsonl", {"account": self.name, "order_id": resp.get("id"), "symbol": sym,
                                 "side": "sell", "qty": qf, "planned_qty": int(q), "fill": fill,
                                 "rule": rule, "status": o.get("status")})
        if o.get("status") == "filled":
            e = self.entries.get(sym) or {}
            entry = float(e.get("entry") or held.get("avg_entry_price") or 0)
            pnl = (fill - entry) * qf if entry else 0.0
            self.realized += pnl
            self.closed.append({"symbol": sym, "qty": qf, "entry": entry, "exit": fill,
                                "pnl": round(pnl, 2), "rule": rule, "reason": reason,
                                "readiness_check": self._is_readiness(sym),
                                "quote_defect": qd, "quote_reason": qd_why,
                                "ts_et": stamp(self.clock())})
            if self._is_readiness(sym):
                self.realized_readiness = float(getattr(self, "realized_readiness", 0.0)) + pnl
                self.__dict__.get("_readiness_symbols", set()).discard(sym)
            self.entries.pop(sym, None)
            self._block_exit(sym, o)
            if rule == "stop":
                self.mark_stopped(sym)
        else:
            # L8: an exit that has not filled inside the wait is still a WORKING order at the broker.
            # It goes into pending so the next reconcile completes it. Before this it was dropped:
            # no pending record, no retry, and the cooldown and the stop ban never set because both
            # sat inside the filled branch - so the next cycle sold the same shares again.
            self.pending.append({"order_id": resp.get("id"), "symbol": sym, "side": "sell",
                                 "qty": qf or q, "rule": rule, "reason": reason,
                                 "quote_defect": qd, "quote_reason": qd_why,
                                 "cycle": getattr(self, "cycle", None)})
        return {"order_id": resp.get("id"), "fill": fill, "qty": qf, "status": o.get("status")}

    def await_fill(self, order_id, tries=6, delay=0.5):
        o = None
        for _ in range(tries):
            o, code = self.read_order(order_id)
            if o and o.get("status") in ("filled", "canceled", "rejected", "expired"):
                return o
            self.sleep(delay)
        return o or {}

    def mark_stopped(self, sym):
        if sym not in self.stopped:
            self.stopped.append(sym)

    # ---------------------------------------------------------------- risk
    def daily_stop_pct(self):
        """The stop as a percent of the session's opening equity, and the only source for it.

        SPEC v06 §7 says "$98,000 per account", which is 2% below a 100,000 start; his own brief of
        10 Dec says "2% below starting capital". They are one rule, and the percent is the rule.
        A fixed level key is not read here and is not read anywhere: a fallback that means something
        different on a compounded account is exactly how the two drift apart.
        """
        pct = (self.cfg.get("session") or {}).get("daily_stop_pct", self.cfg.get("daily_stop_pct"))
        if pct is None:
            raise ValueError("session.daily_stop_pct is not set: the daily stop is 2% below the "
                             "session's opening equity and there is no other source for it")
        return float(pct)

    def set_opening_equity(self, equity=None):
        """Fix the day's stop at 2% below the opening equity (his answer, 12 Dec).

        The accounts compound: position size is a percentage of current equity, so a fixed floor stops
        being a two-per-cent stop as equity grows. The level is computed once at the open, kept in
        config terms, and logged; a replay day that starts at 100,000 therefore still stops at 98,000.
        """
        self.opening_equity = float(equity if equity is not None else self.equity)
        pct = self.daily_stop_pct()
        self.daily_stop_level = round(self.opening_equity * (1 - pct / 100.0), 2)
        self.log("decisions.jsonl", {"kind": "daily_stop_set", "account": self.name,
                                     "opening_equity": round(self.opening_equity, 2),
                                     "pct": pct, "level": self.daily_stop_level,
                                     "source": "2% below the opening equity, computed at the open"})
        return self.daily_stop_level

    def stop_level(self):
        """The day's floor. Fixed at the open; if the open was never recorded, fixed at first use."""
        if getattr(self, "daily_stop_level", None) is not None:
            return float(self.daily_stop_level)
        return float(self.set_opening_equity())

    def daily_stop_hit(self):
        return self.equity <= self.stop_level()

    def daily_stop(self):
        """This account only. The other account carries on.

        A2B-22: the halt is set first, because no entry may be taken while a liquidation is in flight -
        but it used to be the ONLY record that the stop had run, so a liquidation that did not
        complete (a refused sell, an unconfirmed leg, a failed read) left the account halted with the
        position still held, and every later call returned on its first line: `if self.halted`. The
        flag that blocks the retry was set before the attempt that can fail.

        `stop_liquidation_pending` is what says the stop is not finished. While it is set, this method
        keeps liquidating even though the account is halted, and it is cleared only when nothing is
        held. The state carries it, so a restart mid-liquidation picks the work up instead of
        believing the day's stop is done.
        """
        pending = bool(getattr(self, "stop_liquidation_pending", False))
        if self.halted and not pending:
            return False
        if not self.halted and not self.daily_stop_hit():
            return False
        first = not self.halted
        self.halted = True
        self.stop_liquidation_pending = True
        if first:
            self.log("decisions.jsonl", {"kind": "daily_stop", "account": self.name,
                                         "equity": self.equity, "level": self.stop_level(),
                                         "action": "cancel working orders, liquidate, no entries for the rest of the day"})
        self.cancel_all("daily_stop")
        self.refresh()
        for sym in list(self.held()):
            self.exit_position(sym, "daily stop hit", "daily_stop")
        self.refresh()
        left = self.held()
        if left:
            self.log("decisions.jsonl", {"kind": "daily_stop_incomplete", "account": self.name,
                                         "held": {s: p.get("qty") for s, p in left.items()},
                                         "alert": True,
                                         "action": "the account stays halted and this liquidation is retried on "
                                                   "the next cycle until nothing is held"})
            return True
        self.stop_liquidation_pending = False
        return True

    def flatten_all(self, reason="flat_by_1550"):
        self.cancel_all(reason)
        self.refresh()
        out = []
        for sym in list(self.held()):
            out.append(self.exit_position(sym, "flat before the close", "time",
                                          qty=self.held()[sym].get("qty"), force=True))
        self.refresh()
        # a symbol the flatten did fail on and has since closed is not still blocked: the map is what
        # `_reprotect` reads, and a stale entry would keep a live position unprotected
        for sym in list(getattr(self, "flatten_blocked", None) or {}):
            if sym not in (self.held() or {}):
                self.flatten_blocked.pop(sym, None)
        return out

    def state(self):
        return {"account": self.name, "equity": round(self.equity, 2), "cash": round(self.cash, 2),
                # EA-16: the readiness check's own trade is not the strategy's P&L
                "realized": round(self.realized - float(getattr(self, "realized_readiness", 0.0)), 2),
                "realized_readiness_check": round(float(getattr(self, "realized_readiness", 0.0)), 2), "halted": self.halted,
                # A2B-22: a halted account whose liquidation has not finished must be retried, not believed done
                "stop_liquidation_pending": bool(getattr(self, "stop_liquidation_pending", False)),
                "positions": [{"symbol": p["symbol"], "qty": p.get("qty"),
                               "entry": p.get("avg_entry_price"), "stop": (self.entries.get(p["symbol"]) or {}).get("stop"),
                               "target": (self.entries.get(p["symbol"]) or {}).get("target")}
                              for p in self.positions],
                "pending": len(self.pending), "closed": self.closed[-20:],
                "divergences": self.divergences[-20:]}
