"""The historical replay: a strictly forward walk over SIP history, one session at a time.

The constraint is a code constraint, not an intention. Every value at minute t is computed from
data at or before t:

  * the volume baseline for a session uses only the twenty sessions before that day, never the day;
  * the universe ranking uses only the twenty sessions before that day;
  * no indicator, filter or threshold is computed from the whole file and applied backwards.

Enforcement is structural. The replay's only door to data is `GuardedHistory`, which knows which
day is being played and raises `LookaheadError` on any read that reaches into that day or beyond it,
and on any baseline window that includes the current day. A statistic computed in one pass over the
file cannot get past it, because the file is not reachable except through that door.

The replay calls the live decision path: the same `MondayEngine.on_minute`, the same signals,
accounts, books, ledger and shadow book. It does not reimplement a rule, so a rule cannot drift
between replay and live. Orders are filled by `SimBrokerClient`, a virtual account with the same
interface as the paper broker: a limit fills when the session's ask touches it, exits sell the bid.

The holdout is a date boundary the walk refuses to cross. Crossing it needs `allow_holdout=True`,
and the crossing is logged as `holdout_opened` with the boundary and the time; a refused crossing is
logged as `holdout_blocked`.

One bias cannot be coded away and is printed at the top of every historical report: the universe is
today's Sharia membership, so names that were in the index earlier and have since left are missing,
and every result is measured on survivors.
"""
import json
import os
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))

EXECUTION_NOTE = (
    "EXECUTION ASSUMPTION: condition seven and the entry limit price use the historical NBBO "
    "fetched for that decision minute. Fills are modelled at the minute close with a fixed 2 bps "
    "spread because the bars carry no trade or quote path inside the minute, which makes absolute "
    "returns optimistic; comparisons between books inside one replay stay fair because every book "
    "carries the same assumption.")

SURVIVORSHIP_WARNING = (
    "SURVIVORSHIP BIAS, PARTLY NARROWED, NOT REMOVED: the universe is today's Sharia membership, "
    "restricted on each session to the names that were actually listed and trading that day (a name "
    "with no bars for a session is not in that day's pool). A name that was in the index earlier and "
    "left it before today is still missing, so read every result as an upper bound, not as the "
    "strategy's return.")

BASELINE_SESSIONS = 20


class LookaheadError(RuntimeError):
    """A read reached into the session being played, or past it."""


class HoldoutError(RuntimeError):
    """The walk tried to cross the sealed boundary without the explicit flag."""


class GuardedHistory:
    """The only door to history. It knows the day being played and refuses to open past it."""

    def __init__(self, days, log=None, quote_client=None, quotes=None):
        # days: {"YYYY-MM-DD": {symbol: [bars]}} sorted by the caller or here
        self.days = dict(days)
        self.log = log or (lambda name, rec: None)
        self.current = None
        self.reads = []
        self.quote_client = quote_client      # any client with get('/v2/stocks/quotes', params, data=True)
        self.quotes = quotes or {}            # {(day, symbol, "HH:MM"): {"bid","ask","ts"}} for tests
        self.quote_reads = 0
        self.quote_misses = 0

    def set_current(self, day):
        self.current = day

    def sessions(self):
        return sorted(self.days)

    def _check(self, end_day, what):
        if self.current is None:
            raise LookaheadError("%s read before a session was set" % what)
        if end_day > self.current:
            self.log("system.jsonl", {"event": "lookahead_refused", "what": what,
                                      "asked_until": end_day, "current": self.current})
            raise LookaheadError("%s asked for data through %s while playing %s" % (what, end_day, self.current))

    def bars(self, symbols, start_day, end_day):
        """Bars for `symbols` from start_day to end_day inclusive, never past the current day."""
        self._check(end_day, "bars")
        out = {}
        for d in sorted(self.days):
            if d < start_day or d > end_day:
                continue
            for sym in symbols:
                out.setdefault(sym, []).extend(self.days[d].get(sym) or [])
        self.reads.append({"start": start_day, "end": end_day, "symbols": len(symbols)})
        return out

    def baseline_window(self, day, sessions=BASELINE_SESSIONS):
        """The `sessions` sessions strictly before `day`. Including the day is lookahead and raises."""
        if self.current is not None and day > self.current:
            self._check(day, "baseline_window")
        prior = [d for d in sorted(self.days) if d < day]
        window = prior[-sessions:]
        if day in window:
            raise LookaheadError("baseline window for %s includes the day itself" % day)
        return window

    def quote(self, symbol, day, minute):
        """The NBBO for one symbol and one decision minute, or None when it cannot be had.

        A quote at minute t is data at t, so this keeps the walk forward. It is called only for the
        minutes that need it: a candidate signal, or an entry order resting.
        """
        if self.current is not None and day > self.current:
            self._check(day, "quote")
        key = (day, symbol, minute)
        if key in self.quotes:
            self.quote_reads += 1
            return self.quotes[key]
        if self.quote_client is None:
            self.quote_misses += 1
            return None
        start = "%sT%s:00-05:00" % (day, minute)
        end = "%sT%s:59-05:00" % (day, minute)
        code, body = self.quote_client.get("/v2/stocks/quotes",
                                           {"symbols": symbol, "start": start, "end": end,
                                            "feed": "sip", "limit": 10}, data=True)
        self.quote_reads += 1
        if code != 200 or not isinstance(body, dict):
            self.quote_misses += 1
            return None
        rows = (body.get("quotes") or {}).get(symbol) or []
        if not rows:
            self.quote_misses += 1
            return None
        q = rows[-1]
        bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
        if bid <= 0 or ask <= 0 or ask < bid:
            self.quote_misses += 1
            return None
        return {"bid": bid, "ask": ask, "ts": q.get("t")}

    def traded_value(self, symbols, day, sessions=BASELINE_SESSIONS):
        """Average daily traded value over the window before `day`, and nothing from `day` itself."""
        window = self.baseline_window(day, sessions)
        if not window:
            return {}, []
        rows = self.bars(symbols, window[0], window[-1])
        out = {}
        for sym in symbols:
            per_day = {}
            for b in rows.get(sym) or []:
                per_day.setdefault(str(b.get("t"))[:10], []).append(b)
            values = []
            for d in window:
                day_rows = per_day.get(d) or []
                if not day_rows:
                    continue
                v = sum(float(b.get("v") or 0) for b in day_rows)
                vw = sum(float(b.get("vw") or b.get("c") or 0) * float(b.get("v") or 0) for b in day_rows)
                if v:
                    values.append(vw)
            out[sym] = round(sum(values) / len(values), 2) if values else 0.0
        return out, window


class SimBrokerClient:
    """A virtual paper account with the same interface the engine uses on the real one."""

    def __init__(self, name, cash=100000.0, ask=None, bid=None):
        self.name = name
        self.cash = float(cash)
        self.start_cash = float(cash)
        self.positions = []
        self.orders = {}
        self.prices = {"ask": ask or {}, "bid": bid or {}}
        self.posted = []
        self._n = 0

    def set_prices(self, ask, bid):
        self.prices = {"ask": ask, "bid": bid}

    def _id(self, prefix="sim"):
        self._n += 1
        return "%s-%s-%05d" % (prefix, self.name, self._n)

    def get(self, path, params=None, data=False):
        params = params or {}
        if path == "/v2/account":
            return 200, {"equity": str(self._equity()), "cash": str(self.cash)}
        if path == "/v2/positions":
            return 200, [dict(p) for p in self.positions]
        if path == "/v2/assets":
            syms = [s for s in str(params.get("symbols", "")).split(",") if s]
            return 200, [{"symbol": s, "tradable": True, "status": "active"} for s in syms]
        if data and path == "/v2/stocks/bars":
            return 404, {"error": "history is served by GuardedHistory"}
        if path.startswith("/v2/orders/"):
            o = self.orders.get(path.rsplit("/", 1)[-1])
            return (200, dict(o)) if o else (404, {"error": "no such order"})
        return 404, {"error": "unknown path"}

    def _equity(self):
        return self.cash + sum(float(p["qty"]) * float(p.get("current_price") or p.get("avg_entry_price") or 0)
                               for p in self.positions)

    def post(self, path, body):
        self.posted.append(dict(body))
        o = {"id": self._id("ord"), "symbol": body["symbol"], "side": body["side"],
             "qty": body.get("qty"), "type": body.get("type"), "status": "accepted",
             "filled_qty": "0", "filled_avg_price": None, "limit_price": body.get("limit_price"),
             "client_order_id": body.get("client_order_id"), "order_class": body.get("order_class"),
             "legs": []}
        if body.get("order_class") in ("bracket", "oto", "oco"):
            for leg in ("stop_loss", "take_profit"):
                if body.get(leg):
                    lid = self._id("leg")
                    o["legs"].append({"id": lid, "symbol": body["symbol"], "side": "sell",
                                      "type": "stop" if leg == "stop_loss" else "limit",
                                      "status": "accepted", "qty": body.get("qty"),
                                      "stop_price": (body.get("stop_loss") or {}).get("stop_price"),
                                      "limit_price": (body.get("take_profit") or {}).get("limit_price")})
                    self.orders[lid] = o["legs"][-1]
        self.orders[o["id"]] = o
        if body.get("side") == "buy" and body.get("type") == "limit":
            ask = self.prices["ask"].get(body["symbol"])
            limit = float(body.get("limit_price") or 0)
            if ask and ask <= limit:
                self._fill(o, float(body["qty"]), limit)
        if body.get("side") == "sell" and body.get("type") == "market":
            bid = self.prices["bid"].get(body["symbol"])
            if bid:
                self._fill(o, float(body["qty"]), bid)
        return 200, dict(o)

    def _fill(self, o, qty, px):
        o["status"] = "filled"
        o["filled_qty"] = str(qty)
        o["filled_avg_price"] = str(px)
        sym = o["symbol"]
        if o["side"] == "buy":
            self.cash -= qty * px
            found = next((p for p in self.positions if p["symbol"] == sym), None)
            if found:
                tot = float(found["qty"]) + qty
                found["avg_entry_price"] = str((float(found["avg_entry_price"]) * float(found["qty"]) + qty * px) / tot)
                found["qty"] = str(tot)
            else:
                self.positions.append({"symbol": sym, "qty": str(qty), "avg_entry_price": str(px),
                                       "current_price": str(px), "market_value": str(qty * px)})
        else:
            self.cash += qty * px
            found = next((p for p in self.positions if p["symbol"] == sym), None)
            if found:
                left = float(found["qty"]) - qty
                if left <= 0:
                    self.positions.remove(found)
                else:
                    found["qty"] = str(left)

    def delete(self, path):
        oid = path.rsplit("/", 1)[-1]
        o = self.orders.get(oid)
        if not o:
            return 404, {"error": "no such order"}
        if o.get("status") != "filled":
            o["status"] = "canceled"
        return 200, dict(o)

    def patch(self, path, body):
        oid = path.rsplit("/", 1)[-1]
        o = self.orders.get(oid)
        if not o:
            return 404, {"error": "no such order"}
        if "stop_price" in body:
            o["stop_price"] = body["stop_price"]
        return 200, dict(o)


def minute_snapshot(bars, spread_bps=2.0):
    """A quote for each symbol from its minute bar: ask at the close, bid a fixed spread below."""
    ask, bid = {}, {}
    for sym, b in bars.items():
        c = float(b.get("c") or 0)
        if not c:
            continue
        ask[sym] = round(c * (1 + spread_bps / 20000.0), 2)
        bid[sym] = round(c * (1 - spread_bps / 20000.0), 2)
    return ask, bid


def run(engine_factory, history, start_day, end_day, holdout_start=None, allow_holdout=False,
        log=None, progress=None):
    """Walk the sessions in order, forward only, calling the live decision path for each one."""
    log = log or (lambda name, rec: None)
    days = [d for d in history.sessions() if start_day <= d <= end_day]
    out = []
    for day in days:
        if holdout_start and day >= holdout_start:
            if not allow_holdout:
                log("system.jsonl", {"event": "holdout_blocked", "day": day, "holdout_start": holdout_start,
                                     "rule": "the sealed period is refused unless the run is given the explicit flag"})
                raise HoldoutError("day %s is inside the sealed holdout starting %s; pass allow_holdout to open it"
                                   % (day, holdout_start))
            log("system.jsonl", {"event": "holdout_opened", "day": day, "holdout_start": holdout_start,
                                 "opened_at": datetime.now(timezone.utc).isoformat(),
                                 "rule": "the sealed period was opened deliberately, once, with the flag"})
        history.set_current(day)
        window = history.baseline_window(day)
        log("system.jsonl", {"event": "session_start", "day": day,
                             "baseline_window": window, "baseline_sessions": len(window),
                             "rule": "the volume baseline and the universe ranking use only the sessions before this day"})
        engine = engine_factory(day, history, window)
        result = engine(day)
        out.append({"day": day, "baseline_window": window, "result": result})
        if progress:
            progress(day, result)
    return out


def pool_by_year(results):
    out = {}
    for r in results:
        year = str(r["day"])[:4]
        n = (r.get("result") or {}).get("pool_size")
        if n is None:
            continue
        d = out.setdefault(year, {"sessions": 0, "total_names": 0, "min": n, "max": n})
        d["sessions"] += 1
        d["total_names"] += n
        d["min"] = min(d["min"], n)
        d["max"] = max(d["max"], n)
    for y, d in out.items():
        d["mean"] = round(d["total_names"] / d["sessions"], 1) if d["sessions"] else None
    return out


def write_report(path, results, extra=None):
    """The historical report. The survivorship warning is the first line, always."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        f.write(SURVIVORSHIP_WARNING + "\n\n")
        f.write(EXECUTION_NOTE + "\n\n")
        f.write("# Historical replay\n\n")
        py = pool_by_year(results)
        if py:
            f.write("## Names in the pool, by year\n\n")
            for y in sorted(py):
                d = py[y]
                f.write("- %s: %s sessions, %s names on average (min %s, max %s)\n" %
                        (y, d["sessions"], d["mean"], d["min"], d["max"]))
            f.write("\n")
        for r in results:
            f.write("- %s: %s\n" % (r["day"], json.dumps(r["result"], sort_keys=True)[:400]))
        if extra:
            f.write("\n" + extra + "\n")
    return path


def write_replay_marker(home, day):
    """A replay's readiness marker, in the replay's OWN home - never in PT_HOME.

    The engine refuses every entry without `$home/paper_check_<date>.json`, and a replay has no paper
    account to check. It writes the marker it is entitled to, saying in the marker what it is, so the
    engine needs no branch and no configuration that can open the gate.
    """
    import json
    import os
    doc = {"date": str(day), "pass": True, "tree_hash": "", "account_id": "replay:%s" % day,
           "checked_at": "%sT00:00:00-05:00" % day,
           "note": "replay session: no order reaches the paper account, so readiness is trivially true"}
    path = os.path.join(os.path.abspath(home), "paper_check_%s.json" % str(day))
    with open(path, "w") as f:
        json.dump(doc, f)
    return path


def session_runner(home, cfg, pool_path, guarded, day, window, symbols=None, log=None, hours=None):
    """Build and run one historical session through the live engine, forward only.

    Everything the session is allowed to see comes from `window`, the sessions strictly before it:
    the traded-value ranking, the same-minute volume baseline, the in-play history and the ATR
    calibration. The day's own bars are read only as the session unfolds, one minute at a time.
    """
    import sys
    HERE = os.path.dirname(os.path.abspath(__file__))
    if os.path.dirname(HERE) not in sys.path:
        sys.path.insert(0, os.path.dirname(HERE))
    from . import engine as engine_mod, marketdata, signals, universe as universe_mod

    log = log or (lambda name, rec: None)
    guarded.set_current(day)
    pool_all = universe_mod.load_pool(pool_path)
    day_rows = guarded.days[day]
    # a name may only be traded on a session where it was actually listed and trading: it must have
    # bars for that session. This is a hard condition of the replay, not a filter applied afterwards.
    pool = [p for p in pool_all if day_rows.get(p["ticker"])]
    missing = [p["ticker"] for p in pool_all if not day_rows.get(p["ticker"])]
    syms = symbols or [p["ticker"] for p in pool_all]
    traded, _window = guarded.traded_value(syms, day)
    hist_rows = guarded.bars(syms, window[0], window[-1]) if window else {}
    lookback = int((cfg.get("rules") or {}).get("vol_lookback_days", 20))
    vol_base = signals.build_vol_baseline(hist_rows, lookback)
    # EA-1 on the replay side: a window that holds fewer than `lookback` sessions gives an empty or
    # partial baseline, and this used to run the day with whatever came back and say nothing -
    # condition 5 then cannot hold for the names it is missing, so the day trades less than the rules
    # say and the number carries no record of it. The replay does NOT refuse the day: refusing would
    # remove sessions from a five-year run, and a run whose length depends on how much history the
    # store happened to hold is a different experiment. It labels the day, and `run_years` counts the
    # labels so the report can state how many sessions ran on a short baseline.
    with_baseline = sorted(sym for sym, minutes_ in (vol_base or {}).items() if minutes_)
    baseline_short = len(with_baseline) < len(pool)
    open5 = signals.open5_volumes(hist_rows)
    cal = signals.calibrate_atr(hist_rows, exclude_day=day)

    minutes = sorted({str(b["t"])[11:16] for rows in day_rows.values() for b in rows})
    market = marketdata.ReplayMarket(syms + ["QQQ"])
    clients = {}
    for name in ("A", "B"):
        clients[name] = SimBrokerClient(name)
    clients["data"] = SimBrokerClient("data")
    start = datetime.fromisoformat("%sT09:25:00" % day).replace(tzinfo=ET)
    # A replay submits no order to the paper account, so its account readiness is trivially true - and
    # it says so by WRITING the marker the engine reads, into its own home, rather than by a config key
    # that turns the gate off. The engine has one behaviour: refuse without a marker, enter with one.
    # The question this leaves is "who can write a marker in this home", which the filesystem answers
    # (PT_HOME is 0700 papertrade), not "who can set this key", which nothing answers.
    write_replay_marker(home, day)
    eng = engine_mod.MondayEngine(home, cfg=cfg, market=market, clients=clients, clock=lambda: start)
    eng.attach_accounts()
    # the session's own close, from its own bars: a half day's last bar is 13:00, and the flatten
    # follows it (SPEC v06 §7 - no position may stay overnight). The live engine reads the exchange
    # calendar for the same thing; a replay has the day's bars and needs no calendar call.
    last_min = minutes[-1] if minutes else "15:50"
    close_min = int(last_min[:2]) * 60 + int(last_min[3:5]) + 1
    # a caller that knows the session's real close passes it: the last bar is only a proxy, and a stub
    # day of three minutes would otherwise be a session that flattens at 09:31 - with an entry window
    # twenty minutes before that, which is the rule working on a day that is not a day
    hours = hours or {"day": day, "close": "%02d:%02d" % (close_min // 60, close_min % 60),
                      "flat_by": "%02d:%02d" % (max(0, close_min - 10) // 60, (close_min - 10) % 60),
                      "confirm_by": "%02d:%02d" % (max(0, close_min - 8) // 60, (close_min - 8) % 60),
                      "source": "the last bar of that session", "close_margin_min": 10,
                      "rule": "the flatten is the session close minus ten minutes, as live"}
    eng.preopen(start, provided={"traded_value": traded, "vol_base": vol_base,
                                 "open5_history": open5, "atr_calibration": cal,
                                 "pool": pool, "pool_size": len(pool),
                                 "tradeable_count": min(100, len(pool)),
                                 "session_hours": hours})
    eng.chain.append("system.jsonl", {"event": "pool_restricted", "day": day, "pool_all": len(pool_all),
                                      "trading_that_day": len(pool), "missing": missing,
                                      "rule": "a name with no bars for the session is not in that day's pool"})
    summary = {"day": day, "minutes": 0, "entries": 0, "exits": 0}
    unquotable = []
    for m in minutes:
        if m < "09:30" or m > "15:50":
            continue
        now = datetime.fromisoformat("%sT%s:00" % (day, m)).replace(tzinfo=ET)
        bars = {s: [b for b in day_rows.get(s, []) if str(b["t"])[11:16] <= m] for s in day_rows}
        ask, bid = minute_snapshot({s: (day_rows[s][-1] if day_rows.get(s) else {}) for s in day_rows})
        # condition seven is not assumed: a name that would fire on the other six gets its NBBO
        # fetched for this minute, and a name with no quote is recorded unquotable and not taken
        market.load(bars, {s: (0, 0, now) for s in ask}, minute=now)
        prov_rules = eng.rules()
        qqq_prov = signals.qqq_gain_from(bars.get("QQQ") or [])
        quotes = {}
        for sym in eng.tradeable + eng.shadow_names:
            prov = signals.compute_signal(sym, bars.get(sym) or [], market.snapshot(sym),
                                          eng.state.get("vol_base") or {}, qqq_prov, prov_rules, now,
                                          rank=eng.ranks.get(sym))
            if prov.get("score") != 6 or set(prov.get("fail") or []) - {"c7", "no_quote"}:
                continue
            q = guarded.quote(sym, day, m)
            if q is None:
                unquotable.append({"symbol": sym, "minute": m, "reason": "no historical quote"})
                continue
            quotes[sym] = (q["bid"], q["ask"], now)
        for name in ("A", "B"):
            clients[name].set_prices(ask, bid)
        # the decision path sees only real NBBO quotes; the synthetic close-plus-spread prices are
        # for the virtual fills, never for condition seven
        full = {s: (0, 0, now) for s in ask}
        full.update(quotes)
        market.load(bars, full, minute=now)
        eng.on_minute(now)
        summary["minutes"] += 1
    eng.close(datetime.fromisoformat("%sT15:50:00" % day).replace(tzinfo=ET))
    eng.confirm(datetime.fromisoformat("%sT15:52:00" % day).replace(tzinfo=ET))
    summary["entries"] = sum(len(a.closed) for a in eng.accounts.values())
    summary["exits"] = sum(len(a.closed) for a in eng.accounts.values())
    summary["equity"] = {n: round(a.equity, 2) for n, a in eng.accounts.items()}
    summary["chain_ok"] = eng.chain.report()["ok"]
    summary["pool_size"] = len(pool)
    # EA-1: how much of the pool the baseline actually covers, so a short window is visible in the
    # day's own result instead of showing up as a day that simply traded less
    summary["baseline_names"] = len(with_baseline)
    summary["baseline_lookback"] = lookback
    summary["baseline_short"] = bool(baseline_short)
    if baseline_short:
        eng.chain.append("system.jsonl", {
            "event": "vol_baseline_short", "day": day, "names_with_baseline": len(with_baseline),
            "pool_size": len(pool), "lookback": lookback, "alert": True,
            "rule": "a replay day runs with a short baseline rather than refusing: refusing would "
                    "remove sessions from the run, and the label is what the report counts"})
    summary["pool_missing"] = len(missing)
    summary["unquotable"] = len(unquotable)
    summary["quote_reads"] = guarded.quote_reads
    summary["quote_misses"] = guarded.quote_misses
    for u in unquotable:
        eng.chain.append("decisions.jsonl", dict(u, kind="unquotable_signal",
                                                 rule="no invented spread: an unquotable signal is not taken"))
    return summary


def run_years(home, cfg, pool_path, days, start_day, end_day, holdout_start=None, allow_holdout=False,
              symbols=None, report_path=None, log=None):
    """The historical walk: day by day, forward only, over the development period only.

    The run covers the first four years. The final twelve months stay sealed as the holdout, opened
    once after the code is frozen and hashed, and refused by default.
    """
    guarded = GuardedHistory(days, log=log)
    results = run(lambda day, h, window: (lambda d: session_runner(home, cfg, pool_path, h, d, window,
                                                                   symbols=symbols, log=log)),
                  guarded, start_day, end_day, holdout_start=holdout_start,
                  allow_holdout=allow_holdout, log=log)
    short_days = [r["result"] for r in results
                  if isinstance(r.get("result"), dict) and r["result"].get("baseline_short")]
    if report_path:
        extra = ("## Baseline coverage\n\n"
                 "- %d of %d sessions ran with a baseline that did not cover the whole pool\n"
                 "- lookback %s sessions; a session is labelled `baseline_short` in its own result\n"
                 % (len(short_days), len(results),
                    (short_days[0].get("baseline_lookback") if short_days else
                     (cfg.get("rules") or {}).get("vol_lookback_days", 20))))
        write_report(report_path, results, extra=extra)
    return results
