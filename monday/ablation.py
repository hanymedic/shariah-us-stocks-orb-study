#!/usr/bin/env python3
"""Condition ablation: does seven conditions beat three, measured on the development window only.

This is measurement, not a strategy change. It takes the candidate minutes a replay produced (day,
symbol, minute, the seven condition flags, and the ask at that minute), re-runs the gate with
conditions removed, and prices every trade it would have taken with the books' own fill model and
costs. Nothing here writes to a log the engine reads, and nothing here changes a live rule.

Rules it obeys, in code:
  * the sealed holdout is refused, not filtered: a day at or after `holdout_start` raises and the
    refusal is counted and printed, so the output cannot look as if the holdout had been included;
  * the gate is the engine's own: conditions are the flags the signal code wrote, not recomputed here;
  * one fill model for every variant, and it is the run's own (GR-25): the entry rests at the §6
    limit against the recorded ask path from the decision instant, the stop triggers on the bar's low
    and the target on its high through `books.exit_for_bar`, the stop sells at the bid or the level,
    the flatten is the session's own ten minutes before the exchange's close (from the calendar, so a
    half day flattens at 12:50), and the costs are the books' commission and slippage. The tool used
    to trigger on the bar's close, buy the ask and flatten at a fixed 15:50, which measured a
    different model from the one the run trades;
  * the recorded ask path (`--tape`) is required and there is no fallback: without a path there is no
    entry, and a trade priced off the bar's close is a trade the §6 limit never got; the boundary
    comes from the seal and `--holdout-start` is only an assertion against it;
  * the account constraints are the books': two slots, 20% of equity, a 30-minute cooldown, one
    position per name, no re-entry after a stop.

The dump arrives sharded: one directory per replay shard, each holding per-year files
(`shard-<i>/candidates-<year>.jsonl.gz`, `shard-<i>/bars-<year>.jsonl.gz`), because each shard's
process opens its own files for writing. The reader globs every shard directory, not one file per
year and not the first directory it finds, and then proves the coverage rather than trusting it:
shards must cover disjoint days, and together they must be the development window. If they do not,
the run is refused and no report is written.

Usage:
    python3 -m monday.ablation --candidates /var/lib/paper-trading/replay/candidates \
        --bars /var/lib/paper-trading/replay/candidates \
        --tape /var/lib/paper-trading/replay/data --home /var/lib/paper-trading \
        --dev-days 1400 --out ablation.json --report ablation.md

    # or, with explicit files (the sample dump, a single year):
    python3 -m monday.ablation --candidates candidates-2025.jsonl.gz --bars bars-2025.jsonl.gz \
        --tape tape/2025-02-01.json --home .

The boundary is not an argument: it is read from the seal in `--home` (`HOLDOUT-SEAL.json`), and a
run with no seal is refused. `--holdout-start`, when given, only asserts the seal's value and refuses
when the two disagree, the way `--rules-final` does.
"""
import argparse
import glob
import itertools
import json
import os
import re
import sys

from .replay import bars as bars_mod
from .replay import books as books_mod
from .replay import engine as replay_engine
from .replay import holdout as holdout_mod
from .replay import quote_source as qs
from .replay import tape_coverage as coverage_mod

CONDITIONS = ["c1", "c2", "c3", "c4", "c5", "c6", "c7"]
CONDITION_NAMES = {
    "c1": "close and ask above the opening range high",
    "c2": "price above session VWAP",
    "c3": "price above EMA9 of one-minute closes",
    "c4": "a green candle",
    "c5": "volume at least 1.5x the same minute's 20-session average",
    "c6": "gain from the open beats QQQ's",
    "c7": "NBBO spread at or under 0.30%",
}
BUCKETS = [("09:39-10:30", "09:39", "10:30"), ("10:30-11:30", "10:30", "11:30"),
           ("11:30-13:00", "11:30", "13:00"), ("13:00-14:30", "13:00", "14:30"),
           ("14:30-15:30", "14:30", "15:30")]


class HoldoutRefused(RuntimeError):
    """A candidate day sits inside the sealed holdout. The tool refuses rather than filters."""


class ShardCoverageError(RuntimeError):
    """The shard directories do not add up to the development window. Refused, not patched over."""


class ModelDisagreement(RuntimeError):
    """The config asks for a fill or cost model that is not the run's. Refused, never merged."""


DUMP_FILES = {"candidates": "candidates-*.jsonl.gz", "bars": "bars-*.jsonl.gz"}
_DAY_FILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")


def expand_inputs(paths, kind):
    """Every dump file of `kind` reachable from the given inputs.

    An input may be a dump root holding `shard-*/` directories, one shard directory, or a file. A
    directory yields every `shard-*/<kind>-<year>.jsonl.gz` under it, so a root with eight shards
    and a year's files in each is read whole. Nothing is taken from the first directory found.
    """
    if isinstance(paths, str):
        paths = [paths]
    found = []
    for p in (paths or []):
        if os.path.isdir(p):
            hits = sorted(glob.glob(os.path.join(p, "shard-*", DUMP_FILES[kind])))
            if not hits:                     # a single shard directory, or a directory of plain files
                hits = sorted(glob.glob(os.path.join(p, DUMP_FILES[kind])))
            if not hits:
                raise FileNotFoundError("no %s files under %s (looked for shard-*/%s)"
                                        % (kind, p, DUMP_FILES[kind]))
            found.extend(hits)
        else:
            found.append(p)
    out, seen = [], set()
    for f in found:                          # a root and one of its shards may both be named
        key = os.path.realpath(f)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def check_shards(days_by_file, dev_days=None, kind="bars"):
    """The shards are disjoint and together they are the development window.

    `days_by_file` maps each file to the days it holds. A day in two files means the shards overlap
    and the dump is not what it claims; a total that is not the window means a shard is missing,
    short, or covering days it should not. Either way the run is refused, because a report computed
    over a partial window would look like a result.
    """
    owner, overlaps = {}, []
    for path, days in (days_by_file or {}).items():
        for d in sorted(days):
            if d in owner:
                overlaps.append({"day": d, "first": owner[d], "again": path})
            else:
                owner[d] = path
    total = len(owner)
    out = {"kind": kind, "files": len(days_by_file or {}), "days": total,
           "first_day": min(owner) if owner else None, "last_day": max(owner) if owner else None,
           "overlaps": overlaps, "expected_days": (int(dev_days) if dev_days is not None else None),
           "asserted": dev_days is not None}
    if overlaps:
        raise ShardCoverageError(
            "%d day(s) appear in more than one %s shard file, so the shards are not disjoint: %s"
            % (len(overlaps), kind, ", ".join("%s in %s and %s" % (o["day"], os.path.basename(os.path.dirname(o["first"])),
                                                                   os.path.basename(os.path.dirname(o["again"])))
                                               for o in overlaps[:5])))
    if dev_days is not None and total != int(dev_days):
        raise ShardCoverageError(
            "%d distinct days across %d %s shard file(s), and the development window is %d: the shards "
            "do not add up to the window (first %s, last %s). The report is refused rather than written "
            "over a partial window." % (total, len(days_by_file or {}), kind, int(dev_days),
                                        out["first_day"], out["last_day"]))
    return out


def _open(path):
    if str(path).endswith(".gz"):
        import gzip
        return gzip.open(path, "rt")
    return open(path)


def load_candidates(paths, holdout_start=None, coverage=None):
    """Read the replay's candidate dump in its own encoding, from every shard.

    The input may be shard directories or files; `expand_inputs` finds every per-year file under
    every shard. One row per (day, minute, symbol) where at least one condition is true, all day: the
    entry window is a flag on the row, not a filter, so the cutoff sweep can use the out-of-window
    minutes. A flag whose evidence is missing is NULL, never false, so `flags` is kept as it arrives
    and the gate treats a null kept condition as undecidable rather than failed.

    `coverage`, when given, is filled with the days each file held, for `check_shards`.
    """
    paths = expand_inputs(paths, "candidates")
    rows, refused = [], 0
    for path in paths:
        days = set()
        if coverage is not None:
            coverage[path] = days
        with _open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                day = str(r.get("day") or "")
                if coverage is not None and day:
                    days.add(day)
                if holdout_start and day >= str(holdout_start):
                    refused += 1
                    continue
                flags = r.get("flags") or {c: r.get(c) for c in CONDITIONS}
                rows.append({"day": day, "symbol": r.get("symbol"),
                             "minute": r.get("hhmm") or r.get("minute") or "",
                             "cond": {c: flags.get(c) for c in CONDITIONS},
                             "ask": r.get("ask"), "rel_strength": r.get("rs"),
                             "score_known": r.get("score_known"), "score": r.get("score"),
                             "entry_window": r.get("entry_window"), "in_play": r.get("in_play"),
                             "bid": r.get("bid"), "close": r.get("close")})
    if refused:
        raise HoldoutRefused("%d candidate rows are on or after the sealed holdout start %s; the "
                             "ablation does not read them" % (refused, holdout_start))
    return rows


def load_bars(paths, holdout_start=None, coverage=None):
    """The bars file the replay writes, from every shard: one JSONL row per day holding its bars.

    The bars carry every session the shard ran, including a session where no condition was ever
    true, so they are what the coverage check counts. A day at or after the holdout start is refused
    here too: the tool does not read the sealed period even where it only holds bars.
    """
    paths = expand_inputs(paths, "bars")
    out, refused = {}, 0
    for path in paths:
        days = set()
        if coverage is not None:
            coverage[path] = days
        with _open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                day = str(r.get("day") or "")
                if coverage is not None and day:
                    days.add(day)
                if holdout_start and day >= str(holdout_start):
                    refused += 1
                    continue
                bars = r.get("bars") or {}
                if isinstance(bars, list):                     # one row per (day, symbol)
                    out.setdefault(day, {})[r.get("symbol")] = bars
                else:
                    out.setdefault(day, {}).update(bars)
    if refused:
        raise HoldoutRefused("%d bar rows are on or after the sealed holdout start %s; the ablation "
                             "does not read them" % (refused, holdout_start))
    return out


def store_root(paths):
    """The directory the store lives in, from the tape inputs.

    The store holds `tape/<day>.json` beside `days.json` and `session-overrides.json`, so a tape
directory's own name says where the store is: the parent of a `tape/` directory, and the directory
itself otherwise.
    """
    for p in (paths or []):
        if os.path.isdir(p):
            full = os.path.abspath(p)
            return os.path.dirname(full) if os.path.basename(full) == "tape" else full
    if paths:
        return os.path.dirname(os.path.abspath(paths[0]))
    return os.path.abspath(".")


def expand_tape(paths):
    """Every tape file named, or every `<day>.json` under a tape directory.

    A tape file is `{symbol: {"<minute index>": [[seconds, bid, ask, last], ...]}}`, the shape
    `tape_fetcher` writes and the replay reads. A directory may be the `tape/` directory itself or a
    store root holding one; the two state files beside the tape are not days and are skipped.
    """
    if isinstance(paths, str):
        paths = [paths]
    found = []
    for p in (paths or []):
        if os.path.isdir(p):
            hits = sorted(glob.glob(os.path.join(p, "*.json")))
            if not hits and os.path.isdir(os.path.join(p, "tape")):
                hits = sorted(glob.glob(os.path.join(p, "tape", "*.json")))
            # a day file is named for its day. Anything else in the directory - the tape's own state,
            # the session calendar, a report someone wrote beside it - is not a day, and reading it as
            # one would invent a session out of whatever it holds.
            hits = [h for h in hits if _DAY_FILE.match(os.path.basename(h))]
            if not hits:
                raise FileNotFoundError("no tape files under %s (looked for <day>.json, then tape/<day>.json)"
                                        % p)
            found.extend(hits)
        else:
            found.append(p)
    out, seen = [], set()
    for f in found:
        key = os.path.realpath(f)
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out


def load_tape(paths, holdout_start=None, coverage=None):
    """The recorded ask path, by day: {day: {(symbol, day): {minute: RecordedPath}}}.

    The same shape `Store.tape` hands the replay, so the pricing below talks to the run's own
    `TapeQuoteSource` and not to a second reader. A day at or after the holdout start is refused here
    as it is in the bars: the tool does not read the sealed period.
    """
    from .replay.quote_source import RecordedPath
    paths = expand_tape(paths)
    out, refused = {}, []
    for path in paths:
        day = os.path.basename(path)[:-5]
        if coverage is not None:
            coverage[path] = day
        if holdout_start and day >= str(holdout_start):
            refused.append(day)
            continue
        with open(path) as f:
            raw = json.load(f)
        per_day = out.setdefault(day, {})
        for sym, per in raw.items():
            per_day[(sym, day)] = {int(m): RecordedPath([tuple(e) for e in evs], None)
                                   for m, evs in per.items()}
    if refused:
        raise HoldoutRefused("%d tape day(s) are on or after the sealed holdout start %s: %s. The "
                             "ablation does not read them" % (len(refused), holdout_start, ", ".join(sorted(refused)[:5])))
    return out


def load_session_ends(root):
    """{day: the bar index of the exchange's close} from the store's session calendar.

    The replay's own reader, so the flatten this tool uses is the flatten the run uses. A half day
    closes at 13:00 (index 209) and flattens ten minutes before that, at 12:50.
    """
    from .replay import cli as cli_mod

    class _Root:
        def __init__(self, path):
            self.root = path

    return cli_mod.load_session_ends(_Root(root))


def require_session_ends(root, days, allow_missing=False):
    """The calendar, or the replay's own refusal when a real run has none."""
    from .replay import cli as cli_mod

    class _Root:
        def __init__(self, path):
            self.root = path

    return cli_mod.require_session_ends(_Root(root), days, allow_missing=allow_missing)


def gate(cond, keep):
    """(decided, passes). A null kept condition is undecidable, never a failed condition."""
    decided, passes = True, True
    for c in keep:
        v = (cond or {}).get(c)
        if v is None:
            decided = False
            continue
        if not v:
            passes = False
    return decided, passes


def _model(cfg):
    """The book whose exits and costs price every trade: the run's, with the config checked against it.

    The tool used to carry its own model - a close-based trigger, a synthetic bid of the close, a
    fixed 15:50 - so every "seven conditions beat three" figure was measured under a fill the run
    never produces. There is one model now and it lives in monday/replay/books.py. A config that asks
    for different numbers is refused by name rather than silently ignored: two models that disagree
    is how the old figure got published.
    """
    books_values = {"stop_loss_pct": books_mod.STOP_PCT * 100.0,
                    "take_profit_pct": books_mod.TARGET_PCT * 100.0,
                    "commission_per_share": books_mod.COMMISSION_PER_SHARE,
                    "slippage_pct": books_mod.SLIP_BPS / 100.0}
    bad = ["%s %s in the config and %s in the books" % (k, cfg[k], v)
           for k, v in books_values.items() if k in cfg and abs(float(cfg[k]) - v) > 1e-9]
    for k in ("flat_by", "spread_bps"):
        if k in cfg:
            bad.append("%s %s in the config, and neither is a parameter: the flatten is the "
                       "session's and the exit price is the tape's bid" % (k, cfg[k]))
    if bad:
        raise ModelDisagreement(
            "the ablation prices with the run's own fill model and costs, and this config asks for a "
            "different one: %s. Nothing was run." % "; ".join(bad))
    return books_mod.BookSpec("ablation")


def _bar_index(minute):
    """The bar index whose close is `minute`: bar i closes at 09:30 + i + 1 minutes."""
    hh, mm = [int(x) for x in str(minute).split(":")]
    return (hh * 60 + mm) - (9 * 60 + 30) - 1


def _hhmm(i):
    """The HH:MM at which bar i closes."""
    t = 9 * 60 + 30 + int(i) + 1
    return "%02d:%02d" % (t // 60, t % 60)


def price_trade(row, day_bars, source, day_open, cfg, spec, flat_i,
                latency_s=replay_engine.DECISION_LATENCY_S):
    """One candidate minute, priced by the run's own entry and exit rules.

    Returns the trade, or a record with filled False when the §6 limit never came back to the order.
    Nothing here reads a bar's close as a fill: the entry fills only on the recorded ask path, the
    stop triggers on the bar's low and fills at the bid or at the level when the quote is unusable,
    and the target needs a print a cent through it. A minute whose low reached the stop and closed
    above it is a stop, because that is what the broker's leg does.
    """
    sym = row["symbol"]
    ask = float(row.get("ask") or 0)
    i = _bar_index(row["minute"])
    lim = books_mod.entry_limit(ask)
    # the span, not the single minute: the order is sent at the decision instant in minute i+1, and
    # §9's cancel window reaches into i+3 - the same span the replay asks its own source for
    path = source.path_span(sym, i + 1, i + 3)
    # EA-20: the same arrival rule the replay prices its entries with
    rec = books_mod.rest_against_path(path, lim["limit"],
                                      replay_engine.entry_window_start_s(i, latency_s), 10.0,
                                      arrival_s=replay_engine.ORDER_ARRIVAL_S, prior_ask=ask)
    out = {"symbol": sym, "i": i, "minute": row["minute"], "ask": ask, "limit": lim["limit"],
           "offset_cents": lim["offset_cents"], "filled": rec["filled"],
           "returned_within_60s": rec["returned_within_60s"]}
    if not rec["filled"]:
        return out
    entry = books_mod.paid_price(rec["fill_price"])
    stop = books_mod.stop_for(spec, entry)
    target = books_mod.target_for(spec, entry)
    pos = {"entry": entry, "stop": stop, "target": target, "floor": None, "trail": None, "hwm": entry}
    bars = day_bars.get(sym) or []
    # the flatten cannot be before the entry: a calendar that says so would sell a position in the
    # minute it was opened, so the entry minute is the latest the flatten can be
    last_i = max(int(flat_i), i + 1)
    for bar in bars[i + 1:last_i + 1]:
        if bar is None:
            continue
        on_fill_bar = int(bar["i"]) == i + 1
        probe = dict(pos)
        if on_fill_bar:
            # a high printed before the fill cannot reach the target; a stop there is ambiguous
            probe["target"] = None
        bid, defect = replay_engine._quote_at(source, sym, int(bar["i"]), day_open, trigger=True)
        # GR-25: the run's own stop price (§8.2, §11.4): the first usable recorded bid at or below the
        # stop inside the trigger minute, and on the fill bar only quotes after the fill (§7.8). A
        # single bid half a second into the minute is a price from before the market reached the stop.
        stop_path = replay_engine._stop_path(source, sym, int(bar["i"]),
                                             after_s=(rec.get("fill_t") if on_fill_bar else None))
        ex = books_mod.exit_for_bar(bar, probe, "stop_first", bid=bid, quote_defect=bool(defect),
                                    path=stop_path)
        if not ex:
            continue
        out.update({"filled": True, "entry": entry, "stop": stop, "target": target,
                    "exit": ex["price"], "rule": ex["kind"], "at": _hhmm(bar["i"]),
                    "ambiguous": bool(ex.get("ambiguous") or on_fill_bar),
                    "fill_source": ex.get("fill_source"), "defect": defect})
        return out
    # the flatten: the session's own minute, ten minutes before the exchange's close. GR-25: priced
    # as the run prices it (§11.6) - the bid standing at that bar's close, or, with no usable quote,
    # the close of the last bar at or before it. Never the entry: a price invented from another
    # minute is a number that looks real and is not, so with no bar at all the exit is unpriced.
    close = replay_engine._last_close_at_or_before(bars, last_i)
    if close is None:
        out.update({"filled": True, "unpriced": True, "entry": entry, "stop": stop, "target": target})
        return out
    px, src, defect = replay_engine._exit_price_q(source, sym, int(last_i), close, day_open)
    out.update({"filled": True, "entry": entry, "stop": stop, "target": target,
                "exit": float(px), "rule": "time", "at": _hhmm(last_i), "ambiguous": False,
                "fill_source": src, "defect": defect})
    return out


def run_variant(candidates, bars, keep, cfg, tape, session_ends=None,
                latency_s=replay_engine.DECISION_LATENCY_S):
    """Every trade this gate would take, priced by the run's own model against the recorded tape.

    `tape` is the recorded ask path by day, {day: {(symbol, day): {minute: RecordedPath}}}: the shape
    the replay's store hands its own run. It is required and there is no fallback. A candidate whose
    §6 limit never came back is counted as unfilled, never priced off a bar's close.

    `session_ends` is the calendar's {day: the bar index of the exchange's close}, which is where the
    flatten comes from, so a half day flattens at 12:50. A day it does not name is treated as a 16:00
    session and the count of those days is reported.
    """
    spec = _model(cfg)
    equity = float(cfg.get("start_capital", 100000.0))
    position_pct = float(cfg.get("position_pct", 20.0))
    max_positions = int(cfg.get("max_positions", 2))
    cooldown = int(cfg.get("cooldown_minutes", 30))
    by_day = {}
    undecidable = 0
    for r in candidates:
        decided, passes = gate(r.get("cond"), keep)
        if not decided:
            undecidable += 1
            continue
        if passes:
            by_day.setdefault(str(r["day"]), []).append(r)
    trades = []
    unfilled = 0
    unpriced = 0
    no_calendar = []
    ends = session_ends or {}
    for day in sorted(by_day):
        rows = sorted(by_day[day], key=lambda r: (r.get("minute") or "", -(r.get("rel_strength") or 0)))
        open_positions, last_exit, stopped = [], {}, set()      # open_positions: [(symbol, exit_minute)]
        day_bars = bars_mod.normalise_day(bars.get(day) or {}, day=day)
        day_open = replay_engine._day_open(day)
        source = qs.TapeQuoteSource((tape or {}).get(day) or {}, day, day_open)
        if day not in ends:
            no_calendar.append(day)
        _close_i, flat_i = coverage_mod.session_bounds(day_bars, ends.get(day))
        for r in rows:
            sym, minute = r["symbol"], r.get("minute") or ""
            # a slot frees when the trade it holds exits, so the day can turn over more than twice
            open_positions = [(s2, m2) for (s2, m2) in open_positions if m2 and m2 > minute]
            if sym in stopped or len(open_positions) >= max_positions:
                continue
            if sym in last_exit and _mins(last_exit[sym], minute) < cooldown:
                continue
            if float(r.get("ask") or 0) <= 0:
                continue
            res = price_trade(r, day_bars, source, day_open, cfg, spec, flat_i, latency_s)
            if not res["filled"]:
                unfilled += 1
                continue
            if res.get("unpriced"):
                # no bar at or before the flatten minute: counted, never priced off the entry
                unpriced += 1
                continue
            entry, exit_px = res["entry"], res["exit"]
            qty = int(min(equity * position_pct / 100.0,
                          equity * 0.40 - len(open_positions) * equity * position_pct / 100.0) // entry)
            if qty < 1:
                continue
            gross = (exit_px - entry) * qty
            # the books' own cost lines: commission per share both sides, and 2 bps of notional per
            # execution, charged on the price paid and the price sold and never folded into them
            costs = (books_mod.COMMISSION_PER_SHARE * qty * 2
                     + books_mod.slip_cost(entry, qty) + books_mod.slip_cost(exit_px, qty))
            trades.append({"day": day, "symbol": sym, "minute": minute, "qty": qty,
                           "entry": entry, "exit": exit_px, "rule": res["rule"], "at": res["at"],
                           "limit": res["limit"], "ambiguous": res["ambiguous"],
                           "fill_source": res["fill_source"],
                           "gross": round(gross, 2), "costs": round(costs, 2),
                           "net": round(gross - costs, 2),
                           "pct": round((exit_px / entry - 1) * 100, 4)})
            open_positions.append((sym, res["at"]))
            last_exit[sym] = res["at"]
            if res["rule"] == "stop":
                stopped.add(sym)
    run_variant.undecidable = undecidable
    run_variant.unfilled = unfilled
    run_variant.unpriced = unpriced
    run_variant.days_without_calendar = no_calendar
    return trades


def summarise(trades, undecidable=0, unfilled=0, unpriced=0):
    n = len(trades)
    net = round(sum(t["net"] for t in trades), 2)
    wins = sum(1 for t in trades if t["net"] > 0)
    return {"trades": n, "net": net, "win_rate": round(wins / n * 100, 1) if n else None,
            "mean_net": round(net / n, 2) if n else None,
            "mean_pct": round(sum(t["pct"] for t in trades) / n, 4) if n else None,
            "undecidable": undecidable, "unfilled": unfilled, "unpriced": unpriced}


def _mins(a, b):
    try:
        ah, am = [int(x) for x in a.split(":")]
        bh, bm = [int(x) for x in b.split(":")]
        return (bh * 60 + bm) - (ah * 60 + am)
    except Exception:
        return 999


def _variant(candidates, bars, keep, cfg, tape, session_ends=None):
    trades = run_variant(candidates, bars, keep, cfg, tape, session_ends)
    return summarise(trades, getattr(run_variant, "undecidable", 0),
                     getattr(run_variant, "unfilled", 0), getattr(run_variant, "unpriced", 0))


def ablate(candidates, bars, cfg, tape, session_ends=None):
    """The full gate, every single removal, and the two- and three-condition subsets."""
    full_keep = list(CONDITIONS)
    base = _variant(candidates, bars, full_keep, cfg, tape, session_ends)
    rows = []
    for drop in CONDITIONS:
        keep = [c for c in full_keep if c != drop]
        s = _variant(candidates, bars, keep, cfg, tape, session_ends)
        rows.append({"variant": "without " + drop, "dropped": [drop], "kept": len(keep), **s,
                     "delta_trades": s["trades"] - base["trades"],
                     "delta_net": round(s["net"] - base["net"], 2)})
    subsets = []
    for k in (2, 3):
        for combo in itertools.combinations(CONDITIONS, k):
            s = _variant(candidates, bars, list(combo), cfg, tape, session_ends)
            subsets.append({"variant": "+".join(combo), "kept": k, **s,
                            "delta_trades": s["trades"] - base["trades"],
                            "delta_net": round(s["net"] - base["net"], 2)})
    subsets.sort(key=lambda r: -r["net"])
    return {"full": dict(base, variant="all seven"), "single_removals": rows,
            "subsets_best": subsets[:10], "subsets_all": subsets}


CUTOFFS = ("10:00", "10:30", "11:00", "11:30", "12:00", "13:00", "14:00", "15:30")

WINDOW_RATIONALE = (
    "Why a sweep and not the single 11:30 variant: 11:30 comes from someone else's search over about "
    "8,000 combinations, so one variant at one value proves nothing. A real effect shows as a smooth "
    "gradient across the sweep; a spike at exactly one value is noise. Read the row only against its "
    "neighbours, never on its own.")


def window_sweep(candidates, bars, cfg, tape, session_ends=None, cutoffs=CUTOFFS):
    """The gate with the entry cutoff moved through the session, priced trade by trade from the log.

    No replay is re-run: every candidate already carries its entry time, and a trade's outcome does
    not depend on the cutoff (it is priced from its own forward bars). A tighter cutoff only removes
    later trades, and because trades are processed in time order, removing a later one cannot change
    an earlier one. The one thing that does change is which later trades find a free slot, and that is
    the effect the sweep is meant to show.
    """
    base = _variant(candidates, bars, CONDITIONS, cfg, tape, session_ends)
    rows = []
    for cut in cutoffs:
        kept = [c for c in candidates if str(c.get("minute") or "") < cut]
        s = _variant(kept, bars, CONDITIONS, cfg, tape, session_ends)
        rows.append({"cutoff": cut, **s,
                     "delta_trades": s["trades"] - base["trades"],
                     "delta_net": round(s["net"] - base["net"], 2),
                     "mean_trade": s["mean_net"]})
    return {"baseline_cutoff": cutoffs[-1], "baseline": base, "rows": rows,
            "rationale": WINDOW_RATIONALE,
            "assumption": "each trade is priced from its own forward bars and the recorded path, so "
                          "the cutoff only removes later trades; no replay is re-run"}


def by_time_of_day(candidates, bars, cfg, tape, session_ends=None):
    """The same gate, the same trades, bucketed by the minute they were entered."""
    trades = run_variant(candidates, bars, CONDITIONS, cfg, tape, session_ends)
    out = []
    for label, start, end in BUCKETS:
        rows = [t for t in trades if start <= t["minute"] < end]
        out.append(dict(summarise(rows), bucket=label))
    return out


def report_md(doc):
    lines = ["# Condition ablation, development window only", "",
             "Gate as built: seven conditions. Costs: the books' commission per share both sides plus "
             "2 bps of notional per execution. Fill model, and it is the run's own: the entry rests at "
             "the §6 limit against the recorded ask path from the decision instant and fills only when "
             "the ask comes back to it; the stop triggers on the bar's low and sells at the bid, or at "
             "the level when the quote is unusable; the target needs a print a cent through it; the "
             "flatten is the session's own, ten minutes before the exchange's close, so a half day "
             "flattens at 12:50. Two slots, 20% size, 30-minute cooldown, no re-entry after a stop.", "",
             "A candidate whose limit never came back is counted as **unfilled**, not as a trade: "
             "buying the ask would fill every one of them and flatter every variant.", "",
             "**The sealed holdout is not read by this tool. Any candidate or bar row on or after the "
             "holdout start is refused and the run stops with a message; nothing here is filtered "
             "silently.**", ""]
    sh = (doc.get("inputs") or {}).get("shards") or {}
    if sh:
        lines += ["**Dump coverage:** %s distinct day(s) across %s bars shard file(s), first %s, last %s, "
                  "and %s candidate day(s). %s" % (
                      sh.get("days"), sh.get("files"), sh.get("first_day"), sh.get("last_day"),
                      sh.get("candidate_days"),
                      ("Asserted equal to the development window of %s days; the shards are disjoint."
                       % sh.get("expected_days")) if sh.get("asserted") else
                      "The development window's length was not supplied, so equality was not asserted; "
                      "disjointness was checked."), ""]
    lines += [
             "## All seven, as the baseline", "",
             "| gate | trades | net after costs | win rate | mean net |", "|---|---|---|---|---|",
             "| all seven | %s | %s | %s | %s |" % (doc["full"]["trades"], doc["full"]["net"],
                                                   doc["full"]["win_rate"], doc["full"]["mean_net"]), "",
             "Unfilled at the §6 limit: %s. Undecidable: %s." % (
                 doc["full"].get("unfilled"), doc["full"].get("undecidable")), "",
             "## One condition removed at a time", "",
             "| removed | condition | trades | change in trades | net after costs | change in net | win rate |",
             "|---|---|---|---|---|---|---|"]
    for r in doc["single_removals"]:
        lines.append("| without %s | %s | %s | %+d | %s | %+0.2f | %s |" % (
            r["dropped"][0], CONDITION_NAMES.get(r["dropped"][0], ""), r["trades"], r["delta_trades"],
            r["net"], r["delta_net"], r["win_rate"]))
    lines += ["", "## Best two- and three-condition subsets", "",
              "| kept | trades | net after costs | win rate | change in net vs all seven |",
              "|---|---|---|---|---|"]
    for r in doc["subsets_best"]:
        lines.append("| %s | %s | %s | %s | %+0.2f |" % (r["variant"], r["trades"], r["net"],
                                                         r["win_rate"], r["delta_net"]))
    sw = doc.get("window_sweep") or {}
    if sw:
        lines += ["", "## Entry-window cutoff sweep", "", sw["rationale"], "",
                  "| entry cutoff | trades | net after costs | win rate | average trade | change in net vs %s |" %
                  sw["baseline_cutoff"], "|---|---|---|---|---|---|"]
        for r in sw["rows"]:
            lines.append("| %s | %s | %s | %s | %s | %+0.2f |" % (
                r["cutoff"], r["trades"], r["net"], r["win_rate"], r["mean_trade"], r["delta_net"]))
        lines += ["", "Assumption: " + sw["assumption"] + "."]
    tod = doc.get("time_of_day")
    if tod:
        lines += ["", "## Trades by entry time", "", "| window | trades | net after costs | win rate | mean pct |",
                  "|---|---|---|---|---|"]
        for r in tod:
            lines.append("| %s | %s | %s | %s | %s |" % (r["bucket"], r["trades"], r["net"],
                                                         r["win_rate"], r["mean_pct"]))
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidates", required=True, nargs="+",
                    help="the dump: a root holding shard-*/ directories, a shard directory, or "
                         "candidates-<year>.jsonl.gz files")
    ap.add_argument("--bars", required=True, nargs="+",
                    help="the same, for bars-<year>.jsonl.gz")
    ap.add_argument("--tape", required=True, nargs="+",
                    help="the recorded ask path: the store's tape directory (holding <day>.json), a "
                         "store root holding one, or the files. Required: without a path there is no "
                         "entry, and this tool will not price a trade off a bar's close")
    ap.add_argument("--home", default=None,
                    help="an assertion only: the boundary is read from the one seal at the data root "
                         "(<store>/HOLDOUT-SEAL.json). A seal here that the data root does not hold, "
                         "or that disagrees with it, is refused")
    ap.add_argument("--holdout-start", default=None,
                    help="an assertion only: refused when it disagrees with the seal, the way "
                         "--rules-final is. It is never a substitute for the seal")
    ap.add_argument("--dev-days", type=int, default=None,
                    help="the number of sessions in the development window. Required when reading "
                         "shard directories: the shards must add up to it or the run is refused")
    ap.add_argument("--config", default=None, help="JSON with the size parameters")
    ap.add_argument("--out", default="ablation.json")
    ap.add_argument("--report", default="ablation.md")
    ap.add_argument("--no-session-calendar", action="store_true",
                    help="accept 16:00 sessions for a fixture store with no session-overrides.json. A "
                         "real run without the calendar is refused: a half day would flatten at 15:50 "
                         "on post-close prints")
    ap.add_argument("--with-time-of-day", action="store_true",
                    help="also bucket the trades by entry time (off by default: the cutoff sweep is the "
                         "diagnostic the user asked for)")
    args = ap.parse_args(argv)
    cfg = {"stop_loss_pct": 0.65, "take_profit_pct": 1.30, "start_capital": 100000.0, "position_pct": 20.0,
           "max_positions": 2, "cooldown_minutes": 30, "commission_per_share": 0.005, "slippage_pct": 0.02}
    if args.config:
        cfg.update(json.load(open(args.config)))
    root = store_root(args.tape)
    # GR-25 (§11.5): the seal is one file at the data root, <store>/HOLDOUT-SEAL.json, the one the
    # replay, the fetcher and the coverage gate read. --home is no longer where the boundary comes
    # from: a seal there that the data root does not hold, or that says something else, is refused.
    home = root
    try:
        holdout_mod.refuse_stray(args.home, root)
    except holdout_mod.SealError as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2
    # C2: the boundary is the seal's. --holdout-start is an assertion against it, never a substitute:
    # with no seal this run does not know where the holdout begins and does not run.
    if holdout_mod.sealed_boundary(home) is None:
        print("REFUSED: no %s at the data root %s. The holdout boundary is read from the seal, not from "
              "an argument: with no seal this run does not know where the holdout begins, and "
              "--holdout-start only asserts the seal's value. Seal the rules at the data root first. "
              "Nothing was run." % (holdout_mod.SEAL_NAME, os.path.abspath(home)), file=sys.stderr)
        return 2
    try:
        holdout_start = holdout_mod.require_boundary(home, args.holdout_start)
    except holdout_mod.SealError as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2
    inputs = list(args.candidates) + list(args.bars)
    sharded = any(os.path.isdir(p) for p in inputs)
    if sharded and args.dev_days is None:
        print("REFUSED: the dump is read from shard directories and --dev-days was not given, so the "
              "shards cannot be checked against the development window. Pass the window's session "
              "count; a report over an unverified window would look like a result.", file=sys.stderr)
        return 4
    cand_cov, bar_cov, tape_cov = {}, {}, {}
    try:
        candidates = load_candidates(args.candidates, holdout_start, coverage=cand_cov)
        bars = load_bars(args.bars, holdout_start, coverage=bar_cov)
        tape = load_tape(args.tape, holdout_start, coverage=tape_cov)
        cover = check_shards(bar_cov, args.dev_days, "bars")
        cand_cover = check_shards(cand_cov, None, "candidates")   # disjoint, but a quiet day has no rows
        cand_days = {c["day"] for c in candidates}
        bar_days = {d for days in bar_cov.values() for d in days}
        missing = sorted(d for d in cand_days if d not in bar_days)
        if missing:
            raise ShardCoverageError(
                "%d candidate day(s) have no bars in any shard: %s. The two dumps do not cover the "
                "same window, so the trades cannot be priced." % (len(missing), ", ".join(missing[:5])))
        without_tape = sorted(d for d in cand_days if d not in tape)
        if without_tape:
            raise ShardCoverageError(
                "%d candidate day(s) have no recorded path in the tape: %s. A candidate with no path "
                "cannot be priced, and pricing it off the bar's close would be a trade the §6 limit "
                "never got." % (len(without_tape), ", ".join(without_tape[:5])))
        cand_cover["days_without_bars"] = missing
        cover["candidate_days"] = len(cand_days)
        cover["candidate_files"] = len(cand_cov)
        cover["candidates"] = cand_cover
        session_ends = require_session_ends(root, sorted(bar_days),
                                           allow_missing=args.no_session_calendar)
    except HoldoutRefused as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2
    except ShardCoverageError as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 3
    doc = ablate(candidates, bars, cfg, tape, session_ends)
    doc["window_sweep"] = window_sweep(candidates, bars, cfg, tape, session_ends)
    if args.with_time_of_day:
        doc["time_of_day"] = by_time_of_day(candidates, bars, cfg, tape, session_ends)
    halves = sorted(d for d, i in (session_ends or {}).items() if int(i) < int(coverage_mod.sig.SESSION_CLOSE_I))
    doc["inputs"] = {"candidates": len(candidates), "days": len(cand_days),
                     "holdout_start": holdout_start,
                     "holdout": "not read: candidates, bars and tape on or after the holdout start are "
                                "refused; the boundary came from the seal at %s" % os.path.abspath(home),
                     "shards": cover,
                     "tape": {"files": len(tape_cov), "days": len(tape)},
                     "session_calendar": {"entries": len(session_ends or {}), "half_days": halves,
                                          "days_without_an_entry": getattr(run_variant,
                                                                           "days_without_calendar", [])}}
    with open(args.out, "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
    with open(args.report, "w") as f:
        f.write(report_md(doc))
    print(json.dumps({"full": doc["full"], "single_removals": len(doc["single_removals"]),
                      "subsets": len(doc["subsets_all"]),
                      "sweep": [{"cutoff": r["cutoff"], "trades": r["trades"], "net": r["net"],
                                 "delta_net": r["delta_net"]} for r in doc["window_sweep"]["rows"]],
                      "inputs": doc["inputs"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
