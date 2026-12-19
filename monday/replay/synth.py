"""Deterministic synthetic sessions, for tests and for exercising the machinery.

This is not market data and nothing produced from it is a result. A report run refuses to label a
synthetic run as a result: it prints SYNTHETIC in the header and the CLI needs an explicit flag.
The real replay needs the five-year SIP pull on the VPS (§11.3).
"""
import random


def walk(minutes=390, start=50.0, trend=0.0006, vol=0.0015, base_vol=2000, seed=1, spike=1.0):
    rng = random.Random(seed)
    rows = []
    px = start
    for i in range(minutes):
        o = px
        c = max(0.5, px * (1 + trend + rng.gauss(0, vol)))
        h = max(o, c) * (1 + 0.0008)
        l = min(o, c) * (1 - 0.0008)
        v = int(base_vol * (spike if i >= 5 else 1.0))
        rows.append({"i": i, "o": round(o, 2), "h": round(h, 2), "l": round(l, 2),
                     "c": round(c, 2), "v": v})
        px = c
    return rows


def path_from_bar(bar, spread=0.0002, dip=0.0004, day_open_s=0.0, step=5.0):
    """A recorded path for one minute: open, a dip toward the low, up to the high, then the close.

    Six events per minute, one every five seconds, so a resting limit is tested against a path
    rather than a point. bid/ask straddle the walked price by `spread`.
    """
    o, h, l, c = bar["o"], bar["h"], bar["l"], bar["c"]
    prices = [o, o * (1 - dip), l, (l + h) / 2.0, h, c]
    events = []
    for k, p in enumerate(prices):
        t = day_open_s + bar["i"] * 60.0 + k * step
        events.append((t, round(p * (1 - spread), 4), round(p * (1 + spread), 4), round(p, 4)))
    return events


def tape_for(day_bars, day, **kw):
    tape = {}
    for sym, bars in day_bars.items():
        tape[(sym, day)] = {b["i"]: _Path(path_from_bar(b, **kw))
                            for b in bars if b is not None}
    return tape


class _Path:
    """Minimal stand-in matching quote_source.RecordedPath's public surface."""

    def __init__(self, events):
        self.events = sorted(events, key=lambda e: e[0])

    def at(self, seconds):
        best = None
        for e in self.events:
            if e[0] <= seconds + 1e-9:
                best = e
            else:
                break
        return best

    def between(self, start_s, end_s):
        return [e for e in self.events if start_s - 1e-9 <= e[0] <= end_s + 1e-9]


def make_day(seed=1, symbols=4, minutes=390, trend=0.0008, start=50.0, base_vol=2000, spike=2.2,
             vol=0.0015):
    day_bars = {}
    for j in range(symbols):
        day_bars["SYM%02d" % j] = walk(minutes=minutes, start=start + 7 * j, trend=trend,
                                       base_vol=base_vol, seed=seed * 100 + j, spike=spike, vol=vol)
    day_bars["QQQ"] = walk(minutes=minutes, start=400.0, trend=0.0001, base_vol=90000,
                           seed=seed * 100 + 99, vol=vol)
    return day_bars


def make_history(days=20, symbols=4, minutes=390, start=50.0, base_vol=2000, seed=7):
    hist = {}
    for d in range(days):
        day = "2025-01-%02d" % (d + 1)
        for j in range(symbols):
            sym = "SYM%02d" % j
            hist.setdefault(sym, []).append(
                (day, walk(minutes=minutes, start=start + 7 * j, trend=0.0004,
                           base_vol=base_vol, seed=seed * 1000 + d * 10 + j)))
        hist.setdefault("QQQ", []).append(
            (day, walk(minutes=minutes, start=400.0, trend=0.0001, base_vol=90000,
                       seed=seed * 1000 + d * 10 + 99)))
    return hist
