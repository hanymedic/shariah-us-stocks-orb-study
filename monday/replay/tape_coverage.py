#!/usr/bin/env python3
"""Does the tape hold a quote for every minute the replay will read? A check with no replay in it.

Why this exists: the tape holds quotes only for the minutes someone asked for. If that set and the
minutes the replay actually reads ever part company - a tape built before `splits.json` arrived, a
window that failed and whose symbols were still marked done, a rules change after the tape was
written - the replay refuses the entry with `no_quote` and the trade leaves the result, or prices the
exit at the level instead of the bid. A run cannot tell a session with nothing to do from a session
whose quotes never arrived.

So this gate re-derives, from the store and with the replay's own rule functions on the replay's own
inputs, every minute the replay will read a quote in, asks the tape whether it holds one, and writes
the pull list that makes the answer yes. It simulates nothing: no day, no book, no report, no
credentials.

    python3 -m monday.replay.tape_coverage --store data --tape data --all \
        --holdout-start 2025-12-12 --out coverage.json --pull-list-out pull.jsonl --require-zero

WHAT IT REQUIRES, AND WHY EACH ONE

    entry.decision   minute i, the signal bar: the quote is the last one at or before the decision
                     instant (the bar's close plus the declared latency), so with a few seconds of
                     latency it is the bar's own minute
    entry.fill       minute i + 1: the ask path the resting limit is tested against (§6)
    exit.<book>      minute j, the bar that book's exit triggers in: the bid the stop is sold at, and
                     for B the bid its runner sells at when a candle says to leave
    close.<book>     minute j + 1: the bid the daily stop and the flatten read at the bar's close
    cancel.window    minutes i + 2 and i + 3 for an entry that did not fill: the ask the missed
                     position opens at, and the 60 s that decides §9's returned/ran split. The
                     cancel happens 10 s into minute i + 1, so 60 s after it reaches 10 s into
                     minute i + 3; a tape minute is atomic, so i + 3 is required whole.

Every role is gated to zero: a missing quote in any of them is a number in the report that is not
the number the rules produce.

TWO PASSES, BECAUSE THE EXITS DEPEND ON THE FILL

Whether an entry filled, and at what price, is a fact about the tape. So the first pass can only
compute `entry.decision` and `entry.fill`; the exit and cancel requirements for a trade are computed
once its entry minutes are in the tape. The gate reports the count it could not yet compute as
`pending`, and a run whose `pending` is non-zero is not covered. In practice: run the gate, pull what
its list names, run it again. The second pass computes the rest, and the loop ends when every count
is zero.

The gate over-asks on purpose in one place: it assumes an entry at every qualifying minute, while the
live run may skip one for a full slot, a cooldown or the daily stop. A requirement that is too large
costs a few quotes; one that is too small costs a number.
"""
import argparse
import json
import os
import sys

from . import books as books_mod
from . import corporate
from . import signals as sig
from . import engine as _engine
from .quote_source import RecordedPath

DECISION = "entry.decision"
FILL = "entry.fill"
CANCEL = "cancel.window"

ROLE_WHY = {
    DECISION: "the signal bar's own minute: the quote the decision reads",
    FILL: "the minute after it: the ask path the resting limit is tested against (§6)",
    CANCEL: "the ask a cancelled entry reopens at, and the 60 s that decides §9's split",
}

HOLDOUT_DEFAULT = "2025-12-12"
# where the fetcher records a minute it asked for and got nothing in: {symbol: {minute: attempts}}
EMPTY_DIR = "tape-empty"
# EA-34: the owner's "empty after 2 retries" is the first attempt plus two retries, three in all
RETRY_AFTER = 3
# EA-34 and SPEC §11.11: the owner's ceilings on what cannot be obtained. Above either share the gate
# fails and the owner decides: 1% of the trades that touch an empty minute, and 0.5% of the minutes the
# gate requires. The minutes ceiling was 0.1% until the owner moved it on 14 December 2026; 0.5% is the
# one in force, and the document states it from these constants (M2-C4).
BLANK_TRADES_CEILING = 0.01
BLANK_MINUTES_CEILING = 0.005
# the empty note records WHY a minute has no quote. A window that stopped at the page cap, or was
# refused, was never answered, so it is not an empty minute and the gate must keep asking for it.
# A note written before this distinction existed carries no reason and cannot be trusted: it may be
# recording a capped window as an empty answer, which is the hole it was written in.
REASON_NO_ROWS = "no_rows"
REASON_CAPPED = "capped"
REASON_REFUSED = "refused"
REASON_UNRECORDED = "unrecorded"
ROLE_ORDER = (DECISION, FILL, CANCEL)
# the resting order is accepted at the start of minute i+1 and cancelled 10 s later; the window that
# decides §9's returned/ran split is the 60 s after the cancel, which reaches 10 s into minute i+3
CANCEL_MINUTES = (2, 3)


def exit_role(book):
    return "exit.%s" % book


def close_role(book):
    return "close.%s" % book


def tape_minutes(tape_day):
    """{symbol: {minute: quote count}} for one day of the tape, without building quote paths."""
    out = {}
    for sym, per in (tape_day or {}).items():
        mins = {}
        for m, evs in (per or {}).items():
            if evs:
                mins[int(m)] = len(evs)
        out[sym] = mins
    return out


def span_path(tape_day, sym, first, last):
    """A recorded path over minutes `first`..`last` from the day's raw tape, or None."""
    per = (tape_day or {}).get(sym) or {}
    events = []
    for m in range(int(first), int(last) + 1):
        for e in per.get(str(m)) or per.get(m) or ():
            events.append(tuple(e))
    if not events:
        return None
    return RecordedPath(sorted(events, key=lambda e: e[0]), None)


def session_bounds(day_bars, session_end_i=None):
    """(close bar, flatten bar) for the day, derived the way the engine derives them.

    M2-C2 (§11.6, A2B-49): when the calendar names the day, the close is the calendar's, whatever the
    tape holds; the last bar is the fallback only for a day the calendar does not name. The gate kept
    `min(calendar, last bar, 389)` after the engine dropped it, so on a day whose bars stop early it
    required quotes for an earlier flatten and an earlier entry deadline than the run uses.
    """
    last_bar = max((int(b["i"]) for bars in day_bars.values() for b in bars if b is not None),
                   default=int(sig.SESSION_CLOSE_I))
    close_i = min(int(session_end_i) if session_end_i is not None else int(last_bar),
                  int(sig.SESSION_CLOSE_I))
    return close_i, max(0, close_i - int(sig.FLATTEN_BEFORE_CLOSE_MIN))


def entry_minutes(symbol, bars, history, qqq_bars, flat_i):
    """The minutes the replay will evaluate an entry at: conditions 1-6 under the final rules.

    The same call the engine's prefilter makes (sig.evaluate with bar_only=True), so the set cannot
    drift from the replay's by being re-implemented here. Conditions 1-6 only: condition 7 and the
    ask half of condition 1 need the quote, which is the thing being checked.
    """
    series = sig.Series(bars)
    out = []
    top = min(int(sig.entry_last_i(flat_i)), int(flat_i))
    for i in range(int(sig.ENTRY_FIRST_I), top + 1):
        ok, _checks, _why = sig.evaluate(symbol, bars, i, series, history, None, qqq_bars,
                                         bar_only=True)
        if ok:
            out.append(i)
    return out


def entry_requirement(day_bars, history, qqq_bars, flat_i):
    """{symbol: {minute: role}} for the entry reads, from bars alone. No tape needed."""
    out = {}
    for sym in sorted(day_bars):
        if sym == "QQQ":
            continue
        bars = day_bars[sym]
        reads = {}
        for i in entry_minutes(sym, bars, {sym: (history.get(sym) or [])}, qqq_bars, flat_i):
            reads[i] = DECISION
            reads[i + 1] = FILL
        if reads:
            out[sym] = reads
    return out


def decision_ask(tape_day, sym, i, latency_s=0.0):
    """The ask the decision reads: the last quote at or before the bar's close plus the latency.

    The same two-minute lookup the engine's snapshot makes (its own minute first, then the one
    before), so the limit this gate computes is the limit the run computes.
    """
    at = _engine.entry_window_start_s(i, latency_s)
    minute = int(at // 60)
    per = (tape_day or {}).get(sym) or {}
    for m in (minute, minute - 1):
        events = per.get(str(m)) or per.get(m) or ()
        best = None
        for e in events:
            if e[0] <= at + 1e-9 and e[2]:
                best = e
        if best is not None:
            return float(best[2])
    return None


def fill_outcomes(tape_day, sym, i, latency_s=0.0, arrival_s=None, window_s=10.0):
    """(standard, widened) fill records for a signal at bar i, from the tape, or None.

    The limit, the window and the fill come from books.rest_against_path, the same function the
    engine calls, started at the engine's own window start: there is one implementation of §6's
    fill rule and this is not a second one. The path spans minutes i+1..i+3 so the 60 s after a
    cancel is the 60 s, not the rest of a minute.

    Both offsets are computed, always, and neither is allowed to stand for the other: V5 fills on
    the widened offset where the standard books cancel, so a single record would drop one side's
    requirement. A book reads the record its own `widened` flag names.

    arrival_s: the send-to-broker delay the run uses (EA-20); the decision ask stands at arrival
    until the path replaces it. None is the reading before EA-20.

    window_s: the order's lifetime, §9.3's 10 s or 20 s (M2-C3). It was fixed at 10 s, so under the
    20 s lever an entry that fills between 10 s and 20 s was read here as cancelled.
    """
    ask = decision_ask(tape_day, sym, i, latency_s)
    if ask is None:
        return None
    path = span_path(tape_day, sym, i + 1, i + 3)
    start_s = _engine.entry_window_start_s(i, latency_s)
    out = []
    for widened in (False, True):
        lim = books_mod.entry_limit(ask, widened=widened)
        if path is None:
            rec = dict(filled=False, ask=ask, limit=lim["limit"], fill_price=None)
        else:
            rec = dict(books_mod.rest_against_path(path, lim["limit"], start_s, float(window_s),
                                                   arrival_s=arrival_s, prior_ask=ask),
                       ask=ask, limit=lim["limit"])
        rec["widened"] = widened
        out.append(rec)
    return tuple(out)


def fill_record(tape_day, sym, i, latency_s=0.0, arrival_s=None, window_s=10.0):
    """The standard book's record for a signal at bar i, or None when the decision ask is absent."""
    outs = fill_outcomes(tape_day, sym, i, latency_s, arrival_s, window_s)
    return None if outs is None else outs[0]


def exit_reads(bars, entry_i, fill_price, spec, flat_i, atr=None, k=None):
    """{minute: role} the engine reads a quote in for this trade's exit, under this book's rule.

    The trigger reads the bar (a stop is bar["l"] <= level, a target bar["h"] >= level + 1 c), so no
    quote is needed to trigger. What needs one is the bid at the bar the exit lands in - the stop is
    sold at it, and B's runner sells at market on it - and the bid at the bar's close, which is the
    next minute, where the daily stop and the flatten read. The rules are books' own functions; only
    the loop is here, and a test checks this asks for every minute the engine really reads.
    """
    paid = books_mod.paid_price(fill_price)
    pos = {"entry": paid, "fill_price": fill_price, "shares": 2.0, "entry_slip": 0.0,
           "stop": books_mod.stop_for(spec, paid, atr=atr, k=k),
           "target": books_mod.target_for(spec, paid) if spec.exits != "hold" else None,
           "floor": None, "trail": spec.trail, "hwm": paid,
           "entry_minute": entry_i, "entry_bar": entry_i, "meta": {}}
    if spec.exits == "B":
        pos["b"] = {"h1": 1.0, "h2": 1.0, "h1_open": True, "h2_open": True,
                    "runner_stop": None, "wait": None}
    series = sig.Series(bars)
    reads = {}
    for j in range(int(entry_i) + 1, int(flat_i) + 1):
        bar = bars[j] if j < len(bars) else None
        if bar is None:
            continue
        if spec.exits == "B":
            at = series.at(j)
            # EA-31: the walk assumes the quote is there (the gate is what makes it so), so a
            # runner candle exit lands on the candle that says to leave, as the engine reads it
            outs = books_mod.b_exits_for_bar(bar, pos, j, {
                "bid": bar["c"], "quote_defect": None, "policy": "stop_first",
                "candle_bid": bar["c"], "candle_defect": None,
                "ema9": at.get("ema9"), "vwap": at.get("vwap"), "halted": False})
        else:
            one = books_mod.exit_for_bar(bar, pos, "stop_first")
            outs = [one] if one else []
        if outs:
            reads.setdefault(j, exit_role(spec.name))
            reads.setdefault(j + 1, close_role(spec.name))
            # EA-31: B's first exit is usually half one's target; the runner is still open and
            # every minute it can leave in is read too, so keep walking until no share is left
            b = pos.get("b")
            if not (spec.exits == "B" and b and (b["h1_open"] or b["h2_open"])):
                return reads
        if pos.get("trail"):
            books_mod.update_trail(pos, bar)
    reads.setdefault(int(flat_i), exit_role(spec.name))
    reads.setdefault(int(flat_i) + 1, close_role(spec.name))
    return reads


def cancel_reads(i):
    """{minute: role} for a cancelled entry: the reopen ask and the 60 s after the cancel."""
    return {int(i) + m: CANCEL for m in CANCEL_MINUTES}


def load_empty(tape_dir, day):
    """{symbol: {minute: {attempts, reason}}}: the minutes the fetcher asked for and got no quote in.

    Two shapes are read. The versioned one records why a minute is empty. The old flat one
    (`{symbol: {minute: attempts}}`) records no reason at all: it was written by a fetcher that
    called a page-capped window an empty answer, so its entries are marked unrecorded and the gate
    treats them as never pulled rather than as answered.
    """
    if not tape_dir:
        return {}
    p = os.path.join(tape_dir, EMPTY_DIR, "%s.json" % day)
    if not os.path.exists(p):
        return {}
    return load_empty_from(json.load(open(p)))


def load_empty_from(doc):
    """The same view, from a note already parsed (a test's fixture, or a migrated file)."""
    doc = doc or {}
    if not isinstance(doc, dict):
        return {}
    versioned = "empty" in doc or "failed" in doc
    out = {}
    if versioned:
        for section, default_reason in (("empty", REASON_NO_ROWS), ("failed", REASON_CAPPED)):
            for sym, per in (doc.get(section) or {}).items():
                for m, rec in (per or {}).items():
                    if isinstance(rec, dict):
                        # a row that carries the reason field with null was written by the pre-fix
                        # path or migrated from it: unrecorded, never the section's default
                        reason = (rec.get("reason") or REASON_UNRECORDED
                                  if "reason" in rec else default_reason)
                        attempts = int(rec.get("attempts") or 0)
                    else:                       # a versioned file with an old row inside it
                        reason, attempts = REASON_UNRECORDED, int(rec or 0)
                    out.setdefault(sym, {})[int(m)] = {"attempts": attempts, "reason": reason}
        return out
    # a pre-fix note: attempts and nothing else, so nothing here says the feed was ever asked
    for sym, per in doc.items():
        for m, attempts in (per or {}).items():
            out.setdefault(sym, {})[int(m)] = {"attempts": int(attempts or 0),
                                               "reason": REASON_UNRECORDED}
    return out


def empty_verdict(note):
    """'blank' (asked three times, nothing there) or 'gap' (not answered), and the reason why.

    Only a recorded `no_rows` after the retry count is an empty answer. A capped or refused window
    was never answered, and a pre-fix note that records no reason cannot be told from one of those,
    so both stay gaps: they go back on the pull list.
    """
    if not note:
        return "gap", None
    reason = note.get("reason")
    attempts = int(note.get("attempts") or 0)
    if reason == REASON_NO_ROWS:
        return ("blank", reason) if attempts >= RETRY_AFTER else ("gap", reason)
    return "gap", reason or REASON_UNRECORDED


def note_settled(note, *minutes):
    """True when every minute named is answered in the notes: no_rows after the retry count.

    A decision reads the ask at its own minute and, when that minute holds no quote at or before
    the decision instant, the minute before it. When both are recorded empty after RETRY_AFTER
    attempts, the tape silence is the market's, not a read still to come, and the blank ceiling
    covers it like any other minute that came back empty.
    """
    for m in minutes:
        n = (note or {}).get(str(m)) or (note or {}).get(m) or {}
        if n.get("reason") != REASON_NO_ROWS:
            return False
        if int(n.get("attempts") or 0) < RETRY_AFTER:
            return False
    return True


def check_day(day, day_bars, history, qqq_bars, tape_day, flat_i=None, books=None, atr=None,
              k=None, latency_s=0.0, empty=None, arrivals=None, windows=None):
    """One day: every minute the replay reads, what the tape lacks, and what cannot be known yet.

    day_bars and history are the replay's own inputs (the caller gets them from per_day_inputs), so
    the conditions, the window, the stop and the target are the run's and not a copy of them.

    arrivals: the order-arrival delays the runs will use (EA-20). The requirement is the union over
    them, so one tape serves the headline run and the 0 / 250 / 500 ms sensitivity runs alike: a
    signal that fills on arrival in one and waits or cancels in another needs both sets of minutes.

    windows: the order lifetimes the runs may use, §9.3's 10 s and 20 s (M2-C3). The requirement is
    the union over them too, for the same reason: an entry that fills only at 20 s is a trade in a
    20 s run and a cancel in a 10 s run, and each needs its own minutes.
    """
    if arrivals is None:
        arrivals = tuple(getattr(_engine, "ORDER_ARRIVAL_SENSITIVITY_S", (None,)))
    if windows is None:
        windows = tuple(getattr(_engine, "ENTRY_WINDOWS_ALLOWED", (10.0,)))
    books = books or books_mod.all_books()
    if flat_i is None:
        flat_i = session_bounds(day_bars)[1]
    have = tape_minutes(tape_day)
    entry_req = entry_requirement(day_bars, history, qqq_bars, flat_i)
    empty = empty or {}
    rows = []          # every required (symbol, minute, role)
    gaps = []          # required, not pulled at all: must be zero
    blank = []         # asked three times and still no quote: recorded, gated only by the ceiling
    pending = 0        # requirements that cannot be computed until the entry minutes are in the tape
    pending_blank = 0  # of those, the ones the notes already answer: empty after RETRY_AFTER
    n_qual = 0
    trades = 0         # entry decisions that fill in at least one book under some arrival (EA-34)
    trades_blank = 0   # of those, the ones with a required minute that came back empty
    untrusted = 0      # minutes whose only note is a pre-fix one: cannot be read as empty answers
    unanswered = 0     # minutes a capped or refused window left unasked
    for sym in sorted(entry_req):
        bars = day_bars[sym]
        mins = have.get(sym) or {}
        note = empty.get(sym) or {}
        reads = {}     # minute -> set of roles: a minute can be a cancel minute and a close read

        def require(minute, role, need=None, reads=reads):
            """Record a required minute, and add it to `need`, the set of ONE decision's minutes.

            M2-C1: `need` is passed on every call, never captured. A helper re-bound inside the loop
            with the previous decision's set as its default wrote a later decision's minutes into the
            earlier trade's set, so that trade was counted as touching a blank minute it never reads.
            """
            reads.setdefault(int(minute), set()).add(role)
            if need is not None:
                need.add(int(minute))

        for m, role in entry_req[sym].items():
            require(m, role)
        n_qual += sum(1 for r in entry_req[sym].values() if r == DECISION)
        per_trade = []     # (minutes this decision needs, whether it fills anywhere)
        for i in sorted(i for i, r in entry_req[sym].items() if r == DECISION):
            all_outs = [fill_outcomes(tape_day, sym, i, latency_s, arr, win)
                        for arr in arrivals for win in windows]
            if any(o is None for o in all_outs):
                # the minute the decision ask is read from is a real requirement: without it the
                # decision can never be computed, and a requirement nobody records is a minute the
                # fetcher is never asked for, so the day stays pending forever
                dminute = int(_engine.entry_window_start_s(i, latency_s) // 60)
                require(dminute, DECISION)              # this decision's own set is built below
                # the gate honours the notes everywhere else, so it honours them here. decision_ask
                # reads the decision minute and then the minute before it: when the decision minute
                # holds no quote at or before the instant, the fallback is the minute before, so
                # that is the one that must be answered. A minute asked RETRY_AFTER times and found
                # empty is an answer, and the blank ceiling covers it.
                evs = (tape_day.get(sym) or {}).get(str(dminute)) or \
                    (tape_day.get(sym) or {}).get(dminute) or ()
                if evs:
                    settled = note_settled(note, dminute - 1)
                else:
                    settled = note_settled(note, dminute, dminute - 1)
                if settled:
                    # PB (SPEC §11.11, decision 31): an unobtainable minute is a blank row under the
                    # ceiling, not a pending trade. Every minute the decision ask reads and the notes
                    # answer empty is a required row, so it counts in the minutes share, and the
                    # decision is a trade that touches a blank minute, so it counts in the trades
                    # share. It used to be counted in `pending_blank` and nowhere else.
                    pending_blank += 1
                    read = [dminute - 1] if evs else [dminute, dminute - 1]
                    for m in read:
                        require(m, DECISION)
                    per_trade.append((set(read), True))
                else:
                    pending += 1
                continue
            need = {int(i), int(i) + 1}
            filled_any = False
            for standard, widened in all_outs:
                for spec in books:
                    rec = widened if getattr(spec, "widened", False) else standard
                    filled_any = filled_any or bool(rec["filled"])
                    if not rec["filled"]:
                        # this book does not trade here, so its cancel window is required - and
                        # that is true even when the other offset filled, which is why both are
                        # computed
                        for m, role in cancel_reads(i).items():
                            require(m, role, need)
                        continue
                    a = atr.get(sym) if isinstance(atr, dict) else atr
                    for m, role in exit_reads(bars, i, rec["fill_price"], spec, flat_i,
                                              atr=a, k=k).items():
                        require(m, role, need)
            per_trade.append((need, filled_any))
        empties = empty.get(sym) or {}
        blank_here = set()
        for m in sorted(reads):
            roles = sorted(reads[m], key=_role_key)
            rows.append({"day": str(day), "symbol": sym, "minute": int(m), "role": roles[0],
                         "roles": roles,
                         "retry": int((empties.get(int(m)) or {}).get("attempts") or 0)
                                  >= RETRY_AFTER})
            if int(m) in mins:
                continue
            row = {"day": str(day), "symbol": sym, "minute": int(m), "role": roles[0],
                   "roles": roles}
            verdict, why = empty_verdict(empties.get(int(m)))
            if verdict == "blank":
                blank.append(row)          # asked three times, and the tape holds nothing there
                blank_here.add(int(m))
            else:
                gaps.append(row)           # never pulled, or never answered
                if why == REASON_UNRECORDED:
                    untrusted += 1
                elif why in (REASON_CAPPED, REASON_REFUSED):
                    unanswered += 1
        for need, filled_any in per_trade:
            if filled_any:
                trades += 1
                if need & blank_here:
                    trades_blank += 1
    return {"day": str(day), "qualifying_minutes": n_qual, "reads": len(rows),
            "trades": trades, "trades_blank": trades_blank,
            "gaps": gaps, "blank": blank, "pending": pending,
            "pending_blank": pending_blank, "rows": rows,
            "untrusted_empty": untrusted, "unanswered_empty": unanswered}


def _role_key(role):
    """A stable order for a minute's roles, so the row's `role` does not move between runs."""
    if role in ROLE_ORDER:
        return (0, ROLE_ORDER.index(role), "")
    return (1, 0, role)


def day_inputs(store, day, splits):
    """The replay's own inputs for one day: bars, adjusted history, QQQ, ATR, k.

    per_day_inputs is the function the run itself calls, so the ranking's lookback, the adjusted
    twenty sessions behind condition 5 and the ATR calibration are the run's and not a copy.
    """
    from . import cli as cli_mod
    day_bars, history, _rank, atr, k, _cal = cli_mod.per_day_inputs(store, day, splits)
    return day_bars, history, day_bars.get("QQQ"), atr, k


def load_tape_day(tape_dir, day):
    if not tape_dir:
        return None
    for p in (os.path.join(tape_dir, "tape", "%s.json" % day),
              os.path.join(tape_dir, "%s.json" % day)):
        if os.path.exists(p):
            return json.load(open(p))
    return None


def run(store_dir, tape_dir=None, days=None, allow_no_calendar=False, shard=None, log=None,
        max_rows=20000, holdout_start=None, pull_list_path=None, books=None, seal_dir=None,
        rules_path=None):
    """Every day asked for, without simulating any of them.

    holdout_start: while the seal is closed, a day on or after it is refused, not dropped. The gate
    covers the development window; the holdout is covered as the first step of the opening run, by
    this same command with the seal open, and never before.

    seal_dir: M2-C5 (§11.5, B2) - the seal is the data root's, so the store's own seal is the one read,
    always. A seal_dir that is not the store is checked against it and refused when it disagrees (or
    when the store holds none); it is never read instead. H-2: once the data root's seal records an
    authorized unseal, holdout days are gated like any other, because the run after the unseal
    replays them and refuses without a document that covers them.

    rules_path: M2-C6 - the run's rules, for the declared decision latency (cli.declared_latency, the
    same reader the replay uses). Without it the code default is used, and the document says which.
    """
    from . import cli as cli_mod
    log = log or (lambda *a: None)
    latency_s, latency_source = cli_mod.declared_latency(rules_path)
    store = cli_mod.Store(store_dir)
    splits = cli_mod.load_splits(store)
    books = books or books_mod.all_books()
    days = list(days if days is not None else store.days)
    # C2: the boundary comes from the seal when one exists; an argument that disagrees is refused
    from . import holdout as _holdout
    if seal_dir:
        _holdout.refuse_stray(seal_dir, store_dir)
    seal_home = store_dir
    holdout_start = _holdout.require_boundary(seal_home, holdout_start, fallback=HOLDOUT_DEFAULT)
    unsealed = _holdout.is_unsealed(seal_home)
    sealed = [d for d in days if holdout_start and str(d) >= str(holdout_start)]
    if holdout_start:
        if sealed and not unsealed:
            raise HoldoutNotCovered(
                "%d day(s) at or after %s were asked for, starting with %s. The coverage gate runs "
                "on the development window; the holdout is covered as the first step of the opening "
                "run, with the seal open. Pass --holdout-start to set the boundary, or --days to "
                "name development days."
                % (len(sealed), holdout_start, sealed[0]))
    if shard:
        k, n = int(shard[0]), int(shard[1])
        days = [d for i, d in enumerate(days) if i % n == k]
    ends = cli_mod.require_session_ends(store, days, allow_missing=allow_no_calendar)
    tape_dir = tape_dir or store_dir
    names = [b.name for b in books]
    doc = {"store": store_dir, "tape": tape_dir, "holdout_start": holdout_start,
           # H-2: whether this document covers sealed days, and on which seal record
           "holdout_unsealed": bool(unsealed), "holdout_days_asked": len(sealed),
           "seal_dir": seal_home,
           # M2-C6: the decision latency every requirement was computed with; the replay refuses a
           # document whose latency is not its own
           "latency_s": float(latency_s), "latency_source": latency_source,
           # M2-C3: the requirement is the union over these, so one tape serves every run of them
           "entry_windows_s": list(getattr(_engine, "ENTRY_WINDOWS_ALLOWED", (10.0,))),
           "arrivals_s": list(getattr(_engine, "ORDER_ARRIVAL_SENSITIVITY_S", ())),
           "days_asked": len(days), "days_checked": 0, "days": [],
           "days_without_tape": [], "days_without_bars": [],
           # MR11 (§11.5): the counts per day, so a report cut at the holdout boundary counts its
           # own days' minutes and not the whole document's
           "empty_by_day": {}, "gaps_by_day": {},
           "entry": {"qualifying_minutes": 0, "reads": 0, "gaps": 0, "pending": 0,
                     "pending_blank": 0,
                     "days_with_gaps": [], "rows": []},
           "cancel": {"reads": 0, "gaps": 0, "days_with_gaps": [], "rows": []},
           "books": {n: {"reads": 0, "gaps": 0, "days_with_gaps": [], "rows": []} for n in names},
           "roles": dict(ROLE_WHY, **{exit_role(n): "the bar %s's exit triggers in: the bid it "
                                                   "sells at" % n for n in names},
                         **{close_role(n): "the bar after it: the bid the daily stop and the "
                                           "flatten read for %s" % n for n in names}),
           "empty": {"count": 0, "rows": [], "roles": {}, "untrusted": 0, "unanswered": 0,
                     "trades": 0, "trades_blank": 0, "reads": 0},
           "pull_list": pull_list_path}
    pull = open(pull_list_path, "w") if pull_list_path else None
    try:
        for day in days:
            if not os.path.exists(os.path.join(store_dir, "bars", "%s.json" % day)):
                doc["days_without_bars"].append(str(day))
                continue
            day_bars, history, qqq, atr, k = day_inputs(store, day, splits)
            if not day_bars:
                doc["days_without_bars"].append(str(day))
                continue
            tape_day = load_tape_day(tape_dir, day)
            if tape_day is None:
                doc["days_without_tape"].append(str(day))
                tape_day = {}
            _close_i, flat_i = session_bounds(day_bars, ends.get(str(day)))
            empty = load_empty(tape_dir, day)
            r = check_day(day, day_bars, history, qqq, tape_day, flat_i=flat_i, books=books,
                          atr=atr, k=k, empty=empty, latency_s=float(latency_s))
            doc["days_checked"] += 1
            doc["days"].append(str(day))
            doc["entry"]["qualifying_minutes"] += r["qualifying_minutes"]
            doc["entry"]["pending"] += r["pending"]
            doc["entry"]["pending_blank"] += r["pending_blank"]
            for row in r["rows"]:
                if pull is not None:
                    pull.write(json.dumps(row, sort_keys=True) + "\n")
            for gap in r["gaps"]:
                role = gap["role"]
                if role in (DECISION, FILL):
                    bucket = doc["entry"]
                elif role == CANCEL:
                    bucket = doc["cancel"]
                else:
                    bucket = doc["books"].get(role.split(".", 1)[1])
                    if bucket is None:
                        continue
                bucket["gaps"] += 1
                doc["gaps_by_day"][str(day)] = doc["gaps_by_day"].get(str(day), 0) + 1
                if str(day) not in bucket["days_with_gaps"]:
                    bucket["days_with_gaps"].append(str(day))
                if len(bucket["rows"]) < max_rows:
                    bucket["rows"].append(gap)
            doc["empty"]["trades"] += r.get("trades") or 0
            doc["empty"]["trades_blank"] += r.get("trades_blank") or 0
            doc["empty"]["reads"] += r.get("reads") or 0
            doc["empty"]["untrusted"] += r.get("untrusted_empty") or 0
            doc["empty"]["unanswered"] += r.get("unanswered_empty") or 0
            for row in r["blank"]:
                doc["empty"]["count"] += 1
                doc["empty_by_day"][str(day)] = doc["empty_by_day"].get(str(day), 0) + 1
                doc["empty"]["roles"][row["role"]] = doc["empty"]["roles"].get(row["role"], 0) + 1
                if len(doc["empty"]["rows"]) < max_rows:
                    doc["empty"]["rows"].append(row)
            for row in r["rows"]:
                role = row["role"]
                if role in (DECISION, FILL):
                    doc["entry"]["reads"] += 1
                elif role == CANCEL:
                    doc["cancel"]["reads"] += 1
                else:
                    b = doc["books"].get(role.split(".", 1)[1])
                    if b is not None:
                        b["reads"] += 1
            log("%s  qualifying %d  reads %d  gaps %d  pending %d"
                % (day, r["qualifying_minutes"], r["reads"], len(r["gaps"]), r["pending"]))
    finally:
        if pull is not None:
            pull.close()
    for bucket in [doc["entry"], doc["cancel"]] + list(doc["books"].values()):
        bucket["rows_truncated"] = bucket["gaps"] > len(bucket["rows"])
    total_gaps = (doc["entry"]["gaps"] + doc["cancel"]["gaps"]
                  + sum(b["gaps"] for b in doc["books"].values()))
    doc["gaps_total"] = total_gaps
    doc["empty_total"] = doc["empty"]["count"]
    # EA-34: the owner's ceiling. Empty minutes do not stop the run below it; above it they do.
    e = doc["empty"]
    e["minutes_share"] = (e["count"] / float(e["reads"])) if e["reads"] else 0.0
    e["trades_share"] = (e["trades_blank"] / float(e["trades"])) if e["trades"] else 0.0
    e["minutes_ceiling"] = BLANK_MINUTES_CEILING
    e["trades_ceiling"] = BLANK_TRADES_CEILING
    e["over_ceiling"] = (e["minutes_share"] > BLANK_MINUTES_CEILING
                         or e["trades_share"] > BLANK_TRADES_CEILING)
    doc["verdict"] = "pass" if (total_gaps == 0 and doc["entry"]["pending"] == 0
                                and not e["over_ceiling"]) else "fail"
    doc["gate"] = ("Two counts, kept apart. `not pulled` must be zero before the run: entry, the "
                   "cancel window, and each book's exit and close reads. `empty after two retries` "
                   "(three attempts in all) does not stop the run below the owner's ceiling - %g%% "
                   "of required minutes and %g%% of trades (the minutes ceiling was 0.1%% before 14 "
                   "December 2026) - and fails it above: the fetcher asked "
                   "three times and "
                   % (100.0 * BLANK_MINUTES_CEILING, 100.0 * BLANK_TRADES_CEILING) +
                   "the tape holds nothing there, so the replay does what the spec says - an entry "
                   "with no quote is refused (§5), an exit is priced per §7 and counted in the "
                   "report's own no-quote line. Above the ceiling the owner decides. An empty note now says WHY: only `no_rows` after two retries "
                   "is an empty answer; `capped` or `refused` was never answered, and a note written "
                   "before the reason existed is treated the same way, so every minute the old "
                   "fetcher's page cap recorded as empty is pulled once more. A pending count means "
                   "the entry minutes were not in the tape "
                   "yet, so the exit and cancel requirements for those trades could not be computed: "
                   "run the gate again after pulling.")
    return doc


class HoldoutNotCovered(RuntimeError):
    """A coverage run that names a day in the sealed holdout."""


def summary_line(doc):
    """One paragraph a reader can act on, with the days to re-pull named."""
    parts = []
    if doc["entry"]["gaps"]:
        days = ", ".join(doc["entry"]["days_with_gaps"][:20])
        parts.append("%d entry minute(s) have no quote across %d day(s): %s"
                     % (doc["entry"]["gaps"], len(doc["entry"]["days_with_gaps"]), days))
    if doc["cancel"]["gaps"]:
        parts.append("%d cancel-window minute(s) have no quote across %d day(s)"
                     % (doc["cancel"]["gaps"], len(doc["cancel"]["days_with_gaps"])))
    for name in sorted(doc["books"]):
        b = doc["books"][name]
        if b["gaps"]:
            parts.append("%s: %d exit minute(s) have no quote across %d day(s)"
                         % (name, b["gaps"], len(b["days_with_gaps"])))
    if doc["entry"]["pending"]:
        parts.append("%d trade(s) could not have their exit or cancel requirement computed because "
                     "their entry minutes are not in the tape yet" % doc["entry"]["pending"])
    if doc["entry"].get("pending_blank"):
        parts.append("%d trade(s) were decided at a minute the notes already answer empty after %d "
                     "attempts; they are recorded as blank and covered by the ceiling"
                     % (doc["entry"]["pending_blank"], RETRY_AFTER))
    if doc["empty"]["count"]:
        e = doc["empty"]
        parts.append("%d minute(s) came back empty after %d attempts (%.4f%% of required minutes, "
                     "ceiling %.1f%%; %.3f%% of trades touch one, ceiling %.0f%%)%s"
                     % (e["count"], RETRY_AFTER, 100.0 * e.get("minutes_share", 0.0),
                        100.0 * BLANK_MINUTES_CEILING, 100.0 * e.get("trades_share", 0.0),
                        100.0 * BLANK_TRADES_CEILING,
                        ": OVER THE OWNER'S CEILING, the run stops and the owner decides"
                        if e.get("over_ceiling") else ", recorded, under the ceiling"))
    if doc["empty"].get("unanswered"):
        parts.append("%d minute(s) are recorded by a capped or refused window and are not empty "
                     "answers: they are on the pull list" % doc["empty"]["unanswered"])
    if doc["empty"].get("untrusted"):
        parts.append("%d minute(s) carry only a pre-fix empty note, which cannot tell an empty "
                     "answer from a capped window: they are on the pull list" % doc["empty"]["untrusted"])
    if doc["verdict"] == "pass":
        head = ("PASS: every minute the replay reads for an entry, a cancel window and each of the "
                "%d books' exits has a quote in the tape - %d reads over %d qualifying minute(s) in "
                "%d day(s)."
                % (len(doc["books"]), doc["entry"]["reads"] + doc["cancel"]["reads"]
                   + sum(b["reads"] for b in doc["books"].values()),
                   doc["entry"]["qualifying_minutes"], doc["days_checked"]))
    else:
        head = ("FAIL: " + "; ".join(parts) + ". Pull what the list names and run the gate again.")
        days = []
        for bucket in [doc["entry"], doc["cancel"]] + list(doc["books"].values()):
            for d in bucket["days_with_gaps"]:
                if d not in days:
                    days.append(d)
        if days:
            head += " Days to re-pull: %s%s." % (", ".join(days[:20]),
                                                 "" if len(days) <= 20 else " and %d more"
                                                 % (len(days) - 20))
    if doc["days_without_tape"]:
        head += " %d day(s) have no tape file at all." % len(doc["days_without_tape"])
    return head


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--tape", default=None,
                    help="the tape directory (default: <store>/tape, then <store>)")
    ap.add_argument("--day", default=None)
    ap.add_argument("--days", nargs="*", default=None)
    ap.add_argument("--days-file", default=None,
                    help="a JSON list of sessions; the replay CLI takes the same file with --days")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--out", default=None, help="write the coverage document here as JSON")
    ap.add_argument("--pull-list-out", default=None,
                    help="write the pull list here, one JSON row per (day, symbol, minute, role)")
    ap.add_argument("--require-zero", action="store_true",
                    help="exit 2 when any role has a gap or a requirement is still pending")
    ap.add_argument("--holdout-start", default=HOLDOUT_DEFAULT,
                    help="a day on or after this is refused; the gate covers development days")
    ap.add_argument("--seal-dir", default=None,
                    help="an extra folder holding a HOLDOUT-SEAL.json, checked against the data "
                         "root's seal and refused when it disagrees; the data root's seal is the one "
                         "read (SPEC 11.5). Once it records an authorized unseal, holdout days are "
                         "gated too")
    ap.add_argument("--no-session-calendar", action="store_true")
    ap.add_argument("--shard", default=None, help="INDEX/COUNT, e.g. 0/5")
    ap.add_argument("--rules", default=None,
                    help="the run's rules file: the decision latency is read from it, as the replay "
                         "reads it (default: the code's declared latency)")
    a = ap.parse_args(argv)
    explicit = True
    if a.day:
        days = [a.day]
    elif a.days_file:
        days = json.load(open(a.days_file))
        explicit = False
    elif a.days:
        days = a.days
    elif a.all:
        days = None
        explicit = False        # --all means the store's own sessions, which include the holdout
    else:
        ap.error("--day, --days or --all")
    shard = None
    if a.shard:
        k, n = a.shard.split("/")
        shard = (int(k), int(n))
    from . import holdout as _holdout
    if a.seal_dir:
        try:
            _holdout.refuse_stray(a.seal_dir, a.store)        # M2-C5: the data root's seal rules
        except _holdout.SealError as e:
            raise SystemExit(str(e))
    if not explicit and a.holdout_start and days is None and \
            not _holdout.is_unsealed(a.store):
        # a whole-store run covers the development window and says what it left sealed; only a day
        # asked for by name is refused, because a name is a mistake and a store is not
        all_days = json.load(open(os.path.join(a.store, "days.json")))
        days = [d for d in all_days if str(d) < str(a.holdout_start)]
        print("%d session(s) before %s; %d held back as the sealed holdout"
              % (len(days), a.holdout_start, len(all_days) - len(days)))
    doc = run(a.store, a.tape, days, allow_no_calendar=a.no_session_calendar, shard=shard,
              holdout_start=a.holdout_start, pull_list_path=a.pull_list_out,
              log=lambda s: print(s), seal_dir=a.seal_dir, rules_path=a.rules)
    print("")
    print(summary_line(doc))
    if a.out:
        json.dump(doc, open(a.out, "w"), indent=1)
        print("written to %s" % a.out)
    if a.require_zero and doc["verdict"] != "pass":
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
