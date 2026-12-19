#!/usr/bin/env python3
"""NYSE trading days (weekdays minus US market holidays), inclusive range.

Used by the pull runner so the five-year historical pass walks real sessions
only, in order, one day at a time.
"""
import argparse
import datetime as dt
import json
import sys


def easter(year: int) -> dt.date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(year, month, day)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    """nth weekday of a month; n = -1 means the last one."""
    if n > 0:
        first = dt.date(year, month, 1)
        offset = (weekday - first.weekday()) % 7
        return first + dt.timedelta(days=offset + 7 * (n - 1))
    nxt = dt.date(year + 1, 1, 1) if month == 12 else dt.date(year, month + 1, 1)
    last = nxt - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() - weekday) % 7)


def observed(d: dt.date) -> dt.date:
    if d.weekday() == 5:      # Saturday -> Friday before
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:      # Sunday -> Monday after
        return d + dt.timedelta(days=1)
    return d


SPECIAL_CLOSURES = {
    dt.date(2012, 10, 29), dt.date(2012, 10, 30),   # Hurricane Sandy
    dt.date(2018, 12, 5),                            # George H. W. Bush
    dt.date(2025, 1, 9),                             # Jimmy Carter day of mourning
}


def holidays(year: int) -> set:
    h = {
        observed(dt.date(year, 1, 1)),                    # New Year
        nth_weekday(year, 1, 0, 3),                       # MLK
        nth_weekday(year, 2, 0, 3),                       # Presidents
        easter(year) - dt.timedelta(days=2),              # Good Friday
        nth_weekday(year, 5, 0, -1),                      # Memorial
        observed(dt.date(year, 7, 4)),                    # Independence
        nth_weekday(year, 9, 0, 1),                       # Labor
        nth_weekday(year, 11, 3, 4),                      # Thanksgiving
        observed(dt.date(year, 12, 25)),                  # Christmas
    }
    if year >= 2022:
        h.add(observed(dt.date(year, 6, 19)))             # Juneteenth
    h |= {d for d in SPECIAL_CLOSURES if d.year == year}
    return h


def sessions(start: dt.date, end: dt.date) -> list:
    out = []
    cache = {}
    d = start
    while d <= end:
        if d.weekday() < 5:
            hs = cache.get(d.year) or holidays(d.year)
            cache[d.year] = hs
            if d not in hs:
                out.append(d)
        d += dt.timedelta(days=1)
    return out


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--from", dest="start", required=True)
    p.add_argument("--to", dest="end", required=True)
    p.add_argument("--count", action="store_true", help="print the number of sessions")
    p.add_argument("--json", action="store_true", help="print a JSON array")
    a = p.parse_args()

    try:
        start = dt.date.fromisoformat(a.start)
        end = dt.date.fromisoformat(a.end)
    except ValueError as exc:
        print(f"bad date: {exc}", file=sys.stderr)
        return 2
    if end < start:
        print("--to is before --from", file=sys.stderr)
        return 2

    days = sessions(start, end)
    if a.count:
        print(len(days))
    elif a.json:
        print(json.dumps([d.isoformat() for d in days]))
    else:
        for d in days:
            print(d.isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
