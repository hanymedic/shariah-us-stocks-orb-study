"""The blind historical replay: one day, minute by minute, every virtual book on the same signals.

run_day(day_bars, history) is the first-class entry point (acceptance item 16). It builds a
BlindFeed from exactly the data it is given, so the replay can only see bars that closed at or
before the current minute and sessions strictly before today: lookahead is impossible by
construction, not by intention (§11.2 item 1).

Every book enters on the §6 limit rule against the recorded ask path (§8). Quotes are read on
demand, for the minutes where the bar-based conditions 1-6 hold, through the quote accessor the
live market object exposes (quote_source). Nothing is bought at the ask.
"""
from datetime import datetime, timedelta

from . import bars as bars_mod
from . import corporate
from . import books as books_mod
from . import candidates as cand
from . import quote_source as qs
from . import signals as sig
from . import retest as retest_mod

# the owner's decision, 2026-12-12: the decision is the candle close plus a latency, because live
# the candle arrives seconds later and the ask has already moved. Declared 2 s until the live stage
# is measured; the report prints it.
DECISION_LATENCY_S = 2.0
from .gate import BlindFeed

BOOK_FILTERS = {"V1": "in_play", "V4": "in_play"}


# EA-20, the owner's decision of 13 Dec 2026: an entry order meets the market at the broker, a moment
# after it is sent. Live measures that moment (sent_ts to accepted_ts); until a session has been
# measured the replay uses this pre-declared, conservative placeholder - never zero, because zero
# fills every entry at the exact ask the decision saw. The run takes it as a parameter, and the
# report prints it as an assumption, not a measurement. The sensitivity runs are 0, 0.25 and 0.5 s.
ORDER_ARRIVAL_S = 0.5
ORDER_ARRIVAL_SENSITIVITY_S = (0.0, 0.25, 0.5)
ORDER_ARRIVAL_SOURCE = ("pre-declared placeholder (owner, 13 Dec 2026), not a measurement; to be "
                        "replaced by the live median of sent_ts to accepted_ts")

# §6.3 and §9.3: an entry order rests for at most 10 s from the broker's acceptance. §9.3's lever for
# the returned group moves it one step, to 20 s, and "20 s is the last step", so these are the only two
# lifetimes. Live reads `execution.entry_window_sec` from monday/config.json; the replay reads the
# same key from the run's rules and passes it here.
ENTRY_WINDOW_S = 10.0
ENTRY_WINDOWS_ALLOWED = (10.0, 20.0)


def entry_window_s(value):
    """The order lifetime as a float, refused unless it is one of §9.3's two steps."""
    try:
        w = float(10.0 if value is None else value)
    except (TypeError, ValueError):
        raise ValueError("the entry window must be 10 or 20 s (§9.3), got %r" % (value,))
    if w not in ENTRY_WINDOWS_ALLOWED:
        raise ValueError("the entry window must be 10 or 20 s (§9.3: one step, 10 s -> 20 s, and 20 s "
                         "is the last step), got %r" % (value,))
    return w


def entry_window_start_s(i, latency_s=DECISION_LATENCY_S):
    """Seconds since the session open at which a resting order for bar i reaches the book.

    R3: the order reaches the book when the DECISION happens - the candle's close plus the
    declared latency - not at the candle close. The coverage gate computes the same window from
    the same function, so a gate requirement and the run's own fill cannot drift apart again.
    """
    return (int(i) + 1) * 60.0 + float(latency_s)


class DayResult:
    def __init__(self, day):
        self.day = day
        self.decisions = []
        self.trades = []          # every book's closed trades
        self.entries = []         # every entry attempt, filled or not
        self.accounts = {}
        self.ambiguous = 0
        self.quote_defect_exits = 0
        self.no_quote_exits = 0
        self.deployment = {}        # book -> [share of equity at market, one per minute]
        self.tradable_count = None
        self.retest = None          # "V7" when the run carried the retest shadow (SPEC §8.8)
        self.retest_rows = []       # one row per V4 signal: what V7 did with it

    def trades_for(self, book):
        return [t for t in self.trades if t["book"] == book]


def _store_from(day_bars, history, day):
    store = {}
    for sym, bars in day_bars.items():
        store[(sym, day)] = bars
    days = {day}
    for sym, rows in history.items():
        for d, bars in rows:
            store[(sym, d)] = bars
            days.add(d)
    return store, sorted(days)


def _day_open(day):
    """09:30 ET on the replay day. Naive datetimes are taken as the session's own wall clock."""
    if isinstance(day, datetime):
        return day.replace(hour=9, minute=30, second=0, microsecond=0)
    try:
        return datetime.fromisoformat("%sT09:30:00" % day)
    except ValueError:
        return datetime(2020, 1, 1, 9, 30)


def late_open_minute(bars):
    """How late the open was, in minutes after 09:30, for a minute-indexed day; None if it was exact.

    The live reading (`signals.session_open`) takes the minute from the bar's own timestamp, and a
    replay row need not carry one: `bars.py` accepts a row with `i` alone and refuses a row whose
    timestamp and index disagree, and `minute_index` then makes the index the minute by construction.
    So here the minute is already known and is read from the row, not guessed from a position in a
    list that means nothing - which is the reading the spec forbids and the live function rightly
    refuses. Before this the entry record's `open_late_minute` was always None whenever the store's
    rows carried no timestamp: a field that exists to say how late a late open was, always null.
    """
    if not bars:
        return None
    for i, b in enumerate(bars):
        if b is None:
            continue
        # the minute is the row's own `i` (bars.py refuses a row whose timestamp and index disagree);
        # the position in the list is only a fallback for a row that carries none, and it is the
        # reading the spec forbids, so it never decides when the row can speak for itself
        idx = b.get("i") if isinstance(b, dict) else None
        idx = i if idx is None else int(idx)
        return None if idx == 0 else int(idx)
    return None


def simulate_day(day, day_bars, history, tape=None, books=None, policy="stop_first",
                 qqq=None, halted=None, tradable=None, in_play=None, atr=None, k=None,
                 relvol_base=None, fill_model="limit", start=100000.0, starts=None,
                 dump=None, dump_label=None,
                 latency_s=DECISION_LATENCY_S,
                 holdout_start=None, frozen_rules_sha=None, unseal_token=None, splits=None,
                 halted_minutes=None, session_end_i=None, arrival_s=ORDER_ARRIVAL_S,
                 entry_window=ENTRY_WINDOW_S, retest=False):
    """Run every book over one day. Returns a DayResult.

    retest=True also runs V7, the retest-entry shadow of V4 (SPEC §8.8): one row per V4 signal in
    `res.retest_rows`. It never changes a book: V7 holds no slot and no cash in any account.
    """
    # bars are read by their own minute: a name that misses one has no candle there, and the minute
    # must not shift everything after it
    day_bars = {s: bars_mod.minute_index(b) for s, b in bars_mod.normalise_day(day_bars).items()}
    if session_end_i is not None:
        # §7's session end is the exchange's, not a constant: on a half day the bars after 13:00 are
        # post-close prints, and a post-close print is not a session minute. Blank them, so no
        # condition, no VWAP, no EMA9 and no exit can read one.
        end = int(session_end_i)
        day_bars = {s: [(b if (b is None or int(b["i"]) <= end) else None) for b in bars]
                    for s, bars in day_bars.items()}
    books = books if books is not None else books_mod.BOOKS
    halted = halted or set()
    # a halt arrives on the statuses channel and is a property of minutes, not of the day: §7 keeps a
    # halted minute out of the three-candle bound, so the wait has to know which minutes those were
    halted_minutes = halted_minutes or {}

    def _is_halted(sym, i):
        if halted_minutes:
            return i in (halted_minutes.get(sym) or ())
        return sym in halted

    day_open = _day_open(day)
    qqq_bars = qqq if qqq is not None else day_bars.get(BENCHMARK)
    symbols = [s for s in sorted(day_bars) if s != BENCHMARK]

    store, days = _store_from(day_bars, history, day)
    # the gate holds the clock and the split adjustment together, so no read can bypass either
    feed = corporate.gated_feed(store, days, splits, holdout_start=holdout_start,
                                frozen_rules_sha=frozen_rules_sha, unseal_token=unseal_token)
    ses = feed.session(day)

    if tape is not None:
        source = qs.TapeQuoteSource(tape, day, day_open)
        synthetic = False
    else:
        source = qs.DerivedPath(day_bars, day, day_open)
        synthetic = True

    res = DayResult(day)
    res.synthetic_path = synthetic
    res.tradable_count = len(tradable) if tradable is not None else None
    # a declared latency longer than the minute the order rests in cannot be honoured, and clipping it
    # to the end of the minute measured the entry against less time than the run said it used, silently.
    # At the declared 2 s this never fires; a latency that large is a data gap and refuses to run.
    if float(latency_s) > 60.0:
        raise ValueError("declared decision latency %.1f s is longer than the minute the order would "
                         "rest in; the window cannot be capped silently" % float(latency_s))
    res.latency_s = float(latency_s)
    if arrival_s is None or float(arrival_s) < 0.0 or float(arrival_s) > 10.0:
        raise ValueError("the order arrival delay must be between 0 and 10 s, got %r" % (arrival_s,))
    res.arrival_s = float(arrival_s)
    # §9.3's window lever: the resting order's lifetime, from the run's rules (10 s, or 20 s once moved)
    res.entry_window_s = entry_window_s(entry_window)
    # R4: what the VWAP is computed from, so the report can say when the replay knowingly differs from
    # live because the store carries no `vw` at all
    res.vwap_source = ("vw" if any(b and b.get("vw") for bars in day_bars.values() for b in bars)
                       else "typical")
    in_play_failed = False          # R6: set when the in-play set cannot be built at all
    accounts = {}
    for spec in books:
        # A2B-52: `starts` is the compounded account's second replay. Each book is a separate account,
        # so a session can begin with a different equity per book: the equity that book ended the
        # previous session with. Everything downstream - the whole-share sizing, the cash guard, the
        # deployment cap, the daily stop - then reads the book's own rule at that equity instead of the
        # fixed 100,000, which is the whole difference between this and scaling the day's return.
        accounts[spec.name] = books_mod.BookAccount(
            spec, start=(float(starts[spec.name]) if starts and spec.name in starts else start),
            session=str(day))
    res.accounts = accounts
    series = {}
    for sym in symbols:
        series[sym] = sig.Series(day_bars[sym])
    if dump is not None:
        dump.start_day(day, day_bars,
                       source_kind=dump_label or ("derived-synthetic" if synthetic
                                                  else "recorded-tape"))
        base_vec = {s: cand.baseline_vector(history.get(s, []), sig.FLAT_I + 1) for s in symbols}

    # §8's ATR is read at the DECISION moment, from the 14 most recent completed five-minute
    # buckets: today's finished buckets first, reaching into the previous session only when today
    # has fewer than 14. It is not a per-day constant, and it is not the one-minute ATR.
    _atr_cache = {}

    def rolling_atr(sym, i):
        key = (sym, int(i))
        if key not in _atr_cache:
            from .. import signals as _live
            _atr_cache[key] = _live.atr_at_decision(seen[sym], history.get(sym) or [], i)
        return _atr_cache[key]

    def marks(i):
        return {s: day_bars[s][i]["c"] for s in day_bars
                if i < len(day_bars[s]) and day_bars[s][i] is not None}

    def log(kind, i, **kw):
        row = {"i": i, "minute": i + 1, "kind": kind, "day": str(day)}
        row.update(kw)
        res.decisions.append(row)
        return row

    # §7's flatten is the session's last bar, not a fixed 15:50: the exchange closes at 13:00 on ten
    # days of the five years, and there is no bar closing at 15:50 on any of them. The flatten clamps
    # to the last bar the session actually has, exactly as the missed book already did (missed.py:34,
    # 40, 68). Without this the books walked to i=379, found no bar, skipped the minute - and skipped
    # the flatten with it, abandoning any open position with no exit record and no P&L.
    last_bar = max((b["i"] for bars in day_bars.values() for b in bars if b is not None),
                   default=sig.SESSION_CLOSE_I)
    # A2B-49: when the calendar names the day, the close is the CALENDAR's, whatever the tape holds. It
    # used to be `min(calendar, last_bar, 379)`, so a tape that stopped early pulled the close and the
    # flatten earlier with it, and removing bars AFTER a decision changed that decision - an exit at 49
    # became an exit at 43 when indices 54-59 were removed. §11.1: a missing later bar cannot change a
    # decision on an identical earlier prefix. `last_bar` remains the fallback for a day the calendar
    # does not name.
    close_i = min(int(session_end_i) if session_end_i is not None else int(last_bar),
                  int(sig.SESSION_CLOSE_I))
    # and the flatten is ten minutes before the close, which is the rule §7's 15:50 is an instance of
    flat_i = max(0, close_i - int(sig.FLATTEN_BEFORE_CLOSE_MIN))
    # R7: the entry deadline is twenty minutes before this session's own sale, so it follows the close
    # and needs no branch for a short day
    entry_last = sig.entry_last_i(flat_i)
    res.flat_i = flat_i
    res.flat_at = cand.hhmm(flat_i)
    res.session_close_i = close_i
    res.session_close_at = cand.hhmm(close_i)
    # §8.4: a book with `stop: "atr"` and no multiplier takes no entries; it logs
    # `book_parameter_missing` and returns before the entry loop until the calibration produces k. A
    # missing k never means the 0.65% stop. Live: monday/books.py on_minute. Logged once per book per
    # day, as the live book logs it once per session.
    no_k = [spec.name for spec in books if books_mod.parameter_missing(spec, k)]
    for _name in no_k:
        log("book_parameter_missing", 0, book=_name, parameter="atr_mult",
            action="no entries until the pool calibration produces k")
    res.book_parameter_missing = list(no_k)

    # ---- V7, the retest-entry shadow of V4 (SPEC §8.8). Watches are V4 signals still reading their
    # five candles; open are V7 positions not yet closed. Neither touches any book's account.
    rt_watches = [] if retest else None
    rt_open = []
    if retest:
        res.retest = retest_mod.NAME
    rt_spec = next((b for b in books if b.name == retest_mod.BASE_BOOK), None)

    def _rt_step(i, seen, mk):
        # (a) exits of open V7 positions on bar i: V4's stop, then the flatten (§8.8)
        for w in list(rt_open):
            sym = w["symbol"]
            if i < w["entry_minute"]:
                continue
            bar = seen[sym][i] if i < len(seen[sym]) else None
            if bar is not None:
                pos = {"stop": w["stop"], "target": None, "floor": None, "trail": None,
                       "entry": w["fill_price"], "shares": w["shares"],
                       "entry_minute": w["entry_minute"], "meta": {"fill_t": w["fill_t"]}}
                probe, on_fill_bar = books_mod.fill_minute_view(pos, i, policy)
                bid, defect = _quote_at(source, sym, i, day_open, trigger=True)
                stop_path = _stop_path(source, sym, i,
                                       after_s=(w["fill_t"] if on_fill_bar else None))
                one = books_mod.exit_for_bar(bar, probe, policy, bid=bid,
                                             quote_defect=bool(defect), path=stop_path)
                if one:
                    books_mod.mark_fill_minute([one], on_fill_bar)
                    retest_mod.close_out(w, one["price"], i, one["kind"],
                                         fill_source=one.get("fill_source"),
                                         priced_without_quote=one.get("priced_without_quote"),
                                         quote_defect=bool(defect), ambiguous=one["ambiguous"])
                    rt_open.remove(w)
                    continue
            if i == flat_i:
                close_px = mk.get(sym)
                if close_px is None:
                    close_px = _last_close_at_or_before(seen.get(sym), i)
                if close_px is None:
                    # nothing traded at or before the flatten: unpriced, scored 0 and counted
                    w.update({"exit_kind": "exit_unpriced", "exit_i": i,
                              "priced_without_quote": True})
                    rt_open.remove(w)
                    continue
                px, src, defect = _exit_price_q(source, sym, i, close_px, day_open)
                kind, _extra = _engine_exit_kind("time", defect, src)
                retest_mod.close_out(w, px, i, kind, fill_source=src,
                                     priced_without_quote=bool(defect), quote_defect=bool(defect))
                rt_open.remove(w)
        # (b) the watches read candle i; a retest decides at its close plus the latency (§8.8)
        for w in rt_watches:
            if not retest_mod.watching(w, i):
                continue
            sym = w["symbol"]
            bar = seen[sym][i] if i < len(seen[sym]) else None
            if not retest_mod.see_candle(w, i, bar, halted=_is_halted(sym, i)):
                continue
            if i > entry_last:
                w["outcome"] = "past_entry_window"
                continue
            at_send = day_open + timedelta(seconds=entry_window_start_s(i, latency_s))
            try:
                quote = qs.snapshot(source, sym, at_send)
                quote = qs.check(quote, at_send)
            except (qs.NoQuote, qs.StaleQuote, qs.CrossedQuote) as e:
                w["outcome"], w["decision_quote"] = "no_decision_quote", type(e).__name__
                continue
            lim = books_mod.entry_limit(quote.ask, widened=rt_spec.widened)
            w.update({"ask": quote.ask, "limit": lim["limit"], "decision_quote": "ok"})
            if fill_model == "ask":
                rec = {"filled": True, "fill_price": quote.ask, "fill_t": (i + 1) * 60.0,
                       "fill_how": "ask_model"}
            else:
                rec = books_mod.rest_against_path(source.path_span(sym, i + 1, i + 3), lim["limit"],
                                                  entry_window_start_s(i, latency_s),
                                                  res.entry_window_s, arrival_s=arrival_s,
                                                  prior_ask=quote.ask)
            w["fill_how"] = rec.get("fill_how")
            if not rec["filled"]:
                w["outcome"] = "unfilled"
                continue
            fill = rec["fill_price"]
            if int(w["shares"] or 0) <= 0:
                w["outcome"] = "no_shares"
                continue
            if w["stop"] is None or books_mod.paid_price(fill) <= float(w["stop"]):
                # a long bracket cannot carry a stop at or above its own entry
                w["outcome"] = "fill_at_or_below_stop"
                w["fill_price"] = fill
                continue
            w.update({"outcome": "filled", "fill_price": books_mod.paid_price(fill),
                      "fill_t": rec.get("fill_t"), "entry_minute": i + 1})
            rt_open.append(w)

    for i in range(0, flat_i + 1):
        ses.advance_to(i + 1)
        # every halted minute is logged, so the report can say which minutes a wait did not count
        for _sym in sorted(halted_minutes):
            if i in (halted_minutes.get(_sym) or ()):
                log("halt", i, symbol=_sym)
        seen = {sym: bars_mod.minute_index(ses.bars(sym))    # completed bars, placed by their own minute
                for sym in symbols}
        # a name with a short bar list is absent for the minutes it lacks, never a reason to stop the
        # day: one halted or late-listing name used to end every book's session at its last bar
        if not any(i < len(bars) and bars[i] is not None for bars in seen.values()):
            # A2B-50: the flatten minute is never skipped, even when it has no bars. The guard used to
            # swallow it, the loop ended, and a filled position was left open with no exit and no P&L -
            # missing from the number rather than priced badly. §7 and §8 require the forced exit.
            if i != flat_i:
                if rt_watches is not None:
                    _rt_step(i, seen, {})      # a V7 watch still counts this minute as missing
                continue
        mk = marks(i)
        # the share of the account at market, sampled every minute: §11.5 asks for QQQ's return on
        # the actual deployment, and a book that is 20% deployed cannot be compared with a fully
        # invested benchmark
        for _spec in books:
            _acct = accounts[_spec.name]
            _eq = _acct.equity(mk)
            res.deployment.setdefault(_spec.name, []).append(
                (_acct.at_market(mk) / _eq) if _eq else 0.0)

        # R6: the in-play set is built from bars 0-4 at the first iteration at or after 5, not at
        # `i == 5` exactly. On a day whose 09:35 bar is missing the old condition never fired, `in_play`
        # stayed None, and the filter line at the entry test let every name through - V1 and V4 silently
        # became V0 for the day with nothing recording it. If the set cannot be built at all, V1 and V4
        # take no entries and the day says why.
        if in_play is None and not in_play_failed and i >= 5:
            ranked = []
            for sym in symbols:
                v5 = sig.first_five_minute_volume(seen[sym])
                base = (relvol_base or {}).get(sym)
                if v5 and base:
                    ranked.append((v5 / base, sym))
            if ranked:
                ranked.sort(key=lambda r: (-r[0], r[1]))
                in_play = {sym for _r, sym in ranked[:20]}
                log("in_play_set", i, names=sorted(in_play))
            else:
                in_play_failed = True
                in_play = set()
                row = log("data_gap", i, reason="no_in_play_set",
                          detail="the in-play set could not be built from bars 0-4: no name had both a "
                                 "first-five-minute volume and a relative-volume base",
                          books=["V1", "V4"],
                          action="V1 and V4 take no entries today; the day is recorded, not traded")
                res.data_gap = getattr(res, "data_gap", []) + [row]

        # ---- the candidate dump: every name-minute with at least one condition true, all day.
        # After the in-play set is fixed at 09:35, so the minute that sets it already carries it.
        if dump is not None:
            for row in cand.minute_rows(day, i, symbols, seen, series, base_vec, qqq_bars,
                                        source, in_play=in_play, halted=halted,
                                        entry_window=(sig.ENTRY_FIRST_I, entry_last)):
                dump.row(row)

        # ---- the daily stop, first (EA-25, SPEC §11.6): the live minute runs the daily stop,
        # then the exits, then the entries - monday/engine.py on_minute calls daily_stop() before
        # anything else, and monday/books.py on_minute returns on _daily_stop before its exit loop.
        # Run after the exits, a minute that crossed both the daily stop and a position's own stop
        # booked the stop at its level and never saw the daily stop the bar's close had crossed.
        for spec in books:
            acct = accounts[spec.name]
            if not acct.halted and acct.equity(mk) <= acct.daily_stop:
                for sym in sorted(list(acct.positions)):
                    close_px = mk.get(sym)
                    from_earlier = False
                    if close_px is None:
                        # A2B-49: an exit is priced at the last bar at or before its own minute - never
                        # the session open, which is a price that did not trade then, and never the
                        # earlier close of a tape that stopped short.
                        close_px = _last_close_at_or_before(seen.get(sym), i)
                        from_earlier = close_px is not None
                    if close_px is None:
                        # nothing traded at or before this minute for this name: the exit is unpriced and
                        # counted. An unpriced exit that is reported is honest; a price invented from
                        # another hour is a number that looks real and is not.
                        res.unresolved_exits = getattr(res, "unresolved_exits", 0) + 1
                        log("exit_unpriced", i, book=spec.name, symbol=sym,
                            rule="no bar at or before the exit minute")
                        continue
                    px, src, defect = _exit_price_q(source, sym, i, close_px, day_open)
                    if from_earlier and src != "bid":
                        # A2B-49c: the exit was priced from a BAR at an earlier minute because the tape
                        # had no quote for its own. That is the real measure of what the tape could not
                        # pay for, and it is counted apart from `unresolved_exits`, which is the case
                        # with no price at all.
                        res.priced_from_earlier_minute = getattr(res, "priced_from_earlier_minute", 0) + 1
                    kind, extra = _engine_exit_kind("daily-stop", defect, src)
                    extra["account_b_runner"] = _b_runner_open(acct.positions[sym])
                    trade = acct.close(sym, px, i, kind, False, i, extra=extra)
                    res.trades.append(trade)
                    if kind == "quote-defect":
                        res.quote_defect_exits = getattr(res, "quote_defect_exits", 0) + 1
                    if src != "bid":
                        res.no_bid_exits = getattr(res, "no_bid_exits", 0) + 1
                    log("daily_stop", i, book=spec.name, symbol=sym, price=px,
                        price_source=src, exit_kind=kind, quote_defect=defect or None)
                acct.halted = True
        # ---- exits, on bar i, after the daily stop: a book it halted has nothing left to exit
        for spec in books:
            acct = accounts[spec.name]
            for sym in sorted(list(acct.positions)):
                pos = acct.positions[sym]
                # SPEC 2.8: the stop can trigger on the fill minute, and so can the target. Nothing
                # before it can: the order is sent in minute entry_minute, so every earlier bar traded
                # before the position existed. The guard used to be `entry_bar > i`, which is `i > i`
                # on the iteration that decided the entry - false - so the signal candle was evaluated
                # as if the position had been open through it, and a wide signal bar booked a stop the
                # market never gave the position.
                if i < pos["entry_minute"]:
                    continue
                bar = seen[sym][i] if i < len(seen[sym]) else None
                if bar is None:
                    continue
                # §7 (CL-11): an exit inside the FILL minute is allowed, on prices after the fill
                # only. With only a candle it cannot be told whether the high or the low printed
                # before the fill, so the target is not available on that bar and a stop there is
                # counted among the ambiguous minutes. This used to be `entry_minute + 1`, which put
                # the rule one bar late: the first full bar lost its target and the fill minute was
                # tested as if the whole bar had happened after the fill.
                # a high before the fill cannot reach the target. EA-28: the target-first bound is
                # the reading in which the target came first, so it keeps the target here. N3: the
                # missed book reads its fill minute through the same function.
                probe, on_fill_bar = books_mod.fill_minute_view(pos, i, policy)
                bid, defect = _quote_at(source, sym, i, day_open, trigger=True)
                # B1 (§8.2, §11.4): a stop fills at the bid at the moment the market reached it,
                # read from this minute's recorded quotes - after the fill, on the fill bar (§7.8)
                stop_path = _stop_path(source, sym, i,
                                       after_s=(pos["meta"].get("fill_t") if on_fill_bar else None))
                if spec.exits == "B":
                    ser = series[sym].at(i)
                    c_bid, c_defect = _quote_at_s(source, sym, entry_window_start_s(i, latency_s),
                                                  day_open)
                    b_ctx = {"bid": bid, "quote_defect": defect, "policy": policy,
                             "candle_bid": c_bid, "candle_defect": c_defect,
                             "ema9": ser.get("ema9"), "vwap": ser.get("vwap"),
                             "halted": _is_halted(sym, i), "stop_path": stop_path}
                    t2 = pos["meta"].get("fill_t2")
                    if on_fill_bar and t2 is not None and t2 != pos["meta"].get("fill_t"):
                        # B5: the second half's stop reads only quotes after its own fill
                        b_ctx["stop_path2"] = _stop_path(source, sym, i, after_s=t2)
                    outs = books_mod.b_exits_for_bar(bar, probe, i, b_ctx)
                else:
                    one = books_mod.exit_for_bar(bar, probe, policy, bid=bid,
                                                 quote_defect=bool(defect), path=stop_path)
                    outs = [dict(one, shares=probe["shares"])] if one else []
                if not outs:
                    if pos.get("trail"):
                        books_mod.update_trail(pos, bar)
                    continue
                # the minute holds the fill and the exit, and a bar cannot say which came first:
                # §7 counts it as a stop and among the ambiguous minutes
                books_mod.mark_fill_minute(outs, on_fill_bar)
                for out in outs:
                    extra = {k: out[k] for k in ("defect_of", "defect_reason", "waited_candles",
                                                 "rule", "priced_without_quote", "fill_source")
                             if k in out}
                    if out.get("kind") == "quote-defect":
                        # an engine-sent exit that could not get a usable quote: its own class, never
                        # merged into the class it started in (§7)
                        extra["quote_defect"] = True
                    if defect and out.get("kind") not in ("quote-defect",):
                        extra.setdefault("quote_defect_at_trigger", defect)
                    if out.get("half"):
                        extra["half"] = out["half"]
                    trade = acct.close_part(sym, out["price"], i, out["kind"], out["shares"],
                                            out["ambiguous"], i, extra=extra,
                                            entry=out.get("half_entry"), stop=out.get("half_stop"))
                    if trade is None:
                        continue
                    res.trades.append(trade)
                    if out["ambiguous"]:
                        res.ambiguous += 1
                    if out.get("kind") == "quote-defect":
                        res.quote_defect_exits = getattr(res, "quote_defect_exits", 0) + 1
                    elif out.get("priced_without_quote"):
                        res.no_quote_exits = getattr(res, "no_quote_exits", 0) + 1
                    log("exit", i, book=spec.name, symbol=sym, exit_kind=out["kind"],
                        price=out["price"], shares=out["shares"],
                        # how the fill was priced: the bar's open on a gap, the bid, or the level
                        # when there was no usable quote. Counted in the report's fill table.
                        fill_source=out.get("fill_source"),
                        ambiguous=out["ambiguous"], r=round(trade["r"], 4),
                        quote_defect=extra.get("quote_defect") or None,
                        defect_of=extra.get("defect_of"))

        # ---- the flatten, where live has it: after the daily stop and with the exits, before the
        # entries (monday/books.py takes the time exit inside its exit loop). No entry is possible
        # in the flatten minute in any case - the entry window ends twenty minutes before it.
        if i == flat_i:
            for spec in books:
                acct = accounts[spec.name]
                for sym in sorted(list(acct.positions)):
                    close_px = mk.get(sym)
                    from_earlier = False
                    if close_px is None:
                        # A2B-49: an exit is priced at the last bar at or before its own minute - never
                        # the session open, which is a price that did not trade then, and never the
                        # earlier close of a tape that stopped short.
                        close_px = _last_close_at_or_before(seen.get(sym), i)
                        from_earlier = close_px is not None
                    if close_px is None:
                        # nothing traded at or before this minute for this name: the exit is unpriced and
                        # counted. An unpriced exit that is reported is honest; a price invented from
                        # another hour is a number that looks real and is not.
                        res.unresolved_exits = getattr(res, "unresolved_exits", 0) + 1
                        log("exit_unpriced", i, book=spec.name, symbol=sym,
                            rule="no bar at or before the exit minute")
                        continue
                    px, src, defect = _exit_price_q(source, sym, i, close_px, day_open)
                    if from_earlier and src != "bid":
                        # A2B-49c: the exit was priced from a BAR at an earlier minute because the tape
                        # had no quote for its own. That is the real measure of what the tape could not
                        # pay for, and it is counted apart from `unresolved_exits`, which is the case
                        # with no price at all.
                        res.priced_from_earlier_minute = getattr(res, "priced_from_earlier_minute", 0) + 1
                    kind, extra = _engine_exit_kind("time", defect, src)
                    extra["account_b_runner"] = _b_runner_open(acct.positions[sym])
                    # the clock time of the flatten, so a reader can see 13:00 on an early close
                    # rather than being told 15:50 happened on a session that ended at 13:00
                    extra["flatten_at"] = cand.hhmm(i)
                    trade = acct.close(sym, px, i, kind, False, i, extra=extra)
                    res.trades.append(trade)
                    if kind == "quote-defect":
                        res.quote_defect_exits = getattr(res, "quote_defect_exits", 0) + 1
                    if src != "bid":
                        res.no_bid_exits = getattr(res, "no_bid_exits", 0) + 1
                    log("flat_1550", i, book=spec.name, symbol=sym, price=px,
                        price_source=src, exit_kind=kind, quote_defect=defect or None)

        if rt_watches is not None:
            _rt_step(i, seen, mk)

        # ---- entries, at the close of bar i, last. An entry decided at this close sees the daily
        # stop this bar crossed and the slot this bar freed.
        if sig.ENTRY_FIRST_I <= i <= entry_last:
            candidates = []
            for sym in symbols:
                bars = seen[sym]
                if i >= len(bars) or bars[i] is None:
                    continue
                base_ok, checks, _why = sig.evaluate(sym, bars, i, series[sym], history, None,
                                                     qqq_bars, _is_halted(sym, i), bar_only=True)
                if not base_ok:
                    continue
                # the owner's decision, 2026-12-12: the decision is the candle close plus the latency, and
                # the quote is the last one at or before that instant. Live, the candle arrives
                # seconds after it closes and the ask has already moved on a breakout.
                at_send = day_open + timedelta(seconds=entry_window_start_s(i, latency_s))
                try:
                    quote = qs.snapshot(source, sym, at_send)
                    quote = qs.check(quote, at_send)
                except (qs.NoQuote, qs.StaleQuote, qs.CrossedQuote) as e:
                    log("entry_refused", i, symbol=sym, reason=type(e).__name__, detail=str(e),
                        checks=checks)
                    continue
                ok, checks, why = sig.evaluate(sym, bars, i, series[sym], history, quote,
                                               qqq_bars, _is_halted(sym, i))
                if not ok:
                    log("entry_refused", i, symbol=sym, reason=why, checks=checks)
                    continue
                edge = sig.gain_from_open(bars, i) - (sig.gain_from_open(qqq_bars, i) if qqq_bars else 0.0)
                candidates.append((edge, sym, quote, checks))
            candidates.sort(key=lambda c: (-c[0], c[1]))

            for edge, sym, quote, checks in candidates:
                if tradable is not None and sym not in tradable:
                    continue
                for spec in books:
                    acct = accounts[spec.name]
                    if BOOK_FILTERS.get(spec.name) == "in_play" and in_play is not None and sym not in in_play:
                        continue
                    if spec.name in no_k:
                        continue
                    can, why = acct.can_enter(sym, i, mk)
                    if not can:
                        continue
                    lim = books_mod.entry_limit(quote.ask, widened=spec.widened)
                    lifetime = res.entry_window_s
                    # the span, not the single minute: the cancel is 10 s into minute i+1 and
                    # §9's 60 s from it reaches 10 s into minute i+3
                    path = source.path_span(sym, i + 1, i + 3)
                    if fill_model == "ask":
                        # The model item 23 removes: buy the ask outright, always filled, at the
                        # price the decision saw. Kept only to measure what it flattered.
                        rec = {"filled": True, "fill_price": quote.ask, "fill_t": (i + 1) * 60.0,
                               "returned_within_60s": None, "first_ask_after_cancel": None,
                               "ask_at_send": quote.ask, "limit": lim["limit"],
                               "fill_how": "ask_model", "ask_at_arrival": quote.ask}
                    else:
                        # R3: the order reaches the book when the DECISION happens - the candle close
                        # plus the latency the decision quote was read at - not at the candle close.
                        # Starting it earlier let a name fill on an ask that traded in the two seconds
                        # before the engine could have sent anything.
                        # EA-20: the order meets the quote standing when the broker has it; the
                        # decision quote stands until the path replaces it
                        send_s = entry_window_start_s(i, latency_s)
                        rec = books_mod.rest_against_path(path, lim["limit"], send_s, lifetime,
                                                          arrival_s=arrival_s, prior_ask=quote.ask)
                    from .. import signals as _live
                    entry = {"book": spec.name, "symbol": sym, "i": i, "minute": i + 1,
                             "open_late_minute": late_open_minute(bars),
                             "ask": quote.ask, "limit": lim["limit"], "offset": lim["offset"],
                             "offset_cents": lim["offset_cents"], "offset_bps": lim["offset_bps"],
                             "below_33_33": lim["below_33_33"], "filled": rec["filled"],
                             "fill_price": rec["fill_price"], "fill_t": rec["fill_t"],
                             "returned_within_60s": rec["returned_within_60s"],
                             "first_ask_after_cancel": rec["first_ask_after_cancel"],
                             "cancel_t": rec.get("cancel_t"),
                             "fill_how": rec.get("fill_how"),
                             "ask_at_arrival": rec.get("ask_at_arrival"),
                             "arrival_s": res.arrival_s,
                             "edge_vs_qqq": edge}
                    rec2 = None
                    if spec.exits == "B":
                        # B5: live sends B's second half as its own order once the broker has the
                        # first (monday/accounts.py `enter`): the second send is the first's arrival,
                        # its quote age is tested again there against second_half_max_quote_age_sec,
                        # and it rests against the path from its own arrival for its own window.
                        rec2 = _second_half(rec, quote, day_open, path, lim["limit"],
                                            entry_window_start_s(i, latency_s), lifetime, arrival_s,
                                            fill_model)
                        entry["second_half"] = {k: rec2.get(k) for k in (
                            "filled", "fill_price", "fill_t", "fill_how", "send_s",
                            "age_at_send_s", "limit_s", "refused_stale_at_send")}
                    res.entries.append(entry)
                    if rt_watches is not None and spec.name == retest_mod.BASE_BOOK:
                        # a V4 signal: V7 watches it with V4's share count and V4's stop. When V4
                        # did not fill they are V4's own rule applied to V4's limit (§8.8).
                        _base = rec["fill_price"] if rec["filled"] else lim["limit"]
                        _atr = (rolling_atr(sym, i) if spec.stop_mode == "atr" else
                                (atr.get(sym) if isinstance(atr, dict) else atr))
                        _w = retest_mod.new_watch(
                            day, sym, i, series[sym].at(i)["orh"], rec["filled"],
                            acct.size(_base, mk),
                            books_mod.stop_for(spec, books_mod.paid_price(_base), atr=_atr, k=k))
                        _w["v4_limit"] = lim["limit"]
                        _w["v4_fill_price"] = rec["fill_price"] if rec["filled"] else None
                        rt_watches.append(_w)
                    second_filled = bool(rec2 and rec2.get("filled"))
                    if not rec["filled"]:
                        log("entry_unfilled", i, book=spec.name, symbol=sym, limit=lim["limit"],
                            ask=quote.ask, offset_cents=lim["offset_cents"],
                            returned_within_60s=rec["returned_within_60s"],
                            second_half_filled=second_filled if rec2 is not None else None)
                        if not second_filled:
                            continue
                    price = rec["fill_price"] if rec["filled"] else rec2["fill_price"]
                    shares = acct.size(price, mk)
                    if shares <= 0:
                        continue
                    if spec.exits == "B" and shares >= 2:
                        # the two halves, each filled on its own and levelled from its own fill
                        n1 = int(shares) // 2
                        n2 = int(shares) - n1
                        p1 = rec["fill_price"] if rec["filled"] else None
                        p2 = rec2["fill_price"] if second_filled else None
                        s1 = books_mod.stop_for(spec, books_mod.paid_price(p1)) if p1 else None
                        s2 = books_mod.stop_for(spec, books_mod.paid_price(p2)) if p2 else None
                        target = books_mod.target_for(spec, books_mod.paid_price(p1)) if p1 else None
                        pos = acct.open(sym, price, shares, s1 or s2, target, i + 1,
                                        meta=dict(lim, fill_t=(rec.get("fill_t") if p1 else
                                                               rec2.get("fill_t")),
                                                  fill_t2=rec2.get("fill_t") if p2 else None),
                                        bar=i, halves=((n1 if p1 else 0, p1, s1),
                                                       (n2 if p2 else 0, p2, s2)))
                        log("entry_filled", i, book=spec.name, symbol=sym, limit=lim["limit"],
                            ask=quote.ask, offset_cents=lim["offset_cents"],
                            offset_bps=round(lim["offset_bps"], 4), stop=pos["stop"],
                            target=pos["target"], shares=pos["shares"], risk=pos["risk"],
                            first_half={"shares": n1, "fill": p1, "stop": s1} if p1 else None,
                            second_half={"shares": n2, "fill": p2, "stop": s2} if p2 else None)
                        continue
                    if not rec["filled"]:
                        # one share cannot be halved: the single order is the first, and it did not fill
                        continue
                    if spec.stop_mode == "atr":
                        # the rolling ATR at this decision, not the day's constant
                        atr_sym = rolling_atr(sym, i)
                    else:
                        atr_sym = atr.get(sym) if isinstance(atr, dict) else atr
                    # the owner's decision, 2026-12-12: the levels are computed from the price actually
                    # paid, not from the decision ask. Logged with the ask and the fill so the cost of
                    # the choice stays visible.
                    paid = books_mod.paid_price(price)
                    stop = books_mod.stop_for(spec, paid, atr=atr_sym, k=k)
                    target = books_mod.target_for(spec, paid)
                    # the fill's own moment, so the fill minute's stop reads only later quotes (§7.8)
                    acct.open(sym, price, shares, stop, target, i + 1,
                              meta=dict(lim, fill_t=rec.get("fill_t")), bar=i)
                    if rt_watches is not None and spec.name == retest_mod.BASE_BOOK:
                        _w = rt_watches[-1]
                        _w["v4_entry_id"] = acct.positions[sym]["entry_id"]
                        _w["shares"], _w["stop"] = int(shares), stop
                    log("entry_filled", i, book=spec.name, symbol=sym, limit=lim["limit"],
                        ask=quote.ask, offset_cents=lim["offset_cents"],
                        offset_bps=round(lim["offset_bps"], 4), stop=stop, target=target,
                        shares=shares, risk=(price - stop) * shares)

    # M1 (§8.2, §9.1): a missed position follows B's exits through the same recorded quotes the
    # replayed B reads, so its candle exits wait on §7.12's quote defect only where the tape has one
    from . import missed as _missed
    _tracked = {}
    for e in res.entries:
        first = e.get("first_ask_after_cancel")
        if _missed.filled_any(e) or first is None or not day_bars.get(e["symbol"]):
            continue
        sym, start = e["symbol"], e["i"] + 1
        key = (sym, start, first)
        if key not in _tracked:
            _q = _missed_quotes(source, sym, start, e.get("cancel_t"), day_open, latency_s,
                                _is_halted)
            _tracked[key] = (
                # MR10: A's side reads the same recorded quotes as B's (§8.2, §9.1)
                _missed.track_a_ambiguous(first, day_bars[sym], start, flat_i=flat_i, quotes=_q),
                _missed.track_b(first, day_bars[sym], start, flat_i=flat_i, quotes=_q))
        e["missed_a"], e["missed_b"] = _tracked[key]

    if rt_watches is not None:
        v4_by_id = {}
        for t in res.trades:
            if t["book"] == retest_mod.BASE_BOOK:
                v4_by_id[t.get("entry_id")] = v4_by_id.get(t.get("entry_id"), 0.0) + float(t["pnl"])
        for w in rt_watches:
            if w["outcome"] is None:
                w["outcome"] = "no_retest"       # the session ended inside the five candles
            w["v4_pnl"] = v4_by_id.get(w["v4_entry_id"], 0.0) if w["v4_entry_id"] else 0.0
        res.retest_rows = rt_watches

    res.decisions.sort(key=lambda d: (d["i"], d["kind"], d.get("book") or "", d.get("symbol") or ""))
    res.synthetic_path = synthetic
    return res


def _missed_quotes(source, sym, start, open_s, day_open, latency_s, is_halted):
    """Minute j's quote context for a missed position's B exits, read as the replayed B reads it.

    The leg bid at the trigger moment, the candle exit's bid at the candle close plus the latency
    (EA-24), the stop's recorded path - on the opening minute only after the cancel the missed
    position opens behind (§7.8) - and the halt. M1, §8.2, §9.1.
    """
    def ctx(j):
        bid, defect = _quote_at(source, sym, j, day_open, trigger=True)
        c_bid, c_defect = _quote_at_s(source, sym, entry_window_start_s(j, latency_s), day_open)
        return {"bid": bid, "quote_defect": defect, "candle_bid": c_bid, "candle_defect": c_defect,
                "stop_path": _stop_path(source, sym, j,
                                        after_s=(open_s if j == start else None)),
                "halted": bool(is_halted(sym, j))}
    return ctx


def _bid_at(source, sym, i, day_open, trigger=False):
    """The bid the tape holds for bar i, or None when it holds no quote.

    trigger=True asks for the bid inside the bar, which is where a stop or a floor triggers;
    trigger=False asks for the bid at the bar's close, which is where the 15:50 flatten happens.
    """
    return _quote_at(source, sym, i, day_open, trigger=trigger)[0]


def _second_half(rec, quote, day_open, path, limit, send_s, lifetime, arrival_s, fill_model):
    """B5: B's second order, as live sends it (monday/accounts.py `enter`).

    Live sends the second half once the broker has accepted the first, so its send is the first
    order's arrival; the decision quote's age is tested again at that send, against
    `second_half_max_quote_age_sec`, and a quote past it means no second order (the first keeps its
    own bracket). The second order rests at the same limit against the same path, from its own
    arrival, for the same window. The replay's own assumption, stated because the spec gives none:
    the first order's acceptance arrives back after the same delay it took to arrive.
    """
    send2 = float(send_s) + float(arrival_s)
    quote_s = (quote.exchange_ts - day_open).total_seconds() if quote.exchange_ts else None
    age = round(send2 - quote_s, 3) if quote_s is not None else None
    limit_s = books_mod.SECOND_HALF_MAX_QUOTE_AGE_S
    if age is not None and age > limit_s + 1e-9:
        return {"filled": False, "fill_price": None, "fill_t": None, "fill_how": None,
                "send_s": send2, "age_at_send_s": age, "limit_s": limit_s,
                "refused_stale_at_send": True}
    if fill_model == "ask":
        out = dict(rec)
    else:
        out = books_mod.rest_against_path(path, limit, send2, lifetime, arrival_s=arrival_s,
                                          prior_ask=quote.ask)
    out.update({"send_s": send2, "age_at_send_s": age, "limit_s": limit_s,
                "refused_stale_at_send": False})
    return out


def _stop_path(source, sym, i, after_s=None):
    """Bar i's recorded quotes, [(seconds, bid, ask, last), ...], for pricing a stop that bar i says
    traded (B1). Only quotes inside the minute itself, and on the fill bar only those after the fill
    (`after_s`, seconds since the open): a quote from before the position existed cannot be the bid
    its stop sold at (§7.8, §11.4). [] when the tape recorded none - the stop then fills at its
    level; None when the source has no per-minute path to read.
    """
    getter = getattr(source, "path", None)
    if getter is None:
        return None
    p = getter(sym, int(i))
    lo, hi = int(i) * 60.0, (int(i) + 1) * 60.0
    events = [e for e in (p.events if p is not None else ())
              if lo - 1e-9 <= e[0] < hi - 1e-9]
    if after_s is not None:
        events = [e for e in events if e[0] > float(after_s) + 1e-9]
    return events


def _quote_at_s(source, sym, seconds, day_open):
    """(bid, §7 defect reason) at `seconds` after the open: the moment an engine-sent exit trades."""
    at = day_open + timedelta(seconds=float(seconds))
    try:
        q = qs.snapshot(source, sym, at)
    except qs.CrossedQuote:
        return None, "crossed"
    except qs.StaleQuote:
        return None, "stale"
    except Exception:
        return None, "missing"
    if q is None or q.bid is None:
        return None, "missing"
    why = qs.defect(q, at)
    if why is not None:
        return None, why
    return float(q.bid), None


def _quote_at(source, sym, i, day_open, trigger=False):
    """(bid, §7 defect reason) for the moment an exit would trade at. bid is None when unusable.

    A quote is defective when it is missing, crossed, stale beyond 5 s or wider than 0.30% (§7).
    The reason is returned rather than swallowed: the report has to name it, and a stop priced at
    its level because the feed was broken must not look like a stop priced at the bid.
    """
    at = day_open + timedelta(seconds=(i if trigger else i + 1) * 60.0 + (0.5 if trigger else 0.0))
    try:
        q = qs.snapshot(source, sym, at)
    except qs.CrossedQuote:
        return None, "crossed"
    except qs.StaleQuote:
        return None, "stale"
    except Exception:
        return None, "missing"
    if q is None or q.bid is None:
        return None, "missing"
    why = qs.defect(q, at)
    if why is not None:
        return None, why
    return float(q.bid), None


def _exit_price(source, sym, i, close, day_open, trigger=False):
    """The price an exit actually gets: the bid when the tape has one, the bar close otherwise.

    A bar carries no bid, so a bar-only exit at the close is an upper bound. Counting the fallbacks is
    what keeps that honest instead of invisible.
    """
    bid = _bid_at(source, sym, i, day_open, trigger=trigger)
    if bid is not None:
        return bid, "bid"
    return close, "close-no-bid"


def _last_close_at_or_before(bars, i):
    """The close of the last bar at or before index `i`, or None. A missing minute is not a price."""
    if not bars:
        return None
    for j in range(min(int(i), len(bars) - 1), -1, -1):
        b = bars[j]
        if b is not None and b.get("c") is not None:
            return float(b["c"])
    return None


def _exit_price_q(source, sym, i, close, day_open, trigger=False):
    """(price, source, §7 defect reason) for an exit the engine itself sends.

    The daily stop and the 15:50 flatten never wait (§7): they sell at market now. With a usable
    quote that is the bid; with a defective one it is the bar's close, which is a modelled price and
    is labelled as one, and the exit is classed quote_defect rather than merged into the class it
    started in.
    """
    bid, defect = _quote_at(source, sym, i, day_open, trigger=trigger)
    if bid is not None:
        return bid, "bid", None
    return close, "close-no-bid", defect or "missing"


def _engine_exit_kind(kind, defect, src):
    """The class an engine-sent exit is reported under, and its extra fields.

    §7: a quote_defect exit sits on its own line, with its count and its result, and is not merged
    into the averages. So the class is replaced, not decorated, and the class it started in is kept
    beside it.
    """
    if defect:
        return "quote-defect", {"defect_of": kind, "defect_reason": defect,
                                 "quote_defect": True, "priced_without_quote": True}
    return kind, {}


def _b_runner_open(pos):
    """True when this position still holds account B's second half."""
    b = (pos or {}).get("b")
    return bool(b and b.get("h2_open"))




def run_day(day_bars, history, **kw):
    """The contract entry point (§13 items 16, 17; tests/contract/lookahead.py).

    Returns the day's decisions, each carrying "i", the index of the last completed bar the
    decision was made on. Any later bar is invisible: the replay reads only through the gate.
    """
    return simulate_day(kw.pop("day", "D0"), day_bars, history, **kw).decisions


# the ranking's denominator: a name is measured over this many sessions of its own history, and a
# name without that many does not rank at all. v04's vol_lookback_days.
LOOKBACK_SESSIONS = 20
# the benchmark the report compares against; it is quoted and never simulated
BENCHMARK = "QQQ"


def compute_baseline(history_by_day, day, symbols=None, lookback=LOOKBACK_SESSIONS):
    """The value used on `day` from the past alone: the `lookback`-session average traded value.

    Two rules, both load-bearing:
    - a session with no bars for a name is absent, not a zero: the pool grows across the five years
      (186 -> 189 -> 190 -> 191 as names list), so a zero would rank a name that did not trade;
    - a name ranks only when it has `lookback` sessions of its own history. A three-session average
      compared against twenty-session averages is two denominators presented as one, and it would let
      a mid-run listing outrank established names on three days of data.
    Changing `day` or any later day must not move it (acceptance item 17).
    """
    days = [d for d in sorted(history_by_day) if d < day][-lookback:]
    syms = symbols or sorted({s for d in days for s in history_by_day[d]})
    out, counts = {}, {}
    for s in syms:
        present = [history_by_day[d][s] for d in days if history_by_day[d].get(s)]
        counts[s] = len(present)
        out[s] = (round(sum(sig.tradable_value(b) for b in present) / len(present), 2)
                  if len(present) >= lookback else None)
    return out, counts


def compute_ranking(history_by_day, day, lookback=LOOKBACK_SESSIONS):
    """The tradable set and the in-play set for `day`, from prior sessions only."""
    values, counts = compute_baseline(history_by_day, day, lookback=lookback)
    # A2B-46: the benchmark is not a stock and cannot take one of the hundred slots. The store carries
    # QQQ bars, so it was ranked - highest traded value, first place - and `ranked[:100]` held QQQ plus
    # 99 stocks, while `simulate_day` simulates everything except QQQ: the hundredth stock by traded
    # value was excluded every day. §3 defines the top hundred from the stock pool.
    ranked = [s for s, v in sorted(values.items(), key=lambda kv: (-(kv[1] or 0), kv[0]))
              if v and s != BENCHMARK]
    tradable = set(ranked[:100])
    # names that traded but are held out of the ranking for want of history: carried into the report
    # so the rule's cost is visible rather than assumed small
    thin = sorted(s for s, n in counts.items() if 0 < n < lookback)
    relvol = {}
    days = [d for d in sorted(history_by_day) if d < day][-14:]
    for s in ranked:
        today_hist = [[b for b in history_by_day[d][s][:5] if b is not None]
                      for d in days if history_by_day[d].get(s)]
        today_hist = [bars for bars in today_hist if bars]
        if not today_hist:
            continue
        base = sum(sum(b["v"] for b in bars) for bars in today_hist) / len(today_hist)
        relvol[s] = base
    return {"values": values, "tradable": tradable, "ranked": ranked, "relvol_baseline": relvol,
            "sessions_seen": counts, "thin": thin, "removed": len(thin), "lookback": lookback}
