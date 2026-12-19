"""Fakes for the Monday engine: a paper account, a data client, and a scripted market.

No key, no socket and no Alpaca call is involved. The account behaves the way the broker does for
the endpoints the engine uses: bracket/OTO/OCO orders with legs, order reads, cancels, stop-price
replacement, positions and cash. Every behaviour the engine depends on is therefore exercised
before the subscription exists.
"""
import itertools
import json
import os
from datetime import datetime, timedelta, timezone

EST = timezone(timedelta(hours=-5))
_ids = itertools.count(1)


def oid(prefix="o"):
    return "%s-%04d" % (prefix, next(_ids))


def clear_day(home, day):
    """Write the session's readiness marker, as `tools/paper_account_check.py` does on a pass.

    The entry path now refuses an entry unless today's paper-account check passed, and a test that
    places a legitimate entry has to say that the day is cleared. Absence is the refusal, so this is
    the only way a fixture may open the gate - there is no switch that bypasses it.
    """
    doc = {"date": str(day), "pass": True, "tree_hash": "", "account_id": "PA35T23XZ",
           "checked_at": "%sT09:30:41-05:00" % day}
    with open(os.path.join(home, "paper_check_%s.json" % str(day)), "w") as f:
        json.dump(doc, f)
    return doc


class FakeAccountClient:
    key_id = "fake-key"                     # what the stream asks the first account for (no real key)
    secret = "fake-secret"

    def __init__(self, name="A", equity=100000.0, cash=100000.0, prices=None, assets=None,
                 daily_bars=None, fill_mode="immediate", fail=()):
        self.name = name
        self.account = {"equity": str(equity), "cash": str(cash), "buying_power": str(cash * 2)}
        self.positions = []
        self.orders = {}
        self.prices = prices or {}          # symbol -> (bid, ask)
        self.assets = assets                # symbol -> asset dict, or None for "unknown"
        self.daily_bars = daily_bars or {}  # symbol -> [daily bar]
        # NOT `minute_bars`: a test fake in this tree already defines that as a method, and an
        # attribute of the same name shadows it for every subclass.
        self.intraday_bars = {}             # symbol -> [intraday bar], what the REST bars read serves
        self.bars_page_fail = False         # a failing /v2/stocks/bars page, for the strict test
        self.snapshots = {}                 # symbol -> (bid, ask, exchange ts) for /snapshot
        self.fill_mode = fill_mode
        # GR-6's lesson applied to reads: this fake was MORE FORGIVING than the broker. `/v2/account`
        # and `/v2/positions` answered 200 unconditionally, so "the read failed" was not expressible
        # in 42 test files and a close() that wrote `positions_left: 0` with every call at 500 passed
        # 964 tests. `fail={"account", "positions", "assets"}` makes the forgiveness deliberate.
        self.fail = set(fail or ())
        self.calls = []
        self.posted = []
        self.patched = []
        self.cancelled = []
        self.calendar = None                 # set to a list of {date, open, close} for the day's hours
        # GR-6: Alpaca holds the shares for every live sell order - a bracket's stop and target hold
        # the position they protect - so a market sell of the whole position is REFUSED while they
        # are live. This fake did not model that, which is why a flatten that left the legs live
        # passed every test and failed at the broker.
        self.holds = {}                      # parent order id -> {"symbol", "qty"}
        self.oco_response = None             # set to (code, body) to refuse every OCO (L6)
        # F4: answer `nested=true` the way Alpaca does, legs rolled up under their parent and the
        # parent listed whatever its status. A test that needs the old flat answer sets this False.
        self.nest_legs = True
        # F7: a POST that times out. Each entry is "accepted" (the broker took the order and the
        # answer was lost) or "lost" (nothing reached the broker); the next POSTs consume them in
        # order and answer (0, error), as AlpacaClient does on a timeout.
        self.post_timeouts = []

    # -- helpers
    def set_prices(self, prices):
        self.prices.update(prices)
        self._revalue()                  # a price move moves the account's equity, as at the broker

    def _position(self, sym):
        for p in self.positions:
            if p["symbol"] == sym:
                return p
        return None

    # -- shares held for live sell legs (GR-6)
    def _group(self, order):
        return (order or {}).get("parent_id") or (order or {}).get("id")

    def _group_live(self, gid):
        live = ("new", "accepted", "pending_new", "held", "partially_filled")
        return any(o.get("parent_id") == gid and o.get("status") in live for o in self.orders.values())

    def held_for_sell(self, sym):
        return sum(float(h["qty"]) for gid, h in self.holds.items()
                   if h["symbol"] == sym and self._group_live(gid))

    def available(self, sym):
        """What can be sold: the position less the shares a live leg is holding."""
        p = self._position(sym)
        qty = float(p["qty"]) if p else 0.0
        return max(0.0, qty - self.held_for_sell(sym))

    def live_legs(self, order_id):
        return [o for o in self.orders.values()
                if o.get("parent_id") == order_id and o.get("status") in ("new", "accepted", "held",
                                                                          "pending_new", "partially_filled")]

    def _hold(self, order, qty):
        if order.get("legs"):
            self.holds[order["id"]] = {"symbol": order["symbol"], "qty": float(qty)}

    def _release_group(self, order):
        gid = self._group(order)
        if not self._group_live(gid):
            self.holds.pop(gid, None)

    def _cancel_siblings(self, leg):
        for o in self.orders.values():
            if o.get("parent_id") == leg.get("parent_id") and o["id"] != leg["id"] \
                    and o.get("status") in ("new", "accepted", "held", "pending_new"):
                o["status"] = "canceled"      # a bracket is OCO: one fill kills the other leg

    def _fill_buy(self, order, px, qty):
        order["status"] = "filled"
        order["filled_qty"] = str(qty)
        order["filled_avg_price"] = str(px)
        self._hold(order, qty)               # the bracket's legs now hold the shares they protect
        self.account["cash"] = str(float(self.account["cash"]) - qty * px)
        p = self._position(order["symbol"])
        if p:
            tot = float(p["qty"]) + qty
            p["avg_entry_price"] = str((float(p["avg_entry_price"]) * float(p["qty"]) + qty * px) / tot)
            p["qty"] = str(tot)
        else:
            self.positions.append({"symbol": order["symbol"], "qty": str(qty),
                                   "avg_entry_price": str(px), "current_price": str(px),
                                   "market_value": str(qty * px), "unrealized_pl": "0",
                                   "unrealized_plpc": "0"})
        self._revalue()

    def _fill_sell(self, order, px, qty):
        order["status"] = "filled"
        order["filled_qty"] = str(qty)
        order["filled_avg_price"] = str(px)
        if order.get("parent_id"):
            self._cancel_siblings(order)
        self._release_group(order)
        self.account["cash"] = str(float(self.account["cash"]) + qty * px)
        p = self._position(order["symbol"])
        if p:
            left = float(p["qty"]) - qty
            if left <= 0:
                self.positions.remove(p)
            else:
                p["qty"] = str(left)
                p["market_value"] = str(left * px)
        self._revalue()

    def _revalue(self):
        total = float(self.account["cash"])
        for p in self.positions:
            px = (self.prices.get(p["symbol"]) or (0, 0))[0] or float(p["avg_entry_price"])
            p["current_price"] = str(px)
            p["market_value"] = str(float(p["qty"]) * px)
            p["unrealized_pl"] = str((px - float(p["avg_entry_price"])) * float(p["qty"]))
            total += float(p["qty"]) * px
        self.account["equity"] = str(round(total, 2))

    def _minutes_for(self, sym):
        got = list(self.intraday_bars.get(sym, []))
        if got or sym not in self.daily_bars:
            return got
        out = []
        for b in self.daily_bars.get(sym) or []:
            d = str(b.get("t") or "")[:10]
            if not d:
                continue
            row = dict(b)
            row["t"] = "%sT10:00:00-05:00" % d
            out.append(row)
        return out

    def _bar_days(self):
        days = set()
        for rows in list(self.daily_bars.values()) + list(self.intraday_bars.values()):
            for b in rows or []:
                try:
                    days.add(datetime.fromisoformat(str(b["t"]).replace("Z", "+00:00"))
                             .astimezone(EST).strftime("%Y-%m-%d"))
                except Exception:          # noqa: BLE001 - an unreadable stamp is no day
                    continue
        return days

    # -- the endpoints
    def get(self, path, params=None, data=False):
        params = params or {}
        self.calls.append((path, dict(params)))
        if data:
            if path.startswith("/v2/stocks/") and path.endswith("/snapshot"):
                sym = path.split("/")[3]
                q = self.snapshots.get(sym)
                if not q:
                    return 404, {"error": "no snapshot"}
                return 200, {"symbol": sym, "latestQuote": {"bp": q[0], "ap": q[1], "t": q[2]}}
            if path == "/v2/stocks/bars":
                syms = [s for s in str(params.get("symbols", "")).split(",") if s]
                if self.bars_page_fail:
                    # a page that fails mid-read: what `strict` exists to refuse
                    return 500, {"error": "bars page failed"}
                if str(params.get("timeframe") or "1Day") in ("1Min", "5Min"):
                    # intraday: the series the live tape would have carried before a restart. A test
                    # that describes a name's history only by daily bars gets each day as one regular-
                    # hours minute carrying that day's volume at its vwap (RK: the ranking reads the
                    # prior sessions' minutes, as the replay does, and a one-minute day traded the
                    # same value as the daily bar it stands for).
                    return 200, {"bars": {s: self._minutes_for(s) for s in syms},
                                 "next_page_token": None}
                return 200, {"bars": {s: self.daily_bars.get(s, []) for s in syms}, "next_page_token": None}
            return 404, {"error": "unknown data path"}
        if path == "/v2/account":
            if "account" in self.fail:
                return 500, {"error": "internal server error"}
            return 200, dict(self.account)
        if path == "/v2/positions":
            if "positions" in self.fail:
                return 500, {"error": "internal server error"}
            return 200, [dict(p) for p in self.positions]
        if path == "/v2/assets":
            if "assets" in self.fail:
                return 500, {"error": "internal server error"}
            syms = [s for s in str(params.get("symbols", "")).split(",") if s]
            if self.assets is None:
                return 200, [{"symbol": s, "tradable": True, "status": "active"} for s in syms]
            return 200, [dict(self.assets[s]) for s in syms if s in self.assets]
        if path == "/v2/calendar":
            cal = getattr(self, "calendar", None)
            if cal == "fail":
                return 500, {"error": "calendar unavailable"}
            if cal is None:
                # a normal session unless a test says otherwise. A window read (start before end) is
                # answered with the days the fake's history traded on: in a fake, a session is a day
                # with bars, which is what the replay's store calls a session too (RK).
                if params.get("start") and params.get("end") and params.get("start") != params.get("end"):
                    days = sorted({d for d in self._bar_days() if d <= str(params.get("end"))})
                    return 200, [{"date": d, "open": "09:30", "close": "16:00"} for d in days]
                return 200, [{"date": params.get("start"), "open": "09:30", "close": "16:00"}]
            return 200, [dict(r) for r in cal]
        if path == "/v2/orders":
            want = str(params.get("status") or "open").lower()
            if self.nest_legs and str(params.get("nested") or "").lower() == "true":
                # F4: `nested=true` is how Alpaca rolls a bracket up: the legs come back ONLY inside
                # the parent's `legs`, never as rows of their own, and `status=all` returns the parent
                # whatever its status - a filled buy whose stop and target are live is one row, a
                # filled buy. The flat answer below hid an adoption that read only the top level.
                out = []
                for o in self.orders.values():
                    if o.get("parent_id"):
                        continue
                    st = str(o.get("status") or "").lower()
                    if want == "open" and st not in ("new", "accepted", "pending_new", "partially_filled"):
                        continue
                    row = dict(o)
                    row["legs"] = [dict(l) for l in self.orders.values()
                                   if l.get("parent_id") == o.get("id")]
                    out.append(row)
                return 200, out
            # the list endpoint, with the difference the paper account showed: `status=open` does NOT
            # return held legs, `status=all` does. A fake that answered both the same way would hide
            # a confirmation that asks the wrong one.
            live = ("new", "accepted", "pending_new", "held", "partially_filled", "done_for_day")
            out = []
            for o in self.orders.values():
                st = str(o.get("status") or "").lower()
                if st not in live:
                    continue
                if want == "open" and st in ("held", "partially_filled"):
                    continue
                out.append(dict(o))
            return 200, out
        if path == "/v2/orders:by_client_order_id":
            coid = params.get("client_order_id")
            o = next((o for o in self.orders.values()
                      if coid and o.get("client_order_id") == coid), None)
            return (200, dict(o)) if o else (404, {"error": "order not found"})
        if path.startswith("/v2/orders/"):
            o = self.orders.get(path.rsplit("/", 1)[-1])
            return (200, dict(o)) if o else (404, {"error": "no such order"})
        return 404, {"error": "unknown path %s" % path}

    def post(self, path, body):
        assert path == "/v2/orders"
        if self.post_timeouts:
            mode = self.post_timeouts.pop(0)
            if mode == "lost":
                return 0, {"error": "timed out"}
            code, _o = self.post(path, body)
            return 0, {"error": "timed out", "placed_http": code}
        self.posted.append(dict(body))
        if body.get("order_class") == "oco" and self.oco_response is not None:
            return self.oco_response
        o = {"id": oid("ord"), "symbol": body["symbol"], "side": body["side"],
             "qty": body.get("qty"), "type": body.get("type"), "status": "accepted",
             "filled_qty": "0", "filled_avg_price": None, "limit_price": body.get("limit_price"),
             "client_order_id": body.get("client_order_id"), "order_class": body.get("order_class"),
             "legs": []}
        px = float(body.get("limit_price") or 0)
        qty = float(body.get("qty") or 0)
        if body.get("side") == "sell":
            avail = self.available(body["symbol"])
            if qty > avail + 1e-9:
                return 403, {"error": "insufficient qty available for order (requested: %s, "
                                      "available: %s)" % (body.get("qty"), avail)}
        if body.get("order_class") == "bracket":
            for leg_type, key in (("stop", "stop_loss"), ("limit", "take_profit")):
                leg = {"id": oid("leg"), "symbol": body["symbol"], "side": "sell", "type": leg_type,
                       "status": "accepted", "qty": body.get("qty"),
                       "stop_price": (body.get("stop_loss") or {}).get("stop_price"),
                       "limit_price": (body.get("take_profit") or {}).get("limit_price")}
                leg["parent_id"] = o["id"]
                o["legs"].append(leg)
                self.orders[leg["id"]] = leg
        if body.get("order_class") == "oto":
            leg = {"id": oid("leg"), "symbol": body["symbol"], "side": "sell", "type": "stop",
                   "status": "accepted", "qty": body.get("qty"),
                   "stop_price": (body.get("stop_loss") or {}).get("stop_price")}
            leg["parent_id"] = o["id"]
            o["legs"].append(leg)
            self.orders[leg["id"]] = leg
        if body.get("order_class") == "oco":
            for leg_type in ("stop", "limit"):
                leg = {"id": oid("leg"), "symbol": body["symbol"], "side": "sell", "type": leg_type,
                       "status": "accepted", "qty": body.get("qty"),
                       "stop_price": (body.get("stop_loss") or {}).get("stop_price"),
                       "limit_price": body.get("limit_price")}
                leg["parent_id"] = o["id"]
                o["legs"].append(leg)
                self.orders[leg["id"]] = leg
        self.orders[o["id"]] = o
        if body.get("side") == "buy" and self.fill_mode == "immediate" and body.get("type") == "limit":
            self._fill_buy(o, px, qty)
        if body.get("side") == "sell" and body.get("type") == "market":
            bid = (self.prices.get(body["symbol"]) or (px, px))[0] or px
            self._fill_sell(o, bid, qty)
        return 200, dict(o)

    def delete(self, path):
        order_id = path.rsplit("/", 1)[-1]
        self.cancelled.append(order_id)
        o = self.orders.get(order_id)
        if not o:
            return 404, {"error": "no such order"}
        # Alpaca refuses to cancel an order that is already terminal ("order is not cancelable").
        # The fake used to answer 200 for it, which is why `_settle_partial` could DELETE a parent
        # the watcher had already cancelled and still look healthy.
        if o.get("status") in ("filled", "canceled", "rejected", "expired"):
            return 422, {"error": "order is not cancelable", "status": o.get("status")}
        o["status"] = "canceled"
        self._release_group(o)
        return 200, dict(o)

    def patch(self, path, body):
        """A replace, the way Alpaca does it: a NEW order id, and the old order retired.

        This used to edit the order in place and return the same id, which is why nothing could see
        that the engine stopped watching the protection the moment a stop moved: every reader of the
        old id found a live-looking order that the broker had already retired.
        """
        order_id = path.rsplit("/", 1)[-1]
        self.patched.append((order_id, dict(body)))
        if getattr(self, "patch_fail_times", 0):
            self.patch_fail_times -= 1
            return 422, {"error": "order is not replaceable", "code": 42210000}
        if getattr(self, "patch_response", None):
            return self.patch_response
        o = self.orders.get(order_id)
        if not o:
            return 404, {"error": "no such order"}
        self._patch_seq = getattr(self, "_patch_seq", 0) + 1
        new_id = "repl-%s-%d" % (order_id, self._patch_seq)
        new = json.loads(json.dumps(o))
        new["id"] = new_id
        new["replaces"] = order_id
        for k in ("stop_price", "limit_price"):
            if k in body:
                new[k] = body[k]
        o["status"] = "replaced"
        o["replaced_by"] = new_id
        self.orders[new_id] = new
        # the legs of a bracket are separate orders: a replaced leg is one of them
        for parent in self.orders.values():
            for leg in parent.get("legs") or []:
                if leg.get("id") == order_id:
                    leg["status"] = "replaced"
                    leg["replaced_by"] = new_id
        return 200, dict(new)

    # -- test controls
    def fill_leg(self, order_id, leg_type, px):
        """Fill the leg that is actually protecting the position, following any replace chain.

        A replace retires the leg and returns a new id, so filling the retired one is filling an
        order the broker no longer has. Tests say "the stop fills" and mean the live stop.
        """
        o = self.orders[order_id]
        leg = next(l for l in o["legs"] if l["type"] == leg_type)
        seen = set()
        while leg.get("replaced_by") and leg["replaced_by"] not in seen:
            seen.add(leg["replaced_by"])
            nxt = self.orders.get(leg["replaced_by"])
            if not nxt:
                break
            leg = nxt
            for parent in self.orders.values():
                for cand in parent.get("legs") or []:
                    if cand.get("id") == leg.get("id"):
                        leg = cand
                        break
        leg["status"] = "filled"
        leg["filled_avg_price"] = str(px)
        self._fill_sell(leg, px, float(leg["qty"]))
        return leg

    def fill_partial(self, order_id, qty, px, kill_legs=False):
        """A broker-side partial fill: the shares exist, and the legs hold them unless killed.

        `kill_legs` is the state GR-8 asks about - a partly filled parent that was cancelled and
        whose bracket legs the broker did NOT keep.
        """
        o = self.orders[order_id]
        o["status"] = "partially_filled"
        o["filled_qty"] = str(qty)
        o["filled_avg_price"] = str(px)
        p = self._position(o["symbol"])
        if p:
            tot = float(p["qty"]) + float(qty)
            p["avg_entry_price"] = str((float(p["avg_entry_price"]) * float(p["qty"]) + float(qty) * float(px)) / tot)
            p["qty"] = str(tot)
        else:
            self.positions.append({"symbol": o["symbol"], "qty": str(qty), "avg_entry_price": str(px),
                                   "current_price": str(px), "market_value": str(float(qty) * float(px)),
                                   "unrealized_pl": "0", "unrealized_plpc": "0"})
        self._revalue()
        self._hold(o, qty)
        if kill_legs:
            for leg in o.get("legs") or []:
                self.orders[leg["id"]]["status"] = "canceled"
            self.holds.pop(o["id"], None)
        return o

    def fill_rest(self, order_id, qty, px):
        o = self.orders[order_id]
        o["status"] = "filled"
        o["filled_qty"] = str(qty)
        o["filled_avg_price"] = str(px)
        o.setdefault("filled_at", "2026-12-14T15:00:05Z")   # the broker stamps fills in UTC
        return o


def day_bar(day, close, volume):
    return {"t": "%sT20:00:00Z" % day, "o": close, "h": close, "l": close, "c": close, "v": volume,
            "vw": close}


def minute_bar(day, hhmm, o, h, l, c, v):
    return {"t": "%sT%s:00-05:00" % (day, hhmm), "o": o, "h": h, "l": l, "c": c, "v": v,
            "vw": (o + h + l + c) / 4}


def rising_bars(day, start="09:30", n=30, px=100.0, step=0.05, vol=1000, last_vol=3000):
    out = []
    h, m = [int(x) for x in start.split(":")]
    for i in range(n):
        t = "%02d:%02d" % (h, m + i) if m + i < 60 else "%02d:%02d" % (h + 1, (m + i) - 60)
        c = round(px + step * i, 2)
        v = last_vol if i == n - 1 else vol
        out.append(minute_bar(day, t, round(c - 0.02, 2), round(c + 0.05, 2), round(c - 0.06, 2), c, v))
    return out


def quotes(bid, ask, ts="2026-12-14T15:00:00.123456789Z"):
    return (bid, ask, ts)


def make_pool(tmp_path, n=190, tradeable=100):
    """A pool CSV shaped like the approved one, for tests that need 190 names."""
    import csv
    path = os.path.join(str(tmp_path), "pool.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "ticker", "company", "adtv_usd_20d", "source", "indices", "last_close",
                    "window_first", "window_last"])
        for i in range(1, n + 1):
            w.writerow([i, "S%03d" % i, "Company %d" % i, (n - i + 1) * 1e8, "Both", "", 100.0, "", ""])
    return path


class TradeStream:
    """Drives a LiveMarket through the stream's own entry points, with real timestamps.

    Step 0 of the fix order. Live bars are built by trades arriving in time: a trade in the first
    second of a minute, a print before 09:30, a print that arrives after its minute was sealed. A
    ReplayMarket loaded with ready-made bars never touches any of that, which is how the bar builder
    went unreviewed while every test passed.
    """

    DAY = "2026-12-14"

    def __init__(self, market, day=None):
        self.market = market
        self.day = day or self.DAY

    # -- timestamps
    def at(self, hhmm, sec=0.0):
        h, m = [int(x) for x in hhmm.split(":")]
        whole = int(sec)
        frac = sec - whole
        # the stream's own day, not a fixed one: two consecutive sessions need two dates
        y, mo, d = [int(x) for x in str(self.day).split("-")]
        return datetime(y, mo, d, h, m, whole, int(round(frac * 1e6)), tzinfo=EST)

    def trade(self, sym, price, size, hhmm, sec=0.0, exchange="V"):
        ts = self.at(hhmm, sec)
        self.market.on_trade(sym, float(price), int(size), ts, exchange=exchange)
        return ts

    def quote(self, sym, bid, ask, hhmm, sec=0.0):
        ts = self.at(hhmm, sec)
        self.market.on_quote(sym, float(bid), float(ask), ts, bx="V", ax="V")
        return ts

    def minute(self, sym, hhmm, price, size=100, spread=0.02):
        """One trade and one quote inside a minute, in that order."""
        self.quote(sym, price - spread, price, hhmm, 0.0)
        return self.trade(sym, price, size, hhmm, 0.5)


def no_real_broker(monkeypatch, **fake_kwargs):
    """NET: every broker client the engine would build for itself (`main`, `attach_accounts` with no
    client for an account) is a FakeAccountClient instead of a real one.

    With no credentials a real client answered status 0 for every call; the fake answers its own
    reads, and its calendar answers 500 until a test sets one, so "the calendar cannot be read" is
    still what a home with no hours sees. Returns the list of fakes built, in order.
    """
    from monday import engine as engine_mod
    built = []

    def factory(key_id="", secret="", *a, **k):
        c = FakeAccountClient("broker%d" % len(built), **fake_kwargs)
        built.append(c)
        return c
    monkeypatch.setattr(engine_mod, "AlpacaClient", factory)
    return built
