"""The quote interface the replay consumes, and its two implementations.

The live market object owns on-demand quote subscription (SPEC v04 §10). Its accessor is the
authority and this module adapts to it, not the other way round:

    LiveMarket.quote_for(sym, now) -> quote carrying its exchange timestamp
        raises QuoteUnavailable(reason) with reason in
        {no_quote, crossed_quote, quote_unreadable_ts, quote_stale}
    marketdata.fetch_quote_snapshot(client, sym, feed) -> bid, ask, exchange timestamp
        the REST read for a name that first qualifies

The 5 s guard is measured on the exchange timestamp inside quote_for, so nothing here re-checks
it. `snapshot(source, symbol, at)` is the one call the replay's decision code makes; it works
against the live market object unchanged, and against a recorded path for the historical replay.

The ask path is not asked of the live object. quote_for is a point read and stays one (ruling,
12 Dec): the replay reads the 10 s (or 20 s) window from its own recorded tape, and the live
engine keeps its own window record in window.jsonl for its own orders, as §6 already requires it
to record. Both sides record what they already have; neither builds an accessor for the other.
"""
from dataclasses import dataclass
from datetime import datetime


class QuoteUnavailable(LookupError):
    """The live accessor's own exception. Reasons: no_quote, crossed_quote,
    quote_unreadable_ts, quote_stale."""

    def __init__(self, symbol, reason, detail=""):
        self.symbol = symbol
        self.reason = reason
        super().__init__("%s: %s%s" % (symbol, reason, (" (%s)" % detail) if detail else ""))


class NoQuote(LookupError):
    """Bid or ask missing or zero (SPEC v04 §5, the no-quote guard)."""


class StaleQuote(LookupError):
    """The quote's exchange timestamp is older than the guard allows."""


class CrossedQuote(ValueError):
    """bid > ask: no entry, no exit mark (§5)."""


@dataclass(frozen=True)
class Quote:
    symbol: str
    exchange_ts: datetime
    bid: float
    ask: float
    last: float

    @property
    def spread_pct(self):
        mid = (self.bid + self.ask) / 2.0
        return (self.ask - self.bid) / mid * 100.0 if mid > 0 else None


MAX_QUOTE_AGE_S = 5.0
MAX_SPREAD_PCT = 0.30      # §4 condition 7 and §7's defective-quote test


def defect(quote, at, max_age_s=MAX_QUOTE_AGE_S, max_spread_pct=MAX_SPREAD_PCT):
    """Why this quote is defective under §7, or None when it is usable.

    §7: "A quote is defective when it is missing, crossed, stale (older than 5 s) or wider than
    0.30%." One function, because the exit path, the daily stop and the flatten must agree on what
    defective means, and because the report has to name the reason.
    """
    try:
        check(quote, at, max_age_s)
    except NoQuote:
        return "missing"
    except CrossedQuote:
        return "crossed"
    except StaleQuote:
        return "stale"
    spread = getattr(quote, "spread_pct", None)
    if spread is not None and spread > max_spread_pct:
        return "wide"
    return None


LIVE_REASONS = {"no_quote": NoQuote, "crossed_quote": CrossedQuote,
                "quote_unreadable_ts": NoQuote, "quote_stale": StaleQuote}


def snapshot(source, symbol, at):
    """One call, whichever accessor is behind it: the live market object or a recorded path."""
    if hasattr(source, "quote_for"):
        try:
            return source.quote_for(symbol, at)
        except QuoteUnavailable as e:
            raise LIVE_REASONS.get(getattr(e, "reason", "no_quote"), NoQuote)(str(e))
    return source.snapshot(symbol, at)


def check(quote, at, max_age_s=MAX_QUOTE_AGE_S):
    """The three quote guards, in the order the engine applies them."""
    if quote is None or not quote.bid or not quote.ask or quote.bid <= 0 or quote.ask <= 0:
        raise NoQuote("%s: bid or ask missing or zero" % getattr(quote, "symbol", "?"))
    if quote.bid > quote.ask:
        raise CrossedQuote("%s: bid %.4f above ask %.4f" % (quote.symbol, quote.bid, quote.ask))
    age = (at - quote.exchange_ts).total_seconds()
    if age > max_age_s:
        raise StaleQuote("%s: quote %.1f s old at %s" % (quote.symbol, age, at.isoformat()))
    return quote


class RecordedPath:
    """The ask/bid/trade path recorded for one symbol, one day, one minute.

    events: ordered list of (seconds_since_session_open, bid, ask, last). This is the recording
    the replay makes for every qualifying minute (§11.3), kept at quote-update granularity so a
    resting limit can be tested against it and the order inside a minute is known where we have it.
    """

    def __init__(self, events, day_open):
        self.events = sorted(events, key=lambda e: e[0])
        self.day_open = day_open

    def at(self, seconds):
        """The last event at or before `seconds`; None before the first event."""
        best = None
        for e in self.events:
            if e[0] <= seconds + 1e-9:
                best = e
            else:
                break
        return best

    def between(self, start_s, end_s):
        return [e for e in self.events if start_s - 1e-9 <= e[0] <= end_s + 1e-9]


class TapeQuoteSource:
    """A quote source over recorded paths: {(symbol, day_iso): {minute_index: RecordedPath}}.

    Implements the same accessor the live market object exposes, so the replay's decision code
    does not know which of the two it is talking to.
    """

    def __init__(self, tape, day, day_open, max_age_s=MAX_QUOTE_AGE_S):
        self.tape = tape or {}
        self.day = day
        self.day_open = day_open
        self.max_age_s = max_age_s
        self.reads = 0

    def path(self, symbol, minute):
        return self.tape.get((symbol, self.day), {}).get(minute)

    def path_span(self, symbol, first, last):
        """One recorded path over consecutive minutes, for a window that crosses a minute boundary.

        The resting order is cancelled 10 s into its minute and §9 measures 60 s from that instant,
        which reaches into the minute after next. Handing rest_against_path one minute made that
        window "the rest of the minute", 50 s of 60 on the 10 s window and 40 s of 60 on the widened
        one. The span is the fix, and it is the same events in the same order.
        """
        per = self.tape.get((symbol, self.day), {})
        events = []
        for m in range(int(first), int(last) + 1):
            p = per.get(m)
            if p is not None:
                events.extend(p.events)
        if not events:
            return None
        return RecordedPath(sorted(events, key=lambda e: e[0]), self.day_open)

    def snapshot(self, symbol, at):
        """The quote in force at `at`, with its exchange timestamp, or a guard error."""
        seconds = (at - self.day_open).total_seconds()
        minute = int(seconds // 60)
        e = None
        for m in (minute, minute - 1):
            p = self.path(symbol, m)
            if p is None:
                continue
            e = p.at(seconds)
            if e is not None:
                break
        if e is None:
            raise NoQuote("%s: no quote at or before %s" % (symbol, at.isoformat()))
        self.reads += 1
        ts_s, bid, ask, last = e
        quote = Quote(symbol, _ts(self.day_open, ts_s), bid, ask, last)
        return check(quote, at, self.max_age_s)


def _ts(day_open, seconds):
    from datetime import timedelta
    return day_open + timedelta(seconds=float(seconds))


class DerivedPath(TapeQuoteSource):
    """A path derived from bars, for contract tests only.

    Each minute gets four events (open, low, high, close) with bid = ask = price: no spread and
    an assumed inside order. It exists so run_day() can be exercised without a recording. It is
    never used for a result; a report run refuses to start without a recorded tape unless it is
    explicitly labelled synthetic.
    """

    def __init__(self, day_bars, day, day_open, max_age_s=MAX_QUOTE_AGE_S):
        tape = {}
        for sym, bars in day_bars.items():
            per = {}
            for b in bars:
                if b is None:          # the name has no candle in this minute
                    continue
                o, h, l, c = b["o"], b["h"], b["l"], b["c"]
                start = b["i"] * 60.0
                per[b["i"]] = RecordedPath(
                    # the open price is held for the first seconds: an order is accepted at the
                    # decision instant, two seconds after the candle closed, so a path whose only
                    # early event is at +1.0 s would be unfillable by construction
                    [(start + 1.0, o, o, o), (start + 2.5, o, o, o), (start + 20.0, l, l, l),
                     (start + 40.0, h, h, h), (start + 59.0, c, c, c)], day_open)
            tape[(sym, day)] = per
        super().__init__(tape, day, day_open, max_age_s)
