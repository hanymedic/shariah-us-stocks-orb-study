"""The candidate dump: every minute a name satisfied at least some of the seven conditions.

The condition ablation ("do seven conditions beat three") and the entry-window sweep both filter
this file instead of re-running the replay, so it has to carry everything those two questions need
and nothing that has to be re-derived from the market:

  per candidate minute: the seven flags, the ask (and bid, when the tape holds it), the relative
  strength against QQQ, and the values the flags were computed from;
  per day, once: the day's bars, so a filter can re-score a name without touching the store.

Shape. One gzip JSONL per calendar year per kind, so a five-year dump is a handful of files and a
filter can stream one year at a time:

    <out>/candidates-<year>.jsonl.gz   one row per (day, minute, symbol) with score >= 1
    <out>/bars-<year>.jsonl.gz         one row per day: {"day": ..., "bars": {symbol: [bars]}}

Honesty rules this file keeps:
- the flags are computed on bars read through the gate, so a row can never see a later minute;
- a flag whose evidence is missing is null, never false: conditions 1's ask half and 7 need a
  quote, and a name-minute with no recorded path has neither. `score` counts true flags only and
  `score_known` says how many were decidable, so a filter that needs all seven can require
  score_known == 7 instead of silently reading a null as a failure;
- a minute is recorded when at least one flag is true, including minutes outside the entry window,
  because the window is a condition the sweep varies and not a property of the dump;
- the bars row is stamped with the feed kind, so a dump from a synthetic path can never be read as
  a SIP dump.
"""
import gzip
import json
import os

FLAGS = ("c1", "c2", "c3", "c4", "c5", "c6", "c7")


class Dumper:
    """Writes the per-year candidate and bars files and counts what it wrote."""

    def __init__(self, out_dir, compress=True):
        self.out_dir = out_dir
        os.makedirs(out_dir, exist_ok=True)
        self.compress = compress
        self._cand = {}
        self._bars = {}
        self.rows = 0
        self.days = 0
        self.bytes = {}
        self.by_year = {}
        self.stats = {}
        # MR11: the same counts per session, so a report cut at the holdout boundary prints its own
        # sessions' rows and not the run's (§11.5)
        self.day_stats = {}

    def _open(self, kind, year):
        cache = self._cand if kind == "candidates" else self._bars
        if year not in cache:
            name = "%s-%s.jsonl%s" % (kind, year, ".gz" if self.compress else "")
            path = os.path.join(self.out_dir, name)
            fh = gzip.open(path, "wt", encoding="utf-8") if self.compress else open(path, "w")
            cache[year] = (fh, path)
        return cache[year][0]

    def start_day(self, day, day_bars, source_kind="recorded"):
        """The day's bars, once, before its candidate rows."""
        year = str(day)[:4]
        fh = self._open("bars", year)
        fh.write(json.dumps({"day": str(day), "source": source_kind,
                             "bars": day_bars}, sort_keys=True) + "\n")
        self.days += 1
        self.day_stats.setdefault(str(day), _new_stats())

    def row(self, row):
        year = str(row["day"])[:4]
        fh = self._open("candidates", year)
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        self.rows += 1
        self.by_year[year] = self.by_year.get(year, 0) + 1
        _count(self.stats.setdefault(year, _new_stats()), row)
        _count(self.day_stats.setdefault(str(row["day"]), _new_stats()), row)

    def close(self):
        for cache in (self._cand, self._bars):
            for _year, (fh, path) in cache.items():
                fh.close()
                self.bytes[os.path.basename(path)] = os.path.getsize(path)
        return self.summary()

    def summary(self):
        return {"rows": self.rows, "days": self.days, "by_year": dict(self.by_year),
                "files": dict(self.bytes), "bytes": sum(self.bytes.values()),
                "years": _years(self.stats),
                "by_day": {d: _plain(st) for d, st in sorted(self.day_stats.items())},
                "null_rule": NULL_RULE}


NULL_RULE = ("a flag with missing evidence is null, never false; a filter that needs all seven "
             "conditions must require score_known == 7")


def _new_stats():
    return {"rows": 0, "score": {}, "score_known": {}, "c1_null": 0, "c7_null": 0}


def _plain(st):
    return {"rows": st["rows"], "score": dict(sorted(st["score"].items())),
            "score_known": dict(sorted(st["score_known"].items())),
            "c1_null": st["c1_null"], "c7_null": st["c7_null"]}


def _count(st, row):
    st["rows"] += 1
    sc = str(row.get("score", 0))
    st["score"][sc] = st["score"].get(sc, 0) + 1
    sk = str(row.get("score_known", 0))
    st["score_known"][sk] = st["score_known"].get(sk, 0) + 1
    flags = row.get("flags") or {}
    if flags.get("c1") is None:
        st["c1_null"] += 1
    if flags.get("c7") is None:
        st["c7_null"] += 1


def _years(stats):
    years = {}
    for year in sorted(stats):
        st = stats[year]
        rows = st["rows"] or 1
        years[year] = {
            "year": year,
            "rows": st["rows"],
            "score": dict(sorted(st["score"].items())),
            "score_known": dict(sorted(st["score_known"].items())),
            "c1_null": st["c1_null"], "c7_null": st["c7_null"],
            "c1_null_share": round(st["c1_null"] / rows, 4),
            "c7_null_share": round(st["c7_null"] / rows, 4),
            "all_seven_decidable_share": round(st["score_known"].get("7", 0) / rows, 4),
        }
    return years


def summary_for_days(summary, keep):
    """The dump's summary over the sessions `keep(day)` accepts (MR11, §11.5).

    After the unseal each report prints its own sessions' candidate rows. The per-year files hold
    both parts of a year that straddles the boundary, so the file names and sizes are the run's and
    are named as such; every count is rebuilt from the per-session counts. A summary without them (a
    dump written before they were kept) cannot be cut and is returned with its counts withheld.
    """
    by_day = (summary or {}).get("by_day")
    if by_day is None:
        return {"files": (summary or {}).get("files"), "null_rule": NULL_RULE,
                "not_cut": "the dump records no per-session counts, so the part's are unknown"}
    stats = {}
    mine = {d: st for d, st in by_day.items() if keep(str(d))}
    for d, st in mine.items():
        y = stats.setdefault(str(d)[:4], _new_stats())
        y["rows"] += int(st.get("rows") or 0)
        y["c1_null"] += int(st.get("c1_null") or 0)
        y["c7_null"] += int(st.get("c7_null") or 0)
        for key in ("score", "score_known"):
            for k, n in (st.get(key) or {}).items():
                y[key][k] = y[key].get(k, 0) + int(n)
    years = _years({y: st for y, st in stats.items() if st["rows"]})
    return {"rows": sum(y["rows"] for y in years.values()), "days": len(mine),
            "by_year": {y: v["rows"] for y, v in years.items()},
            "files": summary.get("files"), "files_note": "the run's files: a year may hold both parts",
            "years": years, "by_day": mine, "null_rule": NULL_RULE}


def baseline_vector(history_symbol_rows, minutes):
    """Mean volume per minute index over the prior sessions, computed once per symbol per day."""
    n = max([len(bars) for _d, bars in history_symbol_rows] or [0])
    n = min(n, minutes)
    out = [None] * n
    for i in range(n):
        # the prior sessions are minute-indexed, so bars[i] is the same CLOCK minute there, and a
        # name that had no bar in that minute contributes nothing rather than the next minute's value
        vals = [bars[i]["v"] for _d, bars in history_symbol_rows
                if len(bars) > i and bars[i] is not None]
        out[i] = (sum(vals) / len(vals)) if vals else None
    return out


def score_of(flags):
    """(score, score_known): true flags, and how many flags had evidence at all."""
    known = [v for v in flags.values() if v is not None]
    return sum(1 for v in known if v), len(known)


def minute_rows(day, i, symbols, seen, series, base_vec, qqq_bars, source, in_play=None,
                halted=None, entry_window=None):
    """Every name at bar i with at least one condition true, as dump rows."""
    from . import signals as sig
    halted = halted or set()
    rows = []
    qqq_gain = sig.gain_from_open(qqq_bars, i) if qqq_bars and len(qqq_bars) > i else None
    for sym in symbols:
        bars = seen.get(sym) or []
        if i >= len(bars) or bars[i] is None:      # no candle in this minute: absent, not zero
            continue
        base = base_vec.get(sym)
        base_vol = base[i] if base and i < len(base) else None
        checks = sig.bar_checks(bars, i, series[sym], base_vol, qqq_bars)
        flags = {k: checks.get(k) for k in ("c1", "c2", "c3", "c4", "c5", "c6")}
        ask = bid = None
        path = source.path(sym, i + 1) if source is not None else None
        if path is not None:
            e = path.at((i + 1) * 60.0)
            if e is not None:
                _ts, bid, ask, _last = e
        orh = series[sym].at(i)["orh"]
        c1_bar = checks.get("c1")
        # condition 1 is close > ORH AND ask > ORH: without an ask the compound is null and the
        # bar half is kept beside it, so a filter can use the evidence that exists
        flags["c1"] = (bool(c1_bar) and ask > orh) if (ask is not None and orh is not None) else None
        if ask is not None and bid:
            mid = (ask + bid) / 2.0
            flags["c7"] = ((ask - bid) / mid * 100.0 <= sig.MAX_SPREAD_PCT) if mid else None
        else:
            flags["c7"] = None
        if sym in halted:
            continue
        score, known = score_of(flags)
        if score < 1:
            continue
        rs = (sig.gain_from_open(bars, i) - qqq_gain) if qqq_gain is not None else None
        s = series[sym].at(i)
        rows.append({
            "day": str(day), "minute": i + 1, "hhmm": hhmm(i), "symbol": sym,
            "flags": {k: flags.get(k) for k in FLAGS},
            "c1_bar": bool(c1_bar),
            "score": score, "score_known": known,
            "ask": ask, "bid": bid, "rs": rs,
            "close": bars[i]["c"], "vol": bars[i]["v"], "base_vol": base_vol,
            "orh": s["orh"], "vwap": s["vwap"], "ema9": s["ema9"],
            "entry_window": bool(entry_window and entry_window[0] <= i <= entry_window[1]),
            "in_play": (sym in in_play) if in_play is not None else None,
        })
    return rows


def hhmm(i):
    """Bar i closes at 09:30 + (i+1) minutes."""
    total = 9 * 60 + 30 + i + 1
    return "%02d:%02d" % (total // 60, total % 60)
