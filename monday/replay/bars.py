"""One definition of a bar, so every module reads the same shape.

The pull writes bars as {o, h, l, c, v, t, n, vw} keyed by symbol, with no minute index: the index
is the row's position in the list. The replay's own fixtures carry "i". Rather than teach each
module both, everything that loads bars calls normalise() once, and the rest of the code may rely
on bar["i"].
"""
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SESSION_OPEN_MINUTES = 9 * 60 + 30
_FRACTION = re.compile(r"\.(\d+)")

FIELDS = ("i", "o", "h", "l", "c", "v", "t", "n", "vw")


class UnindexedBar(ValueError):
    """A bar whose session minute cannot be known: no timestamp and no explicit index."""


def _when(t):
    """A bar's timestamp as an aware datetime, whatever precision the feed stamps."""
    text = (t or "").strip().replace("Z", "+00:00")
    m = _FRACTION.search(text)
    if m and len(m.group(1)) > 6:
        text = text[:m.start(1)] + m.group(1)[:6] + text[m.end(1):]
    when = datetime.fromisoformat(text)
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when


def session_minute(t):
    """The session minute a bar's own timestamp names. The one mapping in the tree.

    The pull stamps each bar at the START of its minute: the first bar of the day is 09:30 and the
    last is 15:59, 390 of them. Bar i covers 09:30 + i minutes and closes at 09:31 + i, so its
    minute is exactly (t in New York - 09:30) / 60.

    This exists because the loader used to number bars by their POSITION in the list. A symbol with
    no trade in a minute has no bar for it, so from its first missing minute every later bar carried
    a minute that was too small: 142 of 190 symbols on 2024-12-09, worst 293 minutes. The tape is
    keyed by clock minute, so a shifted symbol read a quote from a different minute, and the
    conditions, the opening range, VWAP, the exits and the flatten all read the same wrong minute.
    """
    when = _when(t).astimezone(ET)
    seconds = (when.hour * 3600 + when.minute * 60 + when.second) - SESSION_OPEN_MINUTES * 60
    return int(round(seconds / 60.0))


MINUTES = 390


def normalise(bars, day=None):
    """Give every bar its session minute, from its own timestamp.

    Three cases, and only three. A row with a timestamp: its minute is session_minute(t), and an
    explicit "i" that disagrees is a refusal rather than a preference, because one of the two is
    wrong and the run cannot tell which. A row with an explicit "i" and no timestamp: a fixture, and
    the index is taken as the minute. A row with neither: refused, because guessing the minute from
    the position is exactly the defect this replaced.
    """
    out = []
    for n, b in enumerate(bars or []):
        if b is None:                       # an absent minute stays absent
            out.append(None)
            continue
        t = b.get("t")
        i = b.get("i")
        if t:
            m = session_minute(t)
            if i is not None and int(i) != m:
                raise UnindexedBar(
                    "bar %d of %s: the row says minute %d and its timestamp %s says minute %d. One "
                    "of them is wrong and nothing in the row says which, so the bar is refused."
                    % (n, day or "<no day>", int(i), t, m))
            b = dict(b)
            b["i"] = m
        elif i is None:
            raise UnindexedBar(
                "bar %d of %s has neither a timestamp nor a minute index: the minute cannot be "
                "known and the row's position is not it." % (n, day or "<no day>"))
        out.append(b)
    return out


def minute_index(bars, minutes=MINUTES):
    """The day as a list indexed by the bar's OWN minute, with None where the name has no bar.

    SPEC 2.2: evaluate each one-minute candle the moment it closes. A name that misses a minute has
    no candle in it, so the minute is absent for that name; it must not shift every later bar down by
    one and it must not end the name's day.
    """
    rows = [b for b in (bars or []) if b is not None]
    out = [None] * max(minutes, (max([int(b["i"]) for b in rows], default=-1) + 1) if rows else 0)
    for b in rows:
        i = int(b["i"])
        if i >= len(out):
            out.extend([None] * (i + 1 - len(out)))
        out[i] = b
    return out


def normalise_day(day_bars, minutes=MINUTES, day=None):
    """The same, for one day: {symbol: [bar per minute, or None]}."""
    return {s: minute_index(normalise(bars, day), minutes)
            for s, bars in (day_bars or {}).items()}
