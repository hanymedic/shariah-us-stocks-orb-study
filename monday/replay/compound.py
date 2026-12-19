"""The compounded account: a second replay per book, each session at the equity the last one ended with.

A2B-52. The secondary curve in the report used to multiply each session's return - a return computed
on the starting capital - into a running total, and keep the share counts the independently funded run
chose. That is not the account §11.5 asks for. Those shares were sized off a fixed 100,000, so
compounding the returns assumes each day traded with the previous day's capital while the position
sizes say it did not. Whole shares, the cash guard, the deployment cap and the per-trade costs all
break the proportionality the scaling assumes, so the scaled figure and the real one are different
numbers: the auditor's one-trade example is 99,091.00 scaled against 99,082.73 on the book's own
sizing and costs, and the gap widens over five years because it compounds too.

The only honest way to produce the compounded figure is to trade it: re-run every session with the
compounded equity as that session's start, so the book's own sizing decides the shares, its own costs
are charged on them, and its own slot limits refuse the entries a smaller account would not have
taken. That is this module - the second pass - and it is why the figure cannot be recovered from the
trade log of the first one: the log holds the shares a fixed 100,000 bought, not the shares a different
equity would have bought, and it does not hold the entries the second account would have been refused.

One pass, all books together. The books are separate accounts that share nothing but the day's
signals and quotes, so a single simulate_day with a per-book start (`starts`) is exactly the same run
as one process per book, and the second pass costs about what the first one did rather than one pass
per book.

The sessions are strictly sequential - session N+1's start is session N's ending equity - so this pass
cannot be sharded by interleaved days the way the independent run is (see `--shard` in cli.py). It can
be split into consecutive day ranges, each starting from the equity the previous range ended with:
`CompoundRun(..., start=...)` takes that starting equity, and `block()` reports the ending one.
"""
import json
import os

DEFAULT_START = 100000.0
FILE = "compound.json"

# The sentence the report prints about this curve. It is the answer to §11.5's "each later day trading
# the equity the previous day ended with", so it says what the curve is, not only what it is not.
BASIS = ("replayed: every session starts from the equity the previous session ended with, and the "
         "book's own sizing (whole shares, the cash guard, the deployment cap), its own costs and its "
         "own slot limits decided the shares")


def _starting_equity(books, start):
    """{book: equity}. `start` is one number for every book, or a per-book map."""
    if isinstance(start, dict):
        return {b.name: float(start.get(b.name, DEFAULT_START)) for b in books}
    return {b.name: float(start) for b in books}


class CompoundRun:
    """The second pass, accumulated session by session, in order.

    `day(day, day_bars, history, kwargs)` runs one session with every book starting from the equity it
    has so far. `kwargs` is the same dictionary the independent run built for that session - same tape,
    same ATR, same tradable set, same latency, same seal - so the two passes cannot drift into
    measuring different strategies.
    """

    def __init__(self, books, start=DEFAULT_START, simulate=None):
        self.names = [b.name for b in books]
        self.specs = list(books)
        self.start = _starting_equity(self.specs, start)
        self.equity = dict(self.start)
        self.path = {n: [self.start[n]] for n in self.names}
        self.pnl = {n: {} for n in self.names}
        self.shares = {n: {} for n in self.names}
        self.trades = {n: 0 for n in self.names}
        self.days = []
        self._simulate = simulate

    def simulate(self):
        if self._simulate is None:
            from . import engine
            self._simulate = engine.simulate_day
        return self._simulate

    def day(self, day, day_bars, history, kwargs):
        """Replay one session at the compounded equity. Returns the DayResult."""
        kw = dict(kwargs or {})
        kw["books"] = kw.get("books") or self.specs
        # the start each book carries into this session. Set after the copy, never by the caller: the
        # caller's kw is the independent run's, and the two passes must differ in exactly this.
        kw["starts"] = dict(self.equity)
        res = self.simulate()(day, day_bars, history, **kw)
        self.days.append(str(day))
        for name in self.names:
            mine = [t for t in res.trades if t["book"] == name]
            pnl = sum(float(t.get("pnl") or 0.0) for t in mine)
            self.pnl[name][str(day)] = pnl
            self.shares[name][str(day)] = [float(t.get("shares") or 0.0) for t in mine]
            self.trades[name] += len(mine)
            self.equity[name] = self.equity[name] + pnl
            self.path[name].append(self.equity[name])
        return res

    def block(self):
        """What the report reads, and what a chained segment starts from."""
        return {
            "source": "replay",
            "basis": BASIS,
            "sessions": len(self.days),
            "days": list(self.days),
            "start": {n: self.path[n][0] for n in self.names},
            "end": {n: self.path[n][-1] for n in self.names},
            "books": {n: {"equity": list(self.path[n]),
                          "pnl_by_day": dict(self.pnl[n]),
                          "shares_by_day": dict(self.shares[n]),
                          "trades": self.trades[n]} for n in self.names},
        }


def _segment_trades(book, mine):
    """The part's trades. `block()` writes `trades` as a count (A2B-52), and that is what every
    `compound.json` on disk holds; the part's count is then its sessions' entries in `shares_by_day`,
    which carries one entry per trade record. An older block with a list of trade records is cut to
    the part's days as before. SEGINT: MR12 cut only the list shape, so a merged run with a compounded
    pass stopped here with "'int' object is not iterable" (17 December 2026)."""
    trades = book.get("trades")
    if isinstance(trades, (int, float)) and not isinstance(trades, bool):
        by_day = book.get("shares_by_day")
        if not isinstance(by_day, dict):
            return None              # a count with nothing per session cannot be cut: no number
        return sum(len(v or []) for d, v in by_day.items() if str(d) in mine)
    return [t for t in (trades or [])
            if not isinstance(t, dict) or "day" not in t or str(t["day"]) in mine]


def segment(block, keep):
    """The pass cut to the sessions `keep(day)` accepts, as one unbroken stretch of the path (MR12).

    After the unseal the run is reported in two parts (§11.5, §11.9). The pass is one account through
    both windows, so each part reads its own stretch of the path: the equity before its first session,
    then each of its sessions' ends. The holdout's stretch therefore starts at the equity the
    development window ended with, and its drawdown is measured within the holdout only. Sessions
    that are not one unbroken stretch of the pass cannot be cut this way and are refused with why.
    """
    if not block:
        return block
    days = [str(d) for d in block.get("days") or []]
    idx = [i for i, d in enumerate(days) if keep(d)]
    if not idx:
        return None
    if idx != list(range(idx[0], idx[-1] + 1)):
        return {"basis": None, "books": {}, "days": [],
                "error": ("the part's sessions are not one unbroken stretch of the compounded pass, "
                          "so the pass cannot be cut to them")}
    i0, i1 = idx[0], idx[-1]
    mine = set(days[i0:i1 + 1])
    books = {}
    for name, b in (block.get("books") or {}).items():
        eq = list(b.get("equity") or [])
        if len(eq) != len(days) + 1:
            continue                 # a path that is not one point per session plus the start
        books[name] = {"equity": eq[i0:i1 + 2],
                       "pnl_by_day": {d: v for d, v in (b.get("pnl_by_day") or {}).items()
                                      if str(d) in mine},
                       "shares_by_day": {d: v for d, v in (b.get("shares_by_day") or {}).items()
                                         if str(d) in mine},
                       "trades": _segment_trades(b, mine)}
    return dict(block, sessions=len(mine), days=days[i0:i1 + 1],
                start={n: v["equity"][0] for n, v in books.items()},
                end={n: v["equity"][-1] for n, v in books.items()},
                books=books, segment_of=len(days))


def write(block, path):
    """Write the pass beside the run, so a merged report can read it (a sharded run needs that)."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(block, f)
    return path


def load(path):
    """The pass a run wrote, or None when there is none. A broken file is not silently a missing one."""
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def start_from(path):
    """A per-book starting equity from a pass's own file, for a chained segment of days.

    Takes either a `compound.json` block (`books[name].equity[-1]`) or a plain {book: equity} map, so a
    segment's output feeds the next segment without anyone retyping a number.
    """
    with open(path) as f:
        doc = json.load(f)
    if isinstance(doc.get("books"), dict):
        return {name: float(row["equity"][-1]) for name, row in doc["books"].items()
                if row.get("equity")}
    return {str(k): float(v) for k, v in doc.items() if isinstance(v, (int, float))}
