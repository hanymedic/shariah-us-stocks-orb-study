"""Split adjustment for the replay: bars stay raw, each day is adjusted only by the splits that
were effective on or before it.

Why this exists. The volume baseline behind condition 5 is raw volume. A 10:1 split multiplies the
share count by ten, so 1.5x the baseline passes with no signal and keeps passing until the pre-split
sessions leave the twenty-session window. On a five-year replay that manufactures entries on
exactly the names that split (NVDA and AVGO 10:1 in 2024, AMZN and GOOGL 20:1 in 2022), and the
result would rest on them. V2's ATR has the same defect: candles from before a split compared
against a post-split price.

The rule is the opposite of the live side's:
- the bars stay raw;
- a bar of day d, read on day D, is adjusted by the splits with d < ex_date <= D and by no others;
- pre-adjusted history is never used: it carries splits that had not happened yet, which is
  lookahead.

Volumes are multiplied by the factor and prices divided by it, so a dollar value (price x volume)
is unchanged, which is why the universe ranking on traded value needs no adjustment.
"""
import json
import os


class MissingSplits(RuntimeError):
    """A multi-year run without splits.json would silently pass on manufactured volume."""


FETCH_HINT = ("python3 -m monday.replay.fetch_splits --store %s "
              "--symbols-from %s/bars/<any day>.json --start <first day> --end <last day>")


def store_path(store):
    """The directory a store lives in, whether it arrived as a path or as an object.

    A Store object carries `.root`; the synthetic store and some fixtures carry none. Returning None
    for "no directory to look in" is fine, but it must never be printed as if it were a filename.
    """
    if isinstance(store, (str, bytes, os.PathLike)):
        return os.fspath(store)
    root = getattr(store, "root", None)
    return os.fspath(root) if isinstance(root, (str, bytes, os.PathLike)) else None


def require(store, days, what="replay", allow_missing=False):
    """Refuse a multi-year run without splits.json, and say the command that makes it.

    A store that spans more than one calendar year is a historical run: without the split records
    the volume baseline passes on manufactured volume after every split, and the run completes with a
    plausible, wrong number. A single-year store is allowed to run without the file so the contract
    tests and small fixtures do not need one.

    `store` may be a path or a Store-like object with a `.root`: both are looked in. A store with no
    directory at all cannot be checked, and that is said in those words rather than as a None path.
    """
    if not days:
        return Splits({})
    root = store_path(store)
    path = os.path.join(root, "splits.json") if root else None
    first, last = str(days[0]), str(days[-1])
    spans_years = first[:4] != last[:4]
    if path and os.path.exists(path):
        return Splits.load(path)
    if spans_years and allow_missing:
        return Splits({})
    if spans_years:
        if path:
            where = "there is no %s" % path
            hint = "Produce it first: %s" % (FETCH_HINT % (root, root))
        else:
            where = ("this store was passed as an object with no root directory, so splits.json "
                     "could not be looked for")
            hint = ("Pass the store's directory (or give the object a .root) and produce the file "
                    "with: " + FETCH_HINT % ("<store>", "<store>"))
        raise MissingSplits(
            "%s spans %s to %s and %s. Without it condition 5 passes on manufactured volume after "
            "every split (NVDA and AVGO 10:1 in 2024, AMZN and GOOGL 20:1 in 2022). %s"
            % (what, first, last, where, hint))
    return Splits({})


def engine_factor(day, rows):
    """The factor, from the engine's own restate_factor: one implementation, not two.

    monday/signals.py is the module the live engine runs, so the replay asks it rather than
    re-deriving the rule. `rows` are the split records in scope for the reading day, as
    [(ex_date, ratio)]; restate_factor multiplies the ratios of the splits after `day`.
    """
    from monday.signals import restate_factor
    return float(restate_factor(day, [(r["ex_date"], r["ratio"]) for r in rows]))


class Splits:
    """{symbol: [(ex_date, ratio), ...]} with the ratio as new shares per old share.

    Also the log §2 requires: "every split applied is logged with the name, the ratio and the
    effective date". A split is *applied* when it actually restated a bar, which is a narrower
    thing than being known: a 2024 split restates nothing on a run that starts in 2025, and a split
    effective after the replayed day is never in scope at all. So the log is written by `factor()`,
    at the one place the adjustment is computed, and it records what it did rather than what it
    could have done.
    """

    def __init__(self, table=None):
        # accepts {sym: [{"ex_date","ratio"}]} or the older {sym: [(ex_date, ratio)]}
        self.table = {}
        self.applied = {}
        for sym, rows in (table or {}).items():
            out = []
            for r in rows:
                if isinstance(r, dict):
                    out.append({"ex_date": str(r["ex_date"])[:10], "ratio": float(r["ratio"])})
                else:
                    out.append({"ex_date": str(r[0])[:10], "ratio": float(r[1])})
            self.table[sym] = sorted(out, key=lambda r: r["ex_date"])

    @classmethod
    def load(cls, path):
        if not path or not os.path.exists(path):
            return cls({})
        doc = json.load(open(path))
        return cls(_normalise(doc))

    def factor(self, symbol, day, asof):
        """The cumulative factor for a bar of `day` read on `asof`: splits after day, up to asof.

        Only the splits effective on or before `asof` are ever in scope, which is the rule that
        keeps a forward-dated action (BKNG 25:1 2026-04-06, CRWD 4:1 2026-07-02) from applying
        early, and keeps a 2024 split from restating 2022 bars.
        """
        rows = self.known(symbol, asof)
        if rows:
            self._note(symbol, day, asof, rows)
        return engine_factor(day, rows)

    def _note(self, symbol, day, asof, rows):
        """Record every split that restated this bar, keyed by name, effective date and ratio."""
        bar_day, read_on = str(day)[:10], str(asof)[:10]
        for r in rows:
            if r["ex_date"] > bar_day:          # in scope and after the bar: this one applied
                key = (symbol, r["ex_date"], float(r["ratio"]))
                rec = self.applied.get(key)
                if rec is None:
                    rec = self.applied[key] = {"symbol": symbol, "ex_date": r["ex_date"],
                                               "ratio": float(r["ratio"]),
                                               "first_day": read_on, "last_day": read_on,
                                               "sessions": set(), "bar_days": set(),
                                               "reads": {}}
                rec["first_day"] = min(rec["first_day"], read_on)
                rec["last_day"] = max(rec["last_day"], read_on)
                rec["sessions"].add(read_on)
                rec["bar_days"].add(bar_day)
                rec["reads"].setdefault(read_on, set()).add(bar_day)

    def applied_rows(self):
        """The log the report prints: one row per split that restated at least one bar."""
        out = []
        for (_sym, _ex, _ratio), r in self.applied.items():
            out.append({"symbol": r["symbol"], "ratio": round(r["ratio"], 6),
                        "ex_date": r["ex_date"], "first_day": r["first_day"],
                        "last_day": r["last_day"], "sessions": len(r["sessions"]),
                        "bar_days": len(r["bar_days"]),
                        # MR11: which bars each session restated, so a report cut at the holdout
                        # boundary can count its own sessions' rows (§11.5)
                        "reads": {d: sorted(b) for d, b in sorted(r["reads"].items())}})
        out.sort(key=lambda r: (r["first_day"], r["symbol"], r["ex_date"]))
        return out

    def applied_count(self):
        return len(self.applied)

    def known(self, symbol, asof):
        return [r for r in self.table.get(symbol, []) if r["ex_date"] <= str(asof)]


def merge_applied(*lists):
    """One log from several shards' logs: a split applied in two shards is one row.

    The five-year run is sharded across boxes, so each shard sees a different slice of the reading
    sessions. The sessions are summed, the first and last reading day taken across the shards, and
    the bar-days counted once (two shards restate the same bar-day when their windows overlap).
    """
    out = {}
    for rows in lists:
        for r in rows or ():
            key = (r["symbol"], r["ex_date"], round(float(r["ratio"]), 6))
            cur = out.get(key)
            if cur is None:
                out[key] = dict(r, sessions=int(r.get("sessions") or 0),
                                bar_days=int(r.get("bar_days") or 0))
                if "reads" in r:
                    out[key]["reads"] = {d: list(b) for d, b in (r.get("reads") or {}).items()}
                continue
            cur["first_day"] = min(cur["first_day"], r["first_day"])
            cur["last_day"] = max(cur["last_day"], r["last_day"])
            cur["sessions"] = cur["sessions"] + int(r.get("sessions") or 0)
            cur["bar_days"] = max(cur["bar_days"], int(r.get("bar_days") or 0))
            if "reads" in cur and "reads" in r:
                for d, b in (r.get("reads") or {}).items():
                    cur["reads"][d] = sorted(set(cur["reads"].get(d) or []) | set(b))
                cur["sessions"] = len(cur["reads"])
                cur["bar_days"] = len({x for b in cur["reads"].values() for x in b})
            else:
                cur.pop("reads", None)          # one side cannot be cut by session: neither can the row
    rows = sorted(out.values(), key=lambda r: (r["first_day"], r["symbol"], r["ex_date"]))
    return rows


def applied_for_days(rows, keep):
    """The applied-splits log restricted to the sessions `keep(day)` accepts (MR11, §11.5).

    After the unseal the development report and the holdout report each print the splits their own
    sessions read. A row is rebuilt from its per-session reads: the first and last session, the count
    of sessions and of bar-days restated are the part's. A row that records no per-session reads (a
    log written before they were kept) cannot be cut: it is kept, whole and marked, in each part whose
    sessions it touches, rather than silently dropped or silently pooled.
    """
    out = []
    for r in rows or ():
        reads = r.get("reads")
        if reads is None:
            if keep(str(r.get("first_day"))) or keep(str(r.get("last_day"))):
                out.append(dict(r, whole_run=True))
            continue
        mine = {d: b for d, b in reads.items() if keep(str(d))}
        if not mine:
            continue
        days = sorted(mine)
        out.append(dict(r, first_day=days[0], last_day=days[-1], sessions=len(days),
                        bar_days=len({x for b in mine.values() for x in b}), reads=mine))
    out.sort(key=lambda r: (r["first_day"], r["symbol"], r["ex_date"]))
    return out


def _normalise(doc):
    """{symbol: [{"ex_date", "ratio"}]} from any of the shapes splits.json can arrive in."""
    table = {}
    if isinstance(doc, list):
        rows = doc
        for r in rows:
            if not isinstance(r, dict):
                continue
            sym = r.get("symbol") or r.get("sym")
            _add(table, sym, r)
        return table
    if not isinstance(doc, dict):
        return table
    inner = doc.get("splits") or doc.get("actions") or doc.get("corporate_actions")
    if isinstance(inner, list):
        return _normalise(inner)
    src = inner if isinstance(inner, dict) else doc
    for sym, rows in src.items():
        if not isinstance(rows, list):
            continue
        for r in rows:
            _add(table, sym, r)
    for sym, rows in table.items():
        rows.sort(key=lambda r: r["ex_date"])
    return table


def _add(table, sym, r):
    if not isinstance(r, dict):
        return
    sym = sym or r.get("symbol")
    ex = r.get("ex_date") or r.get("effective_date") or r.get("process_date")
    try:
        ratio = float(r.get("ratio") or 0) or (float(r.get("new_rate") or 0) /
                                               float(r.get("old_rate") or 1) or 0)
    except (TypeError, ValueError, ZeroDivisionError):
        return
    if sym and ex and ratio and ratio != 1.0:
        table.setdefault(sym, []).append({"ex_date": str(ex)[:10], "ratio": ratio})


def adjust_bars(bars, factor):
    """Volumes times the factor, prices over it. A dollar value is unchanged."""
    if factor == 1.0:
        return bars
    out = []
    for b in bars:
        if b is None:              # a minute the name did not trade in stays absent (CL-5)
            out.append(None)
            continue
        c = dict(b)
        for k in ("o", "h", "l", "c", "vw"):
            if isinstance(c.get(k), (int, float)):
                c[k] = c[k] / factor
        if isinstance(c.get("v"), (int, float)):
            c["v"] = c["v"] * factor
        out.append(c)
    return out


def adjust_day_bars(day_bars, splits, day, asof=None):
    """One day's bars as they may be read on `asof` (default: the day itself)."""
    asof = asof or day
    if splits is None:
        return day_bars
    return {s: adjust_bars(bars, splits.factor(s, day, asof)) for s, bars in day_bars.items()}


def adjust_history(history, splits, asof):
    """{symbol: [(day, bars), ...]} adjusted to the splits known on `asof`."""
    if splits is None:
        return history
    return {s: [(d, adjust_bars(bars, splits.factor(s, d, asof))) for d, bars in rows]
            for s, rows in history.items()}


class AdjustingFeed:
    """The gate with splits in it: every bar the replay can see is adjusted on the way out.

    Wrapping the gate rather than the callers means there is no path to an unadjusted bar: the
    clock and the adjustment sit in the same object, and the decision code only ever reads through
    it.
    """

    def __init__(self, feed, splits):
        self._feed = feed
        self._splits = splits
        self.access_log = getattr(feed, "access_log", [])

    def session(self, day):
        return AdjustingSession(self._feed.session(day), self._splits, day)


class AdjustingSession:
    def __init__(self, session, splits, day):
        self._s = session
        self._splits = splits
        self.day = day

    def advance_to(self, minute):
        return self._s.advance_to(minute)

    @property
    def now(self):
        return self._s.now

    def bars(self, symbol, upto=None):
        return adjust_bars(self._s.bars(symbol, upto), self._splits.factor(symbol, self.day, self.day))

    def history(self, symbol, sessions):
        return [(d, adjust_bars(bars, self._splits.factor(symbol, d, self.day)))
                for d, bars in self._s.history(symbol, sessions)]

    def day_bars(self, symbol):
        return self._s.day_bars(symbol)


def gated_feed(store, days, splits=None, **kw):
    """The one place a replay gets its data: the shipped gate, with splits applied inside it."""
    from .gate import BlindFeed
    feed = BlindFeed(store, days, **kw)
    return AdjustingFeed(feed, splits) if splits is not None else feed


# ---------------------------------------------------------------- the fetch
def parse_actions(body):
    """Alpaca's corporate actions response to {symbol: [{ex_date, ratio}]}, defensively."""
    out = {}
    actions = (body or {}).get("corporate_actions") or {}
    rows = []
    for key in ("forward_splits", "reverse_splits"):
        rows.extend(actions.get(key) or [])
    if not rows and isinstance(actions, list):
        rows = actions
    for r in rows:
        sym = r.get("symbol")
        ex = r.get("ex_date") or r.get("effective_date") or r.get("process_date")
        if not sym or not ex:
            continue
        try:
            ratio = float(r.get("ratio") or 0) or (float(r.get("new_rate") or 0) /
                                                   float(r.get("old_rate") or 1) or 0)
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if ratio and ratio != 1.0:
            out.setdefault(sym, []).append({"ex_date": str(ex)[:10], "ratio": ratio})
    return out


def fetch(client, symbols, start, end, types="forward_split,reverse_split"):
    """Pull split records through the same (http_code, body) client shape the engine uses."""
    params = {"symbols": ",".join(sorted(symbols)), "types": types, "start": start, "end": end}
    code, body = client.get("/v1/corporate-actions", params)
    if code != 200:
        raise RuntimeError("corporate actions: HTTP %s %s" % (code, str(body)[:200]))
    return parse_actions(body)


def write(path, table):
    json.dump({"source": "alpaca corporate actions, forward and reverse splits",
               "splits": table}, open(path, "w"), indent=1)
    return path


def write_applied(path, rows):
    """The applied-splits log as jsonl, one row per split that restated a bar (§2)."""
    with open(path, "w") as f:
        for r in rows or ():
            f.write(json.dumps(r, sort_keys=True) + "\n")
    return path
