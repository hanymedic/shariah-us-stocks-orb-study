#!/usr/bin/env python3
"""Run the blind replay over a range of days and write the report.

    python3 -m cli --store data --out out --rules rules.json [--holdout-start 2025-12-01]
    python3 -m cli --synthetic 5 --out out        # machinery only, labelled SYNTHETIC

Store layout (what the VPS pull writes):
    days.json               ["2025-01-02", ...]
    bars/<day>.json         {symbol: [{"i","o","h","l","c","v"}, ...]}
    tape/<day>.json         {symbol: {minute_index: [[seconds, bid, ask, last], ...]}}

The tape is the recorded ask path for the qualifying minutes (§11.3): without it there is no
entry, and the run says so rather than inventing a quote.
"""
import argparse
import json
import os
import sys

from . import bars as bars_mod
from . import compound as C
from . import corporate
from . import data_gap as GAP
from . import books as B
from . import engine as R
from . import holdout
from . import missed
from . import index as IDX
from .gate import HoldoutSealed, LookaheadError
from . import report as RPT
from . import candidates as cand
from . import signals as sig
from monday import signals as engine_sig      # the engine's own ATR window and calibration


class Store:
    """Bars and tape by day, with a small cache: the replay only needs today and 20 prior days."""

    def __init__(self, root, cache=21):
        """cache: exactly what one day's inputs need - today plus the 20-session lookback.

        It was 25. Each cached day is 191 names x 390 bar dicts, about 43 MB on the real day file,
        so four days of headroom nobody reads cost ~172 MB per process: the coverage gate runs one
        process per shard and the VPS killed shards for exactly this. Nothing reads a day older
        than the lookback, and a day evicted from the cache is re-read from disk if it is asked
        for again.
        """
        self.root = root
        self.days = json.load(open(os.path.join(root, "days.json")))
        # M2-C14 (§11.1): every lookback is taken by position in this list - the 20 sessions behind
        # the ranking and condition 5, the 14 behind the ATR - so a list out of order would put a later
        # session into day D's past, and a repeated day would be replayed and counted twice
        bad = [(x, y) for x, y in zip(self.days, self.days[1:]) if not str(x) < str(y)]
        if bad:
            raise ValueError("%s/days.json is not strictly in day order: %s is followed by %s. Every "
                             "lookback is read by position in it, so a later session would be read as "
                             "the past. Nothing was run." % (root, bad[0][0], bad[0][1]))
        self.cache = cache
        self._bars = {}
        self._order = []

    def _load(self, kind, day):
        p = os.path.join(self.root, kind, "%s.json" % day)
        if not os.path.exists(p):
            return {}
        with open(p) as f:
            return json.load(f)

    def bars(self, day):
        if day not in self._bars:
            self._bars[day] = bars_mod.normalise_day(self._load("bars", day), day=day)
            self._order.append(day)
            while len(self._order) > self.cache:
                self._bars.pop(self._order.pop(0), None)
        return self._bars[day]

    def tape(self, day):
        raw = self._load("tape", day)
        from .quote_source import RecordedPath
        out = {}
        for sym, per in raw.items():
            out[(sym, day)] = {int(m): RecordedPath([tuple(e) for e in evs], None)
                               for m, evs in per.items()}
        return out


def _session_cut(bars, end):
    """A prior session's minute bars cut at its own close: index `end` is the last session minute."""
    if not bars:
        return bars
    return [b for n, b in enumerate(bars[:int(end) + 1])
            if b is None or int(b.get("i", n)) <= int(end)]


def session_hist(store):
    """The prior sessions' bars as the calendar bounds them (B4; §2.7, §3.1, §8.3, §8.4).

    On eight of the ten half days the bars run on to index 379 on prints after the 13:00 close, and a
    post-close print is not a session minute. The next day's ranking, ATR(14), k and volume baseline
    are all read from prior sessions, so each prior session is cut at its own close from
    session-overrides.json. A day the calendar does not name is kept as it is, the same 16:00 default
    the flatten takes. A store with no calendar is read whole, as before.
    """
    base = getattr(store, "hist", store.bars)
    ends = getattr(store, "_b4_session_ends", None)
    if ends is None:
        ends = load_session_ends(store)     # {} for a store with no directory or no calendar
        try:
            store._b4_session_ends = ends
        except Exception:                   # noqa: BLE001 - a store that takes no attribute rereads
            pass
    if not ends:
        return base

    def bounded(d):
        rows = base(d)
        end = ends.get(str(d))
        if end is None or not rows:
            return rows
        return {sym: _session_cut(bars, end) for sym, bars in rows.items()}
    return bounded


def history_for(store, day, lookback=20):
    i = store.days.index(day)
    prior = store.days[max(0, i - lookback):i]
    hist = {}
    hist_bars = session_hist(store)
    for d in prior:
        for sym, bars in hist_bars(d).items():
            hist.setdefault(sym, []).append((d, bars))
    return hist


SESSION_OVERRIDES = "session-overrides.json"


def load_session_ends(store):
    """{day: the bar index of the exchange's close} from the store, or {} when there is no calendar.

    A normal session closes at 16:00 (index 389) and a half day at 13:00 (index 209); the flatten is
    ten minutes before the close, which the engine derives. On eight of the ten half days the bars run
    on to index 379 on post-close prints, and a post-close print is not a session minute (§7), so the
    close has to come from the calendar rather than from the last bar.

    The file is a flat map, {"2021-12-13": 389, ...} or {"2025-11-28": "13:00"}. A day it does not name
    is treated as a 16:00 session, and the report says how many such days there were, because a
    missing entry on a half day is exactly the case that would flatten at 15:50 on post-close prints.
    """
    root = corporate.store_path(store)
    if not root:
        return {}
    path = os.path.join(root, SESSION_OVERRIDES)
    if not os.path.exists(path):
        return {}
    doc = json.load(open(path))
    if not isinstance(doc, dict):
        raise ValueError("%s is not the flat map {day: last session bar index}; it parses as a %s. "
                         "The rich per-day record is session-calendar-detail.json, not this file."
                         % (path, type(doc).__name__))
    out, skipped = {}, 0
    for day, v in doc.items():
        if isinstance(v, str) and ":" in v:
            hh, mm = [int(x) for x in v.split(":")[:2]]
            out[str(day)] = (hh * 60 + mm) - (9 * 60 + 30) - 1     # bar i closes at 09:30 + i + 1
        elif isinstance(v, bool):
            skipped += 1
        elif isinstance(v, int):
            out[str(day)] = int(v)
        else:
            skipped += 1
    if doc and not out:
        raise ValueError("%s has %d entries and none of them is a session end. It must be the flat map "
                         "{\"2021-12-13\": 389, ...}; the rich per-day record is "
                         "session-calendar-detail.json, not this file."
                         % (path, len(doc)))
    if skipped:
        raise ValueError("%s has %d entries that are not a session end; the file must be the flat map "
                         "{\"2021-12-13\": 389, ...}" % (path, skipped))
    return out


class MissingCalendar(RuntimeError):
    """A real run without the session calendar would flatten half days at 15:50 on post-close prints."""


CALENDAR_FIXTURE_SESSIONS = 5


def require_session_ends(store, days, allow_missing=False):
    """The calendar, or a refusal when a real run has none.

    A contract fixture or a one-day store may legitimately have no calendar. A run of more than a
    handful of sessions may not: on eight of the ten half days of the five years the bars run on to
    index 379 on post-close prints, so with no calendar the flatten would sell at 15:50 on prices that
    traded 170 minutes after the close, and nothing in the bars would distinguish those days from
    normal ones. A report line saying it happened is not the same as refusing to produce the number.
    """
    ends = load_session_ends(store)
    if ends:
        return ends
    if allow_missing or len(days) <= CALENDAR_FIXTURE_SESSIONS:
        return {}
    root = corporate.store_path(store) or "<store with no directory>"
    raise MissingCalendar(
        "%d session(s) and no %s in %s. Without it every session is treated as a 16:00 one, and on "
        "eight of the ten half days of the five years the bars run on to index 379 on post-close "
        "prints: the flatten would sell at 15:50 on prices that traded 170 minutes after the close, "
        "and nothing in the bars would tell those days from normal ones. Produce the file as "
        "{\"2021-12-13\": 389, ...} with 209 for a 13:00 close, or pass --no-session-calendar to "
        "accept 16:00 sessions for a fixture."
        % (len(days), SESSION_OVERRIDES, root))


def load_splits(store):
    if hasattr(store, "days"):
        return corporate.require(store.root if hasattr(store, "root") else ".",
                                 store.days, what="the replay")
    return corporate.Splits.load(os.path.join(store, "splits.json"))


def per_day_inputs(store, day, splits=None):
    day_bars = store.bars(day)
    # B4: every prior session is cut at its own calendar close before it feeds anything
    hist_bars = session_hist(store)
    if splits is None:
        splits = load_splits(store) if hasattr(store, "root") else corporate.Splits({})
    # one adjusted copy of the prior sessions, and it feeds everything: the ranking, the ATR and the
    # volume baseline behind condition 5. Condition 5 reading raw history while the gate served
    # adjusted bars was the manufactured-volume defect, still live in the wiring.
    hist_by_day = {d: corporate.adjust_day_bars(hist_bars(d), splits, d, day)
                   for d in store.days[max(0, store.days.index(day) - 20):store.days.index(day)]}
    # minute-indexed, so condition 5's baseline reads the same minute on every prior session even
    # when a name missed one there
    history = {s: [(d, bars_mod.minute_index(bars)) for d, row in sorted(hist_by_day.items())
                   for bars in [row.get(s)] if bars]
               for s in {s for row in hist_by_day.values() for s in row}}
    rank = R.compute_ranking(hist_by_day, day)
    # the calibration pool is the tradable set this day's ranking produced (§8: the 100 tradable
    # names), so the ranking has to be computed first
    atr, cal = atr_inputs(store, day, splits, hist_bars, pool=rank["tradable"])
    return day_bars, history, rank, atr, cal["k"], cal


def _stamp(bars, day):
    """Give a day's bars their timestamps: bar i closes at 09:30 + (i+1) minutes, in New York time.

    The store keeps no "t" on a bar, and the engine's ATR window groups by day, so the day has to be
    on the row. ET with its real offset, so a summer session and a winter one are not confused.
    """
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    t0 = datetime.fromisoformat("%sT09:30:00" % day).replace(tzinfo=ZoneInfo("America/New_York"))
    out = []
    for n, b in enumerate(bars):
        if b is None:              # a minute the name did not trade in has no bar to stamp
            continue
        c = dict(b)
        # the bar's own minute, stamped at its start, which is how the pull stamps it: adding one
        # would put every row a minute past the minute it belongs to, and normalise() refuses a row
        # whose timestamp and index disagree
        c["t"] = (t0 + timedelta(minutes=int(b.get("i", n)))).isoformat()
        out.append(c)
    return out


def atr_inputs(store, day, splits, hist_bars=None, sessions=14, atr_bars=14, pool=None):
    """The ATR calibration for `day`, from history before it, through the engine's own functions.

    SPEC v05 §8: the 14 most recent completed five-minute bars ending at the prior close, spanning
    back into the prior session when the last one is short, and k = 0.65% / median(ATR%) measured
    **across the 100 tradable names**, not across every name in the store. The pool is the tradable
    set the ranking produced for this day, so `pool` is required in practice and `per_day_inputs`
    always passes it; a median over the whole store is a different number over a different
    population (the top 100 by relative volume are the volatile names).

    This used to read the opening range of the prior session and take a median of ratios, which
    produced stops roughly twenty times too wide.
    """
    hist_bars = hist_bars or session_hist(store)
    idx = store.days.index(day)
    prior = store.days[max(0, idx - int(sessions)):idx]
    rows_by_symbol = {}
    for d in prior:
        for sym, bars in corporate.adjust_day_bars(hist_bars(d), splits, d, day).items():
            rows_by_symbol.setdefault(sym, []).extend(_stamp(bars, d))
    atr = {}
    for sym, rows in rows_by_symbol.items():
        fives = engine_sig.atr_window(rows, atr_bars, sessions)
        a = engine_sig.atr(fives, atr_bars) if len(fives) >= 3 else None
        if a and a > 0:
            atr[sym] = a
    # the calibration population is the tradable set, and only the tradable set
    if pool is None:
        cal_rows = rows_by_symbol
        requested, no_atr, label = None, None, "every name with an ATR (no tradable set given)"
    else:
        keep = set(pool)
        cal_rows = {s: r for s, r in rows_by_symbol.items() if s in keep}
        requested = len(keep)
        no_atr = len([s for s in keep if s not in atr])
        label = "the tradable names"
    cal = engine_sig.calibrate_atr(cal_rows, atr_bars=atr_bars, sessions=sessions)
    cal = dict(cal, pool=label, pool_requested=requested, pool_no_atr=no_atr)
    return atr, cal


def tree_commits(root=None):
    """The commit and tree of the tree that is running, and how many files are uncommitted.

    Read from git rather than taken from an argument: a report that names the tree it came from is
    the only way a reader can tell whether two reports are comparable. The tree sha is the second
    half of that identity: two different trees can share a commit message and a dirty count, and
    the index carries both so a reader can tell whether the number came from this tree or another.

    On the box the served tree belongs to another user than the one that runs the replay, and git
    refuses it as "dubious ownership" unless told otherwise, so every report there said "not
    recorded" (the smoke run of 16 December 2026). Git is told this root is safe, for these
    read-only commands only. When git still cannot answer, the deploy record `DEPLOYED` at the root
    names the commit and tree; the dirty count is then unknown and is left None, and `source:
    "DEPLOYED"` says that record was read and not git.
    """
    import subprocess
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _git(*args):
        return subprocess.run(["git", "-c", "safe.directory=%s" % root, "-C", root] + list(args),
                              capture_output=True, text=True, check=True).stdout.strip()
    try:
        sha = _git("rev-parse", "HEAD")
        tree = _git("rev-parse", "HEAD^{tree}")
        dirty = _git("status", "--porcelain")
        return {"commit": sha, "tree": tree, "dirty": len(dirty.splitlines()) if dirty else 0}
    except Exception:
        pass
    deployed = deployed_record(root)
    if deployed.get("commit"):
        return {"commit": deployed["commit"], "tree": deployed.get("tree_hash"), "dirty": None,
                "source": "DEPLOYED"}
    return {"commit": None, "tree": None, "dirty": None}


def deployed_record(root):
    """`key value` lines of the deploy record at the tree's root, or {} when there is none."""
    out = {}
    try:
        with open(os.path.join(root, "DEPLOYED")) as f:
            for line in f:
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[0] not in out:
                    out[parts[0]] = parts[1].strip()
    except Exception:
        return {}
    return out


def seal_block(out):
    """The seal as the report's header states it, or an empty dict when nothing is sealed."""
    p = os.path.join(out, holdout.SEAL_NAME)
    if not os.path.exists(p):
        return {}
    doc = json.load(open(p))
    # 4c: the commit and tree the seal was written from, so the index can say where the rules were
    # frozen instead of resolving it a second way. A seal written before this field existed has
    # none, and index.provenance resolves it from the rules hash and says which way it read it.
    return {"rules_sha256": doc.get("rules_sha256"), "holdout_start": doc.get("holdout_start"),
            "holdout_end": doc.get("holdout_end"), "unsealed": bool(doc.get("unsealed")),
            "commit": doc.get("commit"), "tree": doc.get("tree")}


def bars_close(day_bars, sym):
    bars = [b for b in (day_bars.get(sym) or []) if b is not None]
    return bars[-1]["c"] if bars else None


def seal_home(store, out):
    """Where the seal lives: the data root (B2, §11.5), whatever --out the run writes to.

    A store with no directory (the synthetic store of the tests and of --synthetic, which is never a
    result) has no data root, and only then does the seal sit beside the output.
    """
    return corporate.store_path(store) or out


def _seal(out, rules_sha=None):
    """The gate's three seal arguments for this run.

    M2-C10 (§11.5): "the gate refuses holdout days unless an unseal token equals the sha256 of the
    frozen rules file". The token is the sha256 of the rules THIS run hashed, presented only once the
    seal records the authorized unseal. It used to be the seal's own hash, so the gate compared the
    seal with itself and every run after the unseal replayed the holdout under whatever rules it ran,
    or under none.
    """
    p = os.path.join(out, holdout.SEAL_NAME)
    if not os.path.exists(p):
        return None
    doc = json.load(open(p))
    return {"holdout_start": doc["holdout_start"], "frozen_rules_sha": doc["rules_sha256"],
            "unseal_token": (rules_sha or None) if doc.get("unsealed") else None}


_last = ([], [])
_last_meta = {}


class CoverageIncomplete(RuntimeError):
    """A real run whose tape does not hold every quote the run will read."""


def require_coverage(days, meta, allow_missing=False):
    """The coverage gate's document, or a refusal. A run is only as good as the tape under it.

    The gate (monday.replay.tape_coverage) reads the store and the tape, computes every minute the
    replay will read - the entry, the cancel window, and each book's exit and close - and says
    whether the tape holds them. A run started without that answer can silently lose trades to
    no_quote and price exits at the level instead of the bid, and nothing in the report shows it.
    So a run of more than a handful of sessions refuses without a passing document that covers
    exactly its own days.
    """
    paths = (meta or {}).get("coverage_files") or ([meta.get("coverage_file")]
                                                    if (meta or {}).get("coverage_file") else [])
    path = paths[0] if len(paths) == 1 else None
    if not paths:
        if allow_missing or len(days) <= COVERAGE_FIXTURE_SESSIONS:
            return None
        raise CoverageIncomplete(
            "%d session(s) and no coverage document. Produce one first: python3 -m "
            "monday.replay.tape_coverage --store <store> --tape <tape> --all --holdout-start "
            "<holdout start> --out <out>/coverage.json --pull-list-out <out>/pull.jsonl "
            "--require-zero, then pass --coverage <out>/coverage.json. Pass --no-coverage-gate to "
            "accept a fixture with no gate." % len(days))
    docs, covered = [], set()
    run_latency = (meta or {}).get("latency_s")
    for one in paths:
        doc = json.load(open(one))
        # M2-C6: every requirement in the document was computed at one decision latency. A document
        # computed at another latency asked for other decision instants and other resting windows,
        # so it does not clear this run. A document that predates the field states none.
        if run_latency is not None and doc.get("latency_s") is not None and \
                abs(float(doc["latency_s"]) - float(run_latency)) > 1e-9:
            raise CoverageIncomplete(
                "%s was computed at a decision latency of %g s and this run declares %g s. Run the gate "
                "with this run's --rules and pull what it names." % (one, float(doc["latency_s"]),
                                                                       float(run_latency)))
        # M2-C15: the document's requirement is the union over the arrival delays and the windows it
        # names; a run at a delay or a window outside them rests its orders where nothing was computed
        for key, field, what in (("arrival_s", "arrivals_s", "order-arrival delay"),
                                 ("entry_window_s", "entry_windows_s", "entry window")):
            mine, theirs = (meta or {}).get(key), doc.get(field)
            if mine is None or not theirs:
                continue
            if not any(abs(float(mine) - float(x)) < 1e-9 for x in theirs):
                raise CoverageIncomplete(
                    "%s computed the %s %s and this run uses %g s: no requirement was computed for it. "
                    "Nothing was run." % (one, what, ", ".join("%g s" % float(x) for x in theirs),
                                         float(mine)))
        # every part must pass. A combined verdict that said pass because most of the shards did
        # would put a number on tape the gate never cleared, which is the whole reason it exists.
        if doc.get("verdict") != "pass":
            raise CoverageIncomplete(
                "%s is a %s: %s Pull what its list names and run the gate again. With %d document(s) "
                "in this run, one that does not pass refuses the run: the tape is only cleared where "
                "every part cleared it."
                % (one, doc.get("verdict") or "document with no verdict",
                   " ".join([line for line in [doc.get("gate") or ""] if line]), len(paths)))
        docs.append(doc)
        covered |= {str(d) for d in (doc.get("days") or [])}
    missing = [str(d) for d in days if str(d) not in covered]
    if missing:
        # the union is what counts: a day that no part covered is a day the gate never read, and a
        # union that silently drops one is the same failure as a report that drops a session
        raise CoverageIncomplete(
            "%d coverage document(s) together cover %d day(s) and not the %d this run replays, "
            "starting with %s. The union of the parts has to be the run's own days: regenerate the "
            "part that should have covered it."
            % (len(paths), len(covered), len(missing), missing[0]))
    if len(docs) == 1:
        return docs[0]
    return {"verdict": "pass", "days": sorted(covered), "files": list(paths),
            "gaps_total": sum(int(d.get("gaps_total") or 0) for d in docs),
            "empty_total": sum(int(d.get("empty_total") or 0) for d in docs),
            "days_checked": sum(int(d.get("days_checked") or 0) for d in docs),
            "empty_by_day": _merge_by_day(docs, "empty_by_day"),
            "gaps_by_day": _merge_by_day(docs, "gaps_by_day"),
            "pull_list": [d.get("pull_list") for d in docs if d.get("pull_list")],
            "merged_from": len(docs)}


def _merge_by_day(docs, key):
    """One per-day count from several documents' (MR11); None when any part kept none."""
    if any(d.get(key) is None for d in docs):
        return None
    out = {}
    for d in docs:
        for day, n in (d.get(key) or {}).items():
            out[str(day)] = out.get(str(day), 0) + int(n or 0)
    return out


COVERAGE_FIXTURE_SESSIONS = 5


def declared_latency(rules_path=None):
    """(seconds, source) for the decision latency, read from the rules the seal hashes.

    SPEC §4: "until that latency is measured live, it is a declared 2 s, and the report prints which
    figure it used"; §10: the declared 2 s is replaced by the measured median once a full session has
    been measured. So the figure belongs to the rules document, not to a constant in the replay: a
    number that sets every decision price must be the one the seal hashes, and the report must be
    able to say whether it came from the rules or from the code's fallback.
    """
    fallback = getattr(R, "DECISION_LATENCY_S", 2.0)
    if not rules_path or not os.path.exists(rules_path):
        return float(fallback), ("code default %.1f s (no rules file was named)" % float(fallback))
    try:
        doc = json.load(open(rules_path))
        value = ((doc.get("execution") or {}).get("decision_latency_declared_sec"))
    except Exception as e:
        return float(fallback), ("code default %.1f s (the rules file could not be read: %s)"
                                 % (float(fallback), e))
    if value is None:
        return float(fallback), ("code default %.1f s (the rules do not name "
                                 "execution.decision_latency_declared_sec)" % float(fallback))
    return float(value), "the sealed rules: execution.decision_latency_declared_sec"


def declared_window(rules_path=None):
    """(seconds, source) for the entry order's lifetime, read from the rules the seal hashes.

    §6.3 rests an entry for 10 s, and §9.3's window lever moves that one step, to 20 s. Live reads
    `execution.entry_window_sec` from monday/config.json; the replay reads the same key from the
    run's rules, so moving the lever moves both. Only 10 and 20 are allowed: anything else is refused.
    """
    fallback = R.ENTRY_WINDOW_S
    if not rules_path or not os.path.exists(rules_path):
        return float(fallback), ("code default %g s (no rules file was named)" % float(fallback))
    try:
        doc = json.load(open(rules_path))
        value = ((doc.get("execution") or {}).get("entry_window_sec"))
    except Exception as e:
        return float(fallback), ("code default %g s (the rules file could not be read: %s)"
                                 % (float(fallback), e))
    if value is None:
        return float(fallback), ("code default %g s (the rules do not name "
                                 "execution.entry_window_sec)" % float(fallback))
    try:
        return R.entry_window_s(value), "the sealed rules: execution.entry_window_sec"
    except ValueError as e:
        raise SystemExit("the rules in %s: %s. Nothing was run." % (rules_path, e))


def note_qqq_day(meta, day, bars, end_i=None):
    """QQQ's move over one session for the §11.5 comparison: CLOSE to CLOSE, the first day from its open.

    It was the session's own open to its own close, and the report compounded those. Compounding
    open-to-close moves drops every overnight gap in both directions, so the benchmark could be
    flattered or hurt and nobody could say which - under a label that says buy-and-hold.

    D2: the day's open and close also give its own open-to-close move (`qqq_session_returns`),
    which is what QQQ on the actual deployment is measured on.
    """
    if end_i is not None:
        # A2B-48: the benchmark's session ends with the exchange's, not with the last row in the store.
        # On the half days the bars run on to index 379 on post-close prints, so the comparison used a
        # price from 170 minutes after the close: the auditor's calendar close of 209 with a later print
        # at 109 turned a 1% session into 9%, while every book had stopped at the calendar close.
        bars = [b for b in (bars or []) if b is not None and int(b.get("i", 0)) <= int(end_i)]
        if not bars:
            return
    try:
        o = float(bars[0].get("o") or 0)
        c = float(bars[-1].get("c") or 0)
    except (KeyError, TypeError, ValueError):
        return
    if not o or not c:
        return
    # A2B-47: the day's two prices are the fact; the return is derived from them afterwards, over the
    # run's own day order. It used to be computed against `qqq_last_close`, the last close THIS process
    # had seen - and a shard holds every n-th session, so its "previous close" is n sessions back and
    # every per-day move it recorded was a multi-session move. Merging those maps kept the jumps, so the
    # §11.5 benchmark and the return on deployment both came out wrong under sharding.
    meta.setdefault("qqq_opens", {})[str(day)] = o
    meta.setdefault("qqq_closes", {})[str(day)] = c
    derive_qqq_returns(meta)


def derive_qqq_returns(meta):
    """The §11.5 daily series, derived from the day prices in day order - the same in any number of shards.

    Close to close, the first day from its own open, exactly as a single process produced it. Called
    after every day, and again after the merge over the merged prices, so a sharded run derives the
    series from the closes of the whole run rather than inheriting each shard's own gaps.
    """
    opens = meta.get("qqq_opens") or {}
    closes = meta.get("qqq_closes") or {}
    if not closes:
        return
    days = sorted(closes)
    rets, prev = {}, None
    for d in days:
        c = float(closes[d])
        o = opens.get(d)
        rets[d] = (c / float(prev) - 1.0) if prev else ((c / float(o) - 1.0) if o else 0.0)
        prev = c
    meta["qqq_daily_returns"] = rets
    # D2 (the owner's decision of 15 December 2026, decision 34): each session's own open-to-close
    # move, for QQQ on the actual deployment. The books are flat overnight, so the benchmark set
    # against a book's deployment carries no overnight gap. A day with no open has no such move.
    meta["qqq_session_returns"] = {d: float(closes[d]) / float(opens[d]) - 1.0
                                   for d in days if opens.get(d)}
    first = days[0]
    if opens.get(first):
        meta["qqq_first_open"] = float(opens[first])
    meta["qqq_last_close"] = float(closes[days[-1]])


def run(days, store, out, meta, books=None, quiet=False, unadjusted=False, candidate_dump=None,
        gap_path="data_gap.jsonl", allow_no_calendar=False, splits_path="splits_applied.jsonl",
        compound_pass=False, compound_start=None):
    # one read of the split records for the whole run; a multi-year store with no file refuses here
    splits = corporate.require(corporate.store_path(store) or store, days, what="the replay",
                               allow_missing=unadjusted)
    latency_s, latency_source = declared_latency(meta.get("rules_path"))
    window_s, window_source = declared_window(meta.get("rules_path"))
    meta = dict(meta, splits="none" if unadjusted else "applied",
                latency_s=latency_s, latency_source=latency_source,
                entry_window_s=window_s, entry_window_source=window_source)
    # EA-20: the send-to-broker delay is a per-run parameter, so the sensitivity runs (0, 0.25, 0.5 s)
    # replay the same sessions under one rule each; the default is the pre-declared headline
    if meta.get("arrival_s") is None:
        meta["arrival_s"] = float(R.ORDER_ARRIVAL_S)
    meta.setdefault("arrival_source", R.ORDER_ARRIVAL_SOURCE)
    # §7's account B is run beside the eight books and reported per account; the report must be told
    # which names are accounts so it never pools them with the books
    meta.setdefault("account_names", [b.name for b in B.ACCOUNTS])
    if books is None:
        books = B.all_books()
    coverage = require_coverage(days, meta,
                               allow_missing=bool((meta or {}).get("no_coverage_gate")))
    if coverage is not None and coverage.get("merged_from"):
        # one artifact, so the run names one document and the register records one: the parts are
        # listed inside it, and its verdict is pass only because every part's was
        try:
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "coverage.json"), "w") as f:
                json.dump(coverage, f, indent=1)
            coverage = dict(coverage, file="coverage.json")
        except Exception as e:                               # a missing artifact must be visible
            coverage = dict(coverage, merge_error="%s: %s" % (type(e).__name__, e))
    if coverage is not None:
        meta["coverage"] = {"file": meta.get("coverage_file") or coverage.get("file") or coverage.get("files"),
                            "files": coverage.get("files") or meta.get("coverage_files"),
                            "verdict": coverage.get("verdict"),
                            "gaps_total": coverage.get("gaps_total"),
                            "empty_total": coverage.get("empty_total"),
                            "days_checked": coverage.get("days_checked"),
                            # MR11 (§11.5): the per-day counts a report cut at the boundary reads
                            "days": coverage.get("days"),
                            "empty_by_day": coverage.get("empty_by_day"),
                            "gaps_by_day": coverage.get("gaps_by_day"),
                            "pull_list": coverage.get("pull_list")}
    dumper = cand.Dumper(candidate_dump) if candidate_dump else None
    # A2B-52: the compounded account is a second replay of the same sessions, so it runs here, beside
    # the first, on the same inputs. It is one pass for every book: they share nothing but the day's
    # signals, so a per-book start equity is the same run as one process per book.
    compound_run = (C.CompoundRun(books, start=(compound_start if compound_start is not None
                                                else C.DEFAULT_START))
                    if compound_pass else None)
    try:
        return _play(days, store, out, meta, books, quiet, splits, dumper, gap_path=gap_path,
                     allow_no_calendar=allow_no_calendar, splits_path=splits_path,
                     compound_run=compound_run)
    except MissingCalendar as e:
        raise SystemExit("the replay stopped: %s No report was written." % e)
    except CoverageIncomplete as e:
        raise SystemExit("the replay stopped: %s No report was written." % e)
    except (HoldoutSealed, LookaheadError) as e:
        # a gate refusal stops the run and writes no report: a partial report is worse than none
        raise SystemExit("the replay stopped: %s. No report was written." % e)


def _session_kwargs(store, day, day_bars, rank, atr, k, meta, splits, session_ends, books,
                    seal=None, dumper=None):
    """Everything simulate_day needs for one session, built in one place.

    A2B-52: the compounded account is a second replay of the same sessions, so it has to read the same
    inputs the independent run read - the same tape, the same ATR and k, the same tradable set, the same
    latency and the same seal. Two builders would let the second pass measure a different strategy and
    the report call it the same one.
    """
    end_i = session_ends.get(str(day)) if session_ends else None
    # GR-19: the latency the report names is the latency the run must use. run() reads it from the
    # sealed rules and writes it into meta; passing it here is what makes the report's stated source
    # true of the numbers, and what makes a change to the rules take effect.
    latency_s = float(meta.get("latency_s") if meta.get("latency_s") is not None
                      else getattr(R, "DECISION_LATENCY_S", 2.0))
    kw = dict(tape=store.tape(day), qqq=day_bars.get("QQQ"), tradable=rank["tradable"],
              relvol_base=rank["relvol_baseline"], atr=atr, k=k, books=books,
              splits=splits, dump=dumper, dump_label=meta.get("data_source"),
              latency_s=latency_s,
              arrival_s=float(meta.get("arrival_s") if meta.get("arrival_s") is not None
                              else R.ORDER_ARRIVAL_S))
    kw["session_end_i"] = end_i
    # §9.3's window lever, from the same rules key live reads; the compound pass, which does not go
    # through run(), reads it from the rules itself
    kw["entry_window"] = (meta.get("entry_window_s") if meta.get("entry_window_s") is not None
                          else declared_window(meta.get("rules_path"))[0])
    if seal:
        kw.update(seal)
    return kw


# SHARDMEM (16 December 2026): the decision kinds anything after the session reads from a run's
# results: the report's days stopped (daily_stop) and halts (halt), and the index's near misses and
# decision quality (near_miss, near_miss_minute, latency). Every other kind (entry_unfilled,
# entry_refused, entry_filled, exit, flat_1550, in_play_set, ...) is the session's own working log.
READ_DECISION_KINDS = frozenset(("daily_stop", "halt", "near_miss", "near_miss_minute", "latency"))


def _read_decision(d):
    return d.get("kind") in READ_DECISION_KINDS or d.get("event") == "latency"


def keep_for_report(res, bound=False):
    """What a session's result keeps once the session is done: what the report, the index and the
    merge read, and nothing else (SHARDMEM, 16 December 2026).

    A shard kept every session's two results whole for the report at the end: every decision row,
    every entry of the target-first run, and a per-minute deployment series already folded into the
    run's meta. The compounded pass keeps a few numbers a session and held flat at 2.5 GB; the
    shards grew past it and one was killed for memory at 3.54 GB after 13 sessions. The rows taken
    away here are read by nothing after the session, so every report, index and merged file is the
    same to the byte.

    The official (stop-first) result keeps its trades, entries and the decisions in
    READ_DECISION_KINDS. The bound (target-first) result is read only for its trades, so it keeps
    those and drops its entries too.
    """
    res.decisions = [d for d in (getattr(res, "decisions", None) or []) if _read_decision(d)]
    res.deployment = {}
    if bound:
        res.entries = []
    return res


def _play(days, store, out, meta, books, quiet, splits, dumper, gap_path="data_gap.jsonl",
          allow_no_calendar=False, splits_path="splits_applied.jsonl", compound_run=None):
    results, bound = [], []
    # the missed book (§9) is priced session by session, as each one finishes, so the run holds one
    # session's bars at a time. Keeping every session's bars for one pass at the end grew a shard by
    # about 100 MB a minute and the kernel killed it (16 December 2026).
    missed_acc, missed_error = missed.Aggregate(), None
    gaps = []
    seal = _seal(seal_home(store, out), meta.get("rules_sha"))
    session_ends = (require_session_ends(store, days, allow_missing=allow_no_calendar)
                    if hasattr(store, "days") else {})
    meta["session_calendar"] = {
        "file": SESSION_OVERRIDES if session_ends else None,
        "declared_days": len(session_ends),
        "half_days": sorted(d for d, i in session_ends.items() if int(i) < 389),
    }
    for day in days:
        day_bars, history, rank, atr, k, cal = per_day_inputs(store, day, splits)
        cov = meta.setdefault("ranking_coverage", {})
        yr = cov.setdefault(str(day)[:4], {"sessions": 0, "removed_name_sessions": 0,
                                           "startup_removed": 0, "listing_removed": 0})
        yr["sessions"] += 1
        removed = rank.get("removed") or 0
        yr["removed_name_sessions"] += removed
        if rank.get("tradable") and not meta.get("first_tradable_day"):
            meta["first_tradable_day"] = day
        # before the first tradable session every name is short of history: that stretch is the run
        # warming up, not new listings, and the two numbers mean different things
        key = "startup_removed" if not meta.get("first_tradable_day") else "listing_removed"
        yr[key] += removed
        # MR11 (§11.5): the same counts per session, so each report cut at the holdout boundary
        # counts its own sessions
        meta.setdefault("ranking_coverage_by_day", {})[str(day)] = {
            "removed": removed, "key": key, "tradable": bool(rank.get("tradable"))}
        if meta.get("atr_calibration") is None and cal.get("k") is not None:
            # the first day with history behind it: day one has none, and a null k there would be
            # reported as if the calibration had failed
            meta["atr_calibration"] = dict(cal, day=str(day))
        part = _part_of(meta, day)
        cals = meta.setdefault("atr_calibration_days", {})
        if cal.get("k") is not None and not any(_part_of(meta, d) == part for d in cals):
            # MR11: and the first calibrated session of each side of the holdout boundary, so the
            # holdout report states the holdout's own calibration
            cals[str(day)] = dict(cal, day=str(day))
        if not day_bars:
            # M2-C12: a day with no bars is not in the run either, and the report names it
            meta.setdefault("days_without_bars", []).append(str(day))
            continue
        if rank.get("tradable"):
            meta["tradable_sessions"] = int(meta.get("tradable_sessions") or 0) + 1
        qqq_bars = day_bars.get("QQQ") or []
        qqq_present = [b for b in (qqq_bars or []) if b is not None]
        end_i = session_ends.get(str(day)) if session_ends else None
        if qqq_present and qqq_present[0].get("o"):
            # QQQ over the same sessions, for the §11.5 comparison, truncated at the calendar's close
            note_qqq_day(meta, str(day), qqq_present, end_i=end_i)
        # every name-day this session could not evaluate, with its reason (§11.3)
        gaps.extend(GAP.rows_for_day(day, day_bars, rank, atr,
                                     lookback=rank.get("lookback")))
        kw = _session_kwargs(store, day, day_bars, rank, atr, k, meta, splits, session_ends,
                             books, seal=seal, dumper=dumper)
        # the exchange's close for this day, from the calendar (computed above, where the benchmark
        # needed it); a day the calendar does not name is treated as a 16:00 session, and the report
        # states how many of those there were
        kw["session_end_i"] = end_i
        if session_ends and end_i is None:
            meta["days_not_in_calendar"] = int(meta.get("days_not_in_calendar") or 0) + 1
        # M2-C13: a half day is a session the calendar closes before 16:00, not any day it names
        if end_i is not None and int(end_i) < int(sig.SESSION_CLOSE_I):
            meta["half_days"] = int(meta.get("half_days") or 0) + 1
            meta.setdefault("half_day_list", []).append(str(day))
        # QQQ session-bar coverage: the calendar is the whole story only if no session is missing a
        # minute it should have had
        if end_i is not None:
            qqq_day = day_bars.get("QQQ") or []
            have = len([b for b in qqq_day if b is not None and int(b["i"]) <= int(end_i)])
            cov = meta.setdefault("qqq_coverage", {"sessions": 0, "missing_minutes": 0,
                                                   "sessions_with_missing": 0})
            cov["sessions"] += 1
            miss = max(0, int(end_i) + 1 - have)
            cov["missing_minutes"] += miss
            if miss:
                cov["sessions_with_missing"] += 1
        # SPEC §8.8: V7, the retest shadow of V4, rides the official run only; the bound run and the
        # compounded pass never carry it
        res = R.simulate_day(day, day_bars, history, policy="stop_first",
                             retest=(meta.get("retest") == "V7"), **kw)
        # the bound run reads the same day but writes no dump: one row set per day, not two
        kw_bound = dict(kw, dump=None)
        bnd = R.simulate_day(day, day_bars, history, policy="target_first", **kw_bound)
        if compound_run is not None:
            # A2B-52: the second replay, in day order, each book starting where it ended yesterday.
            # No dump: one row set per day, not two. Every other input is the run's own.
            compound_run.day(day, day_bars, history, dict(kw, dump=None))
        results.append(res)
        bound.append(bnd)
        if missed_error is None:
            try:
                missed_acc.add(res, day_bars)
            except Exception as e:               # a broken missed book must be visible, as before
                missed_error = e
        # the share of each account at market that day, for QQQ's return on the actual deployment
        for _b, _xs in (getattr(res, "deployment", None) or {}).items():
            meta.setdefault("deployment", {}).setdefault(_b, {})[str(day)] = (
                sum(_xs) / len(_xs) if _xs else 0.0)
        # SHARDMEM: the session is done; the two results keep what the report, the index and the
        # merge read, so a shard holds a few rows a session rather than both runs' whole logs
        keep_for_report(res)
        keep_for_report(bnd, bound=True)
        if not quiet:
            print("%s  trades %d  ambiguous %d  pnl %.2f"
                  % (day, len(res.trades), res.ambiguous, sum(t["pnl"] for t in res.trades)))
    if dumper is not None:
        meta["candidate_dump"] = dumper.close()
    meta = dict(meta)
    # the splits that actually restated a bar, with name, ratio and effective date (§2, §13.8).
    # Collected from the Splits object the run read through, so it is a record of what the run did
    # rather than a second calculation of what it should have done.
    applied = splits.applied_rows() if hasattr(splits, "applied_rows") else []
    meta["splits_applied"] = applied
    meta["splits_applied_count"] = len(applied)
    try:
        os.makedirs(out, exist_ok=True)
        corporate.write_applied(os.path.join(out, splits_path), applied)
        meta["splits_applied_file"] = splits_path
    except Exception as e:
        meta["splits_applied_error"] = "%s: %s" % (type(e).__name__, e)
    # the sessions the replay actually ran, which is what §9's 10-session gate reads: not days
    # offered, not days that produced a missed row
    meta["sessions_run"] = len(results)
    try:
        os.makedirs(out, exist_ok=True)
        GAP.write(gaps, os.path.join(out, gap_path))
        meta["data_gap"] = dict(GAP.counts(gaps), file=gap_path)
    except Exception as e:
        meta["data_gap"] = {"error": "%s: %s" % (type(e).__name__, e)}
    # the missed book (§9), netted against the trade that took each slot, with the count of
    # ambiguous rows the run produced. A missed section without the netting would only ever say
    # money was left on the table, which is the conclusion §9 exists to prevent.
    try:
        if missed_error is not None:
            raise missed_error
        rows, filled = missed_acc.rows, missed_acc.filled
        meta["missed"] = missed.report_block(rows, filled, sessions_seen=len(results),
                                             window_s=float(meta.get("entry_window_s") or 10.0),
                                             trades=[t for r in results
                                                     for t in (getattr(r, "trades", None) or [])],
                                             ambiguous=sum(getattr(r, "ambiguous", 0) or 0
                                                           for r in results))
        # the rows are per day, and a merged run has to rebuild this block from all of them: the block
        # is a property of the whole run, so a shard's copy says "4 of 8 sessions" for a run of eight
        by_day_rows = {}
        for row in rows:
            by_day_rows.setdefault(str(row.get("day")), []).append(row)
        for r in results:
            r.missed_rows = by_day_rows.get(str(getattr(r, "day", "")), [])
    except Exception as e:                                   # a broken missed book must be visible
        meta["missed"] = {"error": "%s: %s" % (type(e).__name__, e)}
    meta.setdefault("first_day", days[0] if days else None)
    meta.setdefault("last_day", days[-1] if days else None)
    # the sessions before the first one on which anything could rank are the warm-up: the development
    # period starts after them, and the report says so at the top rather than letting the session
    # count stand in for the evidence
    first_tradable = meta.get("first_tradable_day")
    if first_tradable:
        meta["warmup_sessions"] = len([r for r in results
                                       if str(getattr(r, "day", None)) < str(first_tradable)])
    meta.setdefault("development_last_day", meta.get("last_day"))
    compound_block = None
    if compound_run is not None:
        # written beside the run so a merged report can read it: a sharded run cannot carry the pass,
        # so the pass is its own invocation and the merge picks the file up.
        compound_block = compound_run.block()
        compound_block["provenance"] = {"rules_sha": meta.get("rules_sha"),
                                        "replay_tree": (meta.get("trees") or {}).get("replay")}
        try:
            os.makedirs(out, exist_ok=True)
            C.write(compound_block, os.path.join(out, C.FILE))
            meta["compound"] = {"file": C.FILE, "sessions": compound_block["sessions"],
                               "source": compound_block["source"]}
        except Exception as e:                    # a pass that ran but cannot be read is not a pass
            meta["compound"] = {"error": "%s: %s" % (type(e).__name__, e)}
    doc, md = write_reports(out, results, bound, meta, compound_block)
    global _last, _last_meta
    _last = (results, bound)
    # M2-C7: the run's whole meta, before write_reports cuts it into a development part and a holdout
    # part. A shard must carry this one: `doc["meta"]` is the development part's once the shard holds
    # holdout days, and it has lost their QQQ prices, deployment and counts.
    _last_meta = meta
    return doc, md


HOLDOUT_DIR = "holdout"


def _write_one(out, results, bound, meta, compound):
    doc = RPT.build(results, bound_results=bound, meta=meta, compound=compound)
    os.makedirs(out, exist_ok=True)
    body = {k: v for k, v in doc.items() if k != "books_summary"}
    # EA-20: the per-book figures without the trade lists, so runs at different arrival delays can be
    # compared from their report.json alone (monday.replay.latency_compare)
    body["books_totals"] = {b: {k: v for k, v in s.items() if k not in ("trades_list", "exits",
                                                                         "fill_sources")}
                            for b, s in (doc.get("books_summary") or {}).items()}
    json.dump(body, open(os.path.join(out, "report.json"), "w"), indent=1, default=str)
    md = RPT.render(doc)
    open(os.path.join(out, "report.md"), "w").write(md)
    # WARMUP: the accounts the run measured (§7's B) are declared with the books, so the index seeds
    # their idle row on every session, the warm-up sessions included, as it does for the books. With
    # the books only, B was listed in `books` but had no row before its first trade, and the portal's
    # check refused the development index (17 December 2026: 19 warm-up sessions).
    present = ({t["book"] for r in results for t in r.trades}
               | {e["book"] for r in results for e in r.entries})
    declared = [b.name for b in B.BOOKS] + RPT._account_names(meta, present)
    IDX.write(IDX.build(results, bound, meta, declared=declared), out)
    return doc, md


def _part_of(meta, day):
    """Which side of the holdout boundary a session is on: "holdout" or "development"."""
    boundary = (meta or {}).get("holdout_start")
    return "holdout" if boundary and str(day) >= str(boundary) else "development"


def _cut_header_blocks(m, part):
    """MR11 (§11.5, §11.9): the header blocks restated over the part's own sessions.

    The splits applied, the ranking coverage, the quote coverage, the candidate dump and V2's ATR
    calibration were computed over the whole run and printed in both reports, so the development
    report carried holdout sessions and the holdout report development ones. Each is rebuilt here
    from its per-session record. A block whose record holds no per-session detail cannot be cut, and
    is withheld from the part rather than printed with the other part's sessions in it.
    """
    def keep(day):
        return _part_of(m, day) == part

    if isinstance(m.get("splits_applied"), list):
        m["splits_applied"] = corporate.applied_for_days(m["splits_applied"], keep)
        m["splits_applied_count"] = len(m["splits_applied"])
    by_day = m.get("ranking_coverage_by_day")
    if isinstance(by_day, dict):
        mine = {d: v for d, v in by_day.items() if keep(d)}
        cov = {}
        for d in sorted(mine):
            v = mine[d]
            yr = cov.setdefault(str(d)[:4], {"sessions": 0, "removed_name_sessions": 0,
                                             "startup_removed": 0, "listing_removed": 0})
            yr["sessions"] += 1
            yr["removed_name_sessions"] += int(v.get("removed") or 0)
            yr[v.get("key") or "listing_removed"] += int(v.get("removed") or 0)
        m["ranking_coverage"] = cov
        m["ranking_coverage_by_day"] = mine
        tradable = sorted(d for d, v in mine.items() if v.get("tradable"))
        if part == "holdout":
            m["first_tradable_day"] = tradable[0] if tradable else None
    elif m.get("ranking_coverage"):
        m.pop("ranking_coverage", None)
        m["ranking_coverage_not_cut"] = True
    cov = m.get("coverage")
    if isinstance(cov, dict):
        cov = dict(cov)
        if cov.get("empty_by_day") is not None and cov.get("days") is not None:
            cov["empty_by_day"] = {d: n for d, n in cov["empty_by_day"].items() if keep(d)}
            cov["gaps_by_day"] = {d: n for d, n in (cov.get("gaps_by_day") or {}).items() if keep(d)}
            cov["days"] = [d for d in cov["days"] if keep(d)]
            cov["empty_total"] = sum(int(n or 0) for n in cov["empty_by_day"].values())
            cov["gaps_total"] = sum(int(n or 0) for n in cov["gaps_by_day"].values())
            cov["days_checked"] = len(cov["days"])
        else:
            for k in ("empty_total", "gaps_total", "days_checked"):
                cov[k] = None
            cov["not_cut"] = ("the coverage document records no per-day counts, so this part's "
                              "are unknown and the whole document's are not printed")
        m["coverage"] = cov
    if isinstance(m.get("candidate_dump"), dict):
        m["candidate_dump"] = cand.summary_for_days(m["candidate_dump"], keep)
    cals = m.get("atr_calibration_days")
    if isinstance(cals, dict):
        mine = sorted(d for d in cals if keep(d))
        m["atr_calibration"] = cals[mine[0]] if mine else None
        m["atr_calibration_days"] = {d: cals[d] for d in mine}
    elif m.get("atr_calibration") and not keep((m["atr_calibration"] or {}).get("day") or ""):
        m["atr_calibration"] = None
    return m


def _part_meta(meta, results, part, other_sessions):
    """The run's meta, restated for one side of the holdout boundary."""
    m = dict(meta)
    _cut_header_blocks(m, part)
    m["report_part"] = part
    m["other_part_sessions"] = other_sessions
    m["sessions_run"] = len(results)
    if results:
        m["first_day"] = str(results[0].day)
        m["last_day"] = str(results[-1].day)
    if part == "development":
        m["development_last_day"] = m.get("last_day")
    else:
        m.pop("development_last_day", None)
        m["holdout_last_day"] = m.get("last_day")
    if part == "holdout":
        m["warmup_sessions"] = 0
    m.pop("tradable_sessions", None)          # counted from the part's own results
    try:
        rows = [row for r in results for row in (getattr(r, "missed_rows", None) or [])]
        trades = [t for r in results for t in (getattr(r, "trades", None) or [])]
        filled = missed.filled_pcts(trades)
        m["missed"] = missed.report_block(rows, filled, sessions_seen=len(results), trades=trades,
                                          window_s=float(m.get("entry_window_s") or 10.0),
                                          ambiguous=sum(getattr(r, "ambiguous", 0) or 0
                                                        for r in results))
    except Exception as e:
        m["missed"] = {"error": "%s: %s" % (type(e).__name__, e)}
    # MR9 (§11.9): the data-gap count is the part's own sessions', not the whole run's
    if isinstance(m.get("data_gap"), dict):
        m["data_gap"] = GAP.counts_for_days(m["data_gap"], [str(r.day) for r in results])
    for key in ("deployment",):
        if isinstance(m.get(key), dict):
            m[key] = {b: {d: v for d, v in per.items() if any(str(r.day) == d for r in results)}
                      for b, per in m[key].items()}
    days = {str(r.day) for r in results}
    if m.get("qqq_closes"):
        # QQQ over the part's own sessions: its first open to its last close
        m["qqq_opens"] = {d: v for d, v in (m.get("qqq_opens") or {}).items() if d in days}
        m["qqq_closes"] = {d: v for d, v in m["qqq_closes"].items() if d in days}
        for k in ("qqq_daily_returns", "qqq_session_returns", "qqq_first_open", "qqq_last_close"):
            m.pop(k, None)
        derive_qqq_returns(m)
    else:
        # D2: a run that kept only the series (shards that stated no prices) still cuts it, so a
        # part never sums or compounds the other part's sessions
        for k in ("qqq_daily_returns", "qqq_session_returns"):
            if isinstance(m.get(k), dict):
                m[k] = {d: v for d, v in m[k].items() if d in days}
    return m


def write_reports(out, results, bound, meta, compound):
    """report.md, report.json and the index, with the holdout reported apart from development.

    H-1 (external auditor v02): after an authorized unseal one invocation replays the development
    window and the holdout together (A2B-53). SPEC v07 §11.9: "Development window and holdout are
    reported separately, never pooled." The results are split at the sealed boundary: the
    development report stays in `out`, the holdout report goes to `out/holdout/`, and neither total,
    curve, year table nor missed book carries a session of the other.
    """
    boundary = meta.get("holdout_start")
    if not boundary:
        return _write_one(out, results, bound, meta, compound)
    dev = [r for r in results if str(r.day) < str(boundary)]
    hold = [r for r in results if str(r.day) >= str(boundary)]
    if not hold:
        return _write_one(out, results, bound, meta, compound)
    dev_b = [r for r in bound if str(r.day) < str(boundary)]
    hold_b = [r for r in bound if str(r.day) >= str(boundary)]
    # MR12: the compounded pass is one path through every session. Each part reads its own stretch
    # of it, so the holdout's curve starts at the equity the development window ended with and its
    # drawdown is measured within the holdout's sessions; the development's carries no holdout day.
    def _cut(part):
        if not compound:
            return compound
        return C.segment(compound, lambda d: _part_of(meta, d) == part)

    doc = md = None
    if dev:
        doc, md = _write_one(out, dev, dev_b, _part_meta(meta, dev, "development", len(hold)),
                             _cut("development"))
    hdoc, hmd = _write_one(os.path.join(out, HOLDOUT_DIR), hold, hold_b,
                           _part_meta(meta, hold, "holdout", len(dev)), _cut("holdout"))
    if doc is None:
        return hdoc, hmd
    return doc, md


def _dump(results, bound):
    def one(r):
        # every field the report reads through getattr has to survive the shard round trip: the report
        # is built from MERGED shards, so a field dropped here is a field the run that produces the
        # number never sees, even though a single-shard run would have had it.
        #
        # This is the worst shape a defect can take here. A field that is missing everywhere is found by
        # any run. A field that survives one shard and vanishes from eight looks like it works: the
        # single-shard run is green, the tests are green, and only the run that produces the number is
        # wrong. flat_i was that - the missed book priced a 13:00 session's exits at its last bar - and
        # it was found by reading _dump against _load, not by running anything. When you add a field to
        # DayResult that a report reader touches, add it here and in _load in the same commit.
        return {"day": str(r.day), "ambiguous": r.ambiguous,
                "synthetic_path": getattr(r, "synthetic_path", False),
                "flat_i": getattr(r, "flat_i", None),
                "flat_at": getattr(r, "flat_at", None),
                "tradable_count": getattr(r, "tradable_count", None),
                "vwap_source": getattr(r, "vwap_source", None),
                "missed_rows": getattr(r, "missed_rows", []),
                "no_bid_exits": getattr(r, "no_bid_exits", 0),
                "no_quote_exits": getattr(r, "no_quote_exits", 0),
                "quote_defect_exits": getattr(r, "quote_defect_exits", 0),
                "retest": getattr(r, "retest", None),
                "retest_rows": getattr(r, "retest_rows", []),
                "trades": r.trades, "entries": r.entries, "decisions": r.decisions}
    return {"results": [one(r) for r in results], "bound": [one(r) for r in bound]}


def _shard_meta(path):
    try:
        return json.load(open(path)).get("meta") or {}
    except Exception:
        return {}


def _shard_sessions(path):
    try:
        return int(_shard_meta(path).get("sessions_run") or 0)
    except Exception:
        return 0


def _load(path):
    doc = json.load(open(path))
    def one(d):
        r = R.DayResult(d["day"])
        r.trades, r.entries, r.decisions = d["trades"], d["entries"], d["decisions"]
        r.ambiguous = d["ambiguous"]
        r.synthetic_path = d.get("synthetic_path", False)
        # GR-1: the missed book prices its exits against the session's own flatten, so the flatten has
        # to survive the shard round trip or the merged report falls back to the normal-session index
        for field in ("flat_i", "flat_at", "tradable_count", "vwap_source", "no_bid_exits",
                      "no_quote_exits", "quote_defect_exits", "missed_rows", "retest",
                      "retest_rows"):
            if field in d:
                setattr(r, field, d[field])
        return r
    return [one(d) for d in doc["results"]], [one(d) for d in doc["bound"]]


def _shard_record(day_list, i, n):
    """What a shard was given (M2-C8): its index, the shard count and the run's whole day list's hash.

    The merge checks every shard against it, so a merge cannot leave a shard out, take one twice, or
    pool two runs over different day lists.
    """
    import hashlib
    run_days = [str(d) for d in day_list]
    return {"i": int(i), "n": int(n), "days": run_days[int(i)::int(n)],
            "run_days": len(run_days),
            "run_days_sha256": hashlib.sha256(json.dumps(run_days).encode()).hexdigest()}


# M2-C8: what every shard must agree on, beside the arrival delay (EA-20): a number pooled from shards
# that ran under different rules is no run's number
_SHARD_SAME = ("arrival_s", "entry_window_s", "latency_s", "rules_sha", "holdout_start", "splits")


def check_shards(out, n):
    """Refuse a merge that is not exactly the run's days, once each, under one set of parameters."""
    docs = []
    for i in range(int(n)):
        p = os.path.join(out, "shard-%d.json" % i)
        try:
            docs.append(json.load(open(p)))
        except FileNotFoundError:
            raise SystemExit("%s is missing: the merge of %d shards needs every one of them. Nothing "
                             "was merged." % (p, int(n)))
    seen = {}
    for i, doc in enumerate(docs):
        for row in doc.get("results") or []:
            d = str(row.get("day"))
            if d in seen:
                raise SystemExit("session %s is in shard-%d.json and in shard-%d.json: a merged run "
                                 "would count it twice. Nothing was merged." % (d, seen[d], i))
            seen[d] = i
    recs = [doc.get("shard") for doc in docs]
    if any(recs):
        if not all(recs):
            raise SystemExit("shard-%d.json carries no shard record and the others do: it is not a "
                             "shard of this run. Nothing was merged." % recs.index(None))
        for i, rec in enumerate(recs):
            if int(rec.get("n")) != int(n) or int(rec.get("i")) != i:
                raise SystemExit("shard-%d.json is shard %s/%s and this merge reads %d shard(s): the "
                                 "run's days would be left out or doubled. Nothing was merged."
                                 % (i, rec.get("i"), rec.get("n"), int(n)))
        if len({rec.get("run_days_sha256") for rec in recs}) > 1:
            raise SystemExit("the shards were cut from different day lists; rerun them from one list "
                             "into one --out. Nothing was merged.")
        offered = sum(len(rec.get("days") or []) for rec in recs)
        if offered != int(recs[0].get("run_days") or 0):
            raise SystemExit("the shards were given %d session(s) and the run has %d. Nothing was "
                             "merged." % (offered, int(recs[0].get("run_days") or 0)))
    for key in _SHARD_SAME:
        if key == "arrival_s":
            continue                                    # checked, with its own message, in merge()
        vals = {json.dumps((doc.get("meta") or {}).get(key), sort_keys=True, default=str)
                for doc in docs}
        if len(vals) > 1:
            raise SystemExit("the shards were run with different %s %s; a merged number would pool "
                             "two rules. Rerun them under one into one --out. Nothing was merged."
                             % (key, sorted(vals)))
    return docs


# M2-C9: what the shards record about how they ran; the merged report states the shards' values
_MERGE_PROVENANCE = ("rules_sha", "rules_path", "rules_final", "holdout_unbounded", "no_coverage_gate",
                     "coverage", "coverage_file", "coverage_files", "trees", "seal",
                     "holdout_sessions_held_back")


def shard_dump_dir(candidate_dump, i):
    """The candidate dump's folder for shard i: one folder per shard, so no two shards share a file."""
    return os.path.join(candidate_dump, "shard-%d" % int(i))


def merged_candidate_dump(shard_metas):
    """The run's candidate dump summary from every shard's (CAND, 16 December 2026).

    The merge carried shard 0's meta, so the merged report stated a quarter of the run's candidate
    rows and the null shares of a quarter of its sessions. The counts are rebuilt from every shard's
    per-session counts, and the files are named with the shard folder each one is in. None when no
    shard wrote a dump; a shard whose dump has no per-session counts leaves the counts unstated.
    """
    dumps = [sm.get("candidate_dump") for sm in shard_metas]
    if not any(isinstance(d, dict) for d in dumps):
        return None
    by_day, files = {}, {}
    for i, d in enumerate(dumps):
        if not isinstance(d, dict):
            continue
        for name, size in (d.get("files") or {}).items():
            files["shard-%d/%s" % (i, name)] = size
        if d.get("by_day") is None:
            return {"files": files, "null_rule": cand.NULL_RULE,
                    "not_cut": "shard %d's dump records no per-session counts, so the run's are "
                               "unknown" % i}
        by_day.update(d["by_day"])
    out = cand.summary_for_days({"by_day": dict(sorted(by_day.items())), "files": files},
                                lambda _d: True)
    out.pop("files_note", None)
    out["bytes"] = sum(files.values())
    return out


def merge(out, n, meta):
    results, bound = [], []
    carried = {}
    check_shards(out, n)
    for i in range(int(n)):
        p = os.path.join(out, "shard-%d.json" % i)
        r, b = _load(p)
        if i == 0:
            try:
                carried = json.load(open(p)).get("meta") or {}
            except Exception:
                carried = {}
        results.extend(r)
        bound.extend(b)
    # the shards carry the run's own meta (the ATR calibration, the ranking coverage, the first
    # tradable day, the splits stamp); the merge must not replace it with a fresh dict
    asked = dict(meta)
    meta = dict(carried, **meta)
    # M2-C9: how the shards ran is the shards' fact, not the merge invocation's. The merge's own meta
    # always says rules_sha None, holdout_unbounded False and no_coverage_gate False, and laid over the
    # shards' it reported a sharded run with no rules hash, an unbounded run as bounded and an ungated
    # run as gated. A merge typed with rules other than the shards' is refused.
    if asked.get("rules_sha") and carried.get("rules_sha") and \
            str(asked["rules_sha"]) != str(carried["rules_sha"]):
        raise SystemExit("the shards ran under rules sha256 %s and the merge was given %s. Nothing was "
                         "merged." % (carried["rules_sha"], asked["rules_sha"]))
    if asked.get("holdout_start") and carried.get("holdout_start") and \
            str(asked["holdout_start"]) != str(carried["holdout_start"]):
        raise SystemExit("the shards ran with the holdout from %s and the merge was given %s. Nothing "
                         "was merged." % (carried["holdout_start"], asked["holdout_start"]))
    for key in _MERGE_PROVENANCE:
        if key in carried:
            meta[key] = carried[key]
    # EA-20: every shard must have priced its entries at the same arrival delay, and the merged report
    # names the shards' delay, not one typed at the merge
    arrivals = {_shard_meta(os.path.join(out, "shard-%d.json" % i)).get("arrival_s")
                for i in range(int(n))}
    if len(arrivals) > 1:
        raise SystemExit("the shards were run at different order arrival delays %s; rerun them at one "
                         "delay into one --out" % sorted(arrivals, key=str))
    shard_arrival = next(iter(arrivals)) if arrivals else None
    if shard_arrival is not None:
        meta["arrival_s"] = shard_arrival
        meta["arrival_source"] = carried.get("arrival_source") or meta.get("arrival_source")
    # a shard's count is its own sessions; the run's is their sum, or the gate reads a fifth of it
    # CAND: the candidate dump is every shard's, not shard 0's
    _dump_meta = merged_candidate_dump([_shard_meta(os.path.join(out, "shard-%d.json" % i))
                                        for i in range(int(n))])
    if _dump_meta is not None:
        meta["candidate_dump"] = _dump_meta
    meta["sessions_run"] = sum(_shard_sessions(os.path.join(out, "shard-%d.json" % i))
                               for i in range(int(n)))
    # the warm-up is the sessions before the run's first tradable day: a property of the whole run, so
    # it is counted over the merged results. Shard 0 starts after the warm-up, so its own count said 5
    # of 28 sessions and the report printed a development period that began on day 6.
    ft = [m.get("first_tradable_day") for m in
          (_shard_meta(os.path.join(out, "shard-%d.json" % i)) for i in range(int(n)))]
    ft = [x for x in ft if x]
    if ft:
        meta["first_tradable_day"] = min(ft, key=str)
        meta["warmup_sessions"] = len([r for r in results
                                       if str(getattr(r, "day", None)) < str(meta["first_tradable_day"])])
    # the gap log is a property of the whole run, and it is a file, not only a count: each shard wrote
    # its own rows, so the merged run concatenates them into data_gap.jsonl and counts those. A merged
    # run that named data_gap.jsonl without writing it left the report pointing at a file that is not
    # there, and a count with no rows behind it cannot be audited (§11.3, item 3).
    try:
        gap_rows = []
        for i in range(int(n)):
            p = os.path.join(out, "data_gap-shard-%d.jsonl" % i)
            try:
                with open(p) as f:
                    gap_rows.extend(json.loads(line) for line in f if line.strip())
            except FileNotFoundError:
                continue
        # shard order is not day order: concatenating them leaves the log as 0,4,8,...,1,5,9,... and the
        # single-process run writes it chronologically. Same rows, but a file an auditor reads in order.
        gap_rows.sort(key=lambda r: (str(r.get("day")), str(r.get("symbol")),
                                     str(r.get("minute"))))
        GAP.write(gap_rows, os.path.join(out, "data_gap.jsonl"))
        meta["data_gap"] = dict(GAP.counts(gap_rows), file="data_gap.jsonl")
    except Exception as e:
        meta["data_gap"] = {"error": "%s: %s" % (type(e).__name__, e)}
    # the applied-splits log is a property of the whole run too: each shard read its own slice of
    # the reading sessions, so the rows are merged rather than taken from shard 0
    meta["splits_applied"] = corporate.merge_applied(
        *[(_shard_meta(os.path.join(out, "shard-%d.json" % i)).get("splits_applied") or [])
          for i in range(int(n))])
    meta["splits_applied_count"] = len(meta["splits_applied"])
    corporate.write_applied(os.path.join(out, "splits_applied.jsonl"), meta["splits_applied"])
    # each shard wrote its own log, so the merged meta must name the run's file, not shard 0's
    meta["splits_applied_file"] = "splits_applied.jsonl"
    # the ranking coverage is counted per year in each shard, so it is summed the same way
    cov = {}
    for i in range(int(n)):
        for yr, row in (_shard_meta(os.path.join(out, "shard-%d.json" % i))
                        .get("ranking_coverage") or {}).items():
            cur = cov.setdefault(yr, {"sessions": 0, "removed_name_sessions": 0,
                                      "startup_removed": 0, "listing_removed": 0})
            for k in cur:
                cur[k] += int(row.get(k) or 0)
    if cov:
        meta["ranking_coverage"] = cov
    # MR11: the per-session records the holdout cut reads, every shard's; a shard that kept none
    # leaves the run without them, and the parts then withhold the block rather than cut it wrongly
    shard_metas = [_shard_meta(os.path.join(out, "shard-%d.json" % i)) for i in range(int(n))]
    if all(isinstance(sm.get("ranking_coverage_by_day"), dict) for sm in shard_metas):
        meta["ranking_coverage_by_day"] = {d: v for sm in shard_metas
                                           for d, v in sm["ranking_coverage_by_day"].items()}
    else:
        meta.pop("ranking_coverage_by_day", None)
    cals = {d: v for sm in shard_metas for d, v in (sm.get("atr_calibration_days") or {}).items()}
    if cals:
        firsts = {}
        for d in sorted(cals):
            firsts.setdefault(_part_of(meta, d), d)
        meta["atr_calibration_days"] = {d: cals[d] for d in firsts.values()}
        meta["atr_calibration"] = cals[min(cals)]
    # the per-day series are per shard and have to be merged, not taken from shard 0: the QQQ block and
    # the deployment figures are computed over the sessions each shard ran, so taking shard 0's left the
    # §11.5 benchmark comparison measured on a fifth of the run
    qqq_opens, qqq_closes, qqq_returns, deployment = {}, {}, {}, {}
    qqq_session = {}
    raw_complete = True
    for i in range(int(n)):
        m = _shard_meta(os.path.join(out, "shard-%d.json" % i))
        o_i, c_i = m.get("qqq_opens") or {}, m.get("qqq_closes") or {}
        if not c_i:
            raw_complete = False
        qqq_opens.update(o_i)
        qqq_closes.update(c_i)
        qqq_returns.update(m.get("qqq_daily_returns") or {})
        qqq_session.update(m.get("qqq_session_returns") or {})
        for book, per_day in (m.get("deployment") or {}).items():
            deployment.setdefault(book, {}).update(per_day or {})
    if qqq_closes and raw_complete:
        # A2B-47: each shard's per-day move was measured against the previous close in THAT shard, so an
        # interleaved shard recorded a multi-session move as a day's move and merging the maps kept the
        # jumps. The prices are what a shard can state without knowing the run's day order; the series is
        # derived once, here, over all of them - which is what a single process would have produced.
        meta["qqq_opens"] = {d: qqq_opens[d] for d in sorted(qqq_opens)}
        meta["qqq_closes"] = {d: qqq_closes[d] for d in sorted(qqq_closes)}
        derive_qqq_returns(meta)
    elif qqq_returns:
        # a shard that states no prices cannot be re-derived: fall back to the union it recorded
        meta["qqq_daily_returns"] = {d: qqq_returns[d] for d in sorted(qqq_returns)}
        # D2: a session's open-to-close move is its own, so the union is exact
        if qqq_session:
            meta["qqq_session_returns"] = {d: qqq_session[d] for d in sorted(qqq_session)}
    if deployment:
        meta["deployment"] = {b: {d: deployment[b][d] for d in sorted(deployment[b])}
                              for b in sorted(deployment)}
    # the counts that are properties of the whole run, summed rather than taken from shard 0
    for key in ("tradable_sessions", "days_not_in_calendar", "half_days"):
        tot = sum(int((_shard_meta(os.path.join(out, "shard-%d.json" % i)).get(key) or 0))
                  for i in range(int(n)))
        if tot:
            meta[key] = tot
    no_bars = []
    for i in range(int(n)):
        no_bars.extend(_shard_meta(os.path.join(out, "shard-%d.json" % i)).get("days_without_bars") or [])
    if no_bars:
        meta["days_without_bars"] = sorted(set(no_bars))       # M2-C12: every shard's, not shard 0's
    halves = []
    for i in range(int(n)):
        halves.extend(_shard_meta(os.path.join(out, "shard-%d.json" % i)).get("half_day_list") or [])
    if halves:
        meta["half_day_list"] = sorted(halves)
    qc = {}
    for i in range(int(n)):
        c = _shard_meta(os.path.join(out, "shard-%d.json" % i)).get("qqq_coverage") or {}
        if not c:
            continue                    # no shard carried the block: the merged run must not invent one
        for k in ("sessions", "missing_minutes", "sessions_with_missing"):
            qc[k] = qc.get(k, 0) + int(c.get(k) or 0)
    if qc:
        meta["qqq_coverage"] = qc
    results.sort(key=lambda r: str(r.day))
    bound.sort(key=lambda r: str(r.day))
    # the run's own period, not shard 0's: every shard ran a slice of the same window
    if results:
        meta["first_day"] = str(results[0].day)
        meta["last_day"] = str(results[-1].day)
        if meta.get("development_last_day"):
            meta["development_last_day"] = meta["last_day"]
    # the missed book is a property of the whole run: its rows are per day, so they are concatenated and
    # the block is rebuilt. Shard 0's copy said "4 of 8 sessions" for a run of eight, and its gate line
    # read as closed on a quarter of the evidence.
    try:
        rows = [row for r in results for row in (getattr(r, "missed_rows", None) or [])]
        trades = [t for r in results for t in (getattr(r, "trades", None) or [])]
        filled = missed.filled_pcts(trades)
        meta["missed"] = missed.report_block(rows, filled, sessions_seen=len(results), trades=trades,
                                             window_s=float(meta.get("entry_window_s") or 10.0),
                                             ambiguous=sum(getattr(r, "ambiguous", 0) or 0
                                                           for r in results))
    except Exception as e:
        meta["missed"] = {"error": "%s: %s" % (type(e).__name__, e)}
    doc, md = write_reports(out, results, bound, meta, _merged_compound(out, results, meta))
    global _last
    _last = (results, bound)
    return doc, md


def _merged_compound(out, results, meta):
    """The compounded pass a sharded run wrote, when it is this run's pass.

    A2B-52: the second replay is sequential - session N+1 starts at session N's ending equity - so it
    cannot be sharded by interleaved days. It runs as its own invocation over the whole day list and
    leaves compound.json beside the shards; this is where the merged report picks it up. A file that
    replayed other sessions, or was made under other sealed rules, is refused: a compounded figure
    built from a different run is worse than a blank one.
    """
    block = C.load(os.path.join(out, C.FILE))
    if not block:
        return None
    days = [str(d) for d in block.get("days") or []]
    sessions = sorted(str(r.day) for r in results)
    why = None
    if days != sessions:
        why = ("the compounded pass replayed %d session(s) and the merged run replayed %d; their day "
               "lists differ" % (len(days), len(sessions)))
    else:
        mine = (block.get("provenance") or {}).get("rules_sha")
        if mine and meta.get("rules_sha") and str(mine) != str(meta["rules_sha"]):
            why = ("the compounded pass was made under rules sha256 %s and this run under %s"
                   % (mine, meta["rules_sha"]))
    if why:
        meta["compound"] = {"file": C.FILE, "error": why}
        return {"basis": None, "books": {}, "days": days, "error": why}
    meta["compound"] = {"file": C.FILE, "sessions": block.get("sessions"),
                        "source": block.get("source")}
    return block


def compound_pass(days, store, out, meta, books=None, start=None, allow_no_calendar=False,
                  unadjusted=False, quiet=False):
    """The compounded account alone: one sequential pass, no report.

    A2B-52. For a sharded run this is the second invocation: `--compound-pass` over the whole day list
    writes compound.json, and `--merge` puts it in the report. It runs the same sessions through the
    same `_session_kwargs` builder as the first pass, so the two cannot read different data.
    """
    splits = corporate.require(corporate.store_path(store) or store, days, what="the replay",
                               allow_missing=unadjusted)
    meta = dict(meta)
    meta.setdefault("account_names", [b.name for b in B.ACCOUNTS])
    if books is None:
        books = B.all_books()
    if meta.get("latency_s") is None:
        meta["latency_s"] = declared_latency(meta.get("rules_path"))[0]
    if meta.get("entry_window_s") is None:
        meta["entry_window_s"] = declared_window(meta.get("rules_path"))[0]
    if meta.get("arrival_s") is None:
        meta["arrival_s"] = float(R.ORDER_ARRIVAL_S)
    require_coverage(days, meta, allow_missing=bool(meta.get("no_coverage_gate")))
    session_ends = (require_session_ends(store, days, allow_missing=allow_no_calendar)
                    if hasattr(store, "days") else {})
    seal = _seal(seal_home(store, out), meta.get("rules_sha"))
    run_ = C.CompoundRun(books, start=(start if start is not None else C.DEFAULT_START))
    for day in days:
        day_bars, history, rank, atr, k, _cal = per_day_inputs(store, day, splits)
        if not day_bars:
            continue
        kw = _session_kwargs(store, day, day_bars, rank, atr, k, meta, splits, session_ends,
                             books, seal=seal)
        run_.day(day, day_bars, history, kw)
        if not quiet:
            print("%s  compounded equity %s" % (day, " ".join(
                "%s %.2f" % (n, run_.equity[n]) for n in run_.names[:3])))
    block = run_.block()
    block["provenance"] = {"rules_sha": meta.get("rules_sha"),
                           "replay_tree": (meta.get("trees") or {}).get("replay")}
    C.write(block, os.path.join(out, C.FILE))
    return block


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store")
    ap.add_argument("--synthetic", type=int, default=0)
    ap.add_argument("--out", default="out")
    ap.add_argument("--rules", default=None, help="the frozen rules file, for its sha256")
    ap.add_argument("--holdout-start", default=None)
    ap.add_argument("--no-holdout", action="store_true",
                    help="a scratch run on a fixture store: no seal and no boundary, and the index "
                         "it writes declares itself unbounded. Never for a run whose number matters")
    ap.add_argument("--rules-final", action="store_true",
                    help="an assertion, not the switch: rules_final is derived from the seal, "
                         "and a run whose seal records the opening with matching rules writes "
                         "rules_final true with or without this flag. Passing it when the seal "
                         "disagrees is refused, and it writes nothing")
    ap.add_argument("--unseal", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--day", default=None,
                    help="replay exactly this session. For the probe: pick a development day at "
                         "least 21 sessions in, so names have the 20-session history the ranking and "
                         "condition 5 need")
    ap.add_argument("--start", default=None, help="replay from this session onwards")
    ap.add_argument("--days", default=None,
                    help="FILE holding a JSON list of sessions to replay, for a sample run: the "
                         "same file the coverage gate reads, so both cover exactly the same days")
    ap.add_argument("--shard", default=None, help="i/n: run every nth day from i, for parallel boxes")
    ap.add_argument("--merge", default=None, help="n: merge the n shard files into one report")
    ap.add_argument("--candidate-dump", default=None,
                    help="DIR: write the per-year candidate dump and day bars the ablation reads")
    ap.add_argument("--coverage", default=None, action="append",
                    help="the coverage gate's document: the run refuses to start unless it passes "
                         "and covers exactly the sessions being replayed. Repeat it (or pass a "
                         "comma-separated list) for a gate that ran in shards: every document must "
                         "pass and together their days must cover the run's")
    ap.add_argument("--no-coverage-gate", action="store_true",
                    help="accept a run with no coverage document. For fixtures only: a real run on "
                         "an uncovered tape loses trades to no_quote with nothing in the report")
    ap.add_argument("--no-session-calendar", action="store_true",
                    help="treat every session as a 16:00 one. For fixtures only: a real run without "
                         "the calendar flattens half days at 15:50 on post-close prints")
    ap.add_argument("--unadjusted-diagnostic", action="store_true",
                    help="run WITHOUT splits, to measure what the adjustment changes. The report "
                         "is stamped SPLITS NOT APPLIED and is not a result")
    ap.add_argument("--compound", action="store_true",
                    help="also replay the compounded account over these sessions (A2B-52): every "
                         "session starts at the equity the previous one ended with, so the book's own "
                         "sizing decides the shares. Refused with --shard, whose interleaved days have "
                         "no previous session; use --compound-pass over the whole store and then "
                         "--merge")
    ap.add_argument("--compound-pass", action="store_true",
                    help="run ONLY the compounded account over these sessions, writing "
                         "<out>/compound.json for --merge to read. One sequential pass: it cannot be "
                         "sharded")
    ap.add_argument("--compound-start", default=None,
                    help="FILE: the equity each book starts the pass from - a compound.json (its last "
                         "equity per book) or a {book: equity} map. Default 100,000 each. For "
                         "running the pass in consecutive day ranges")
    ap.add_argument("--retest-v7", action="store_true",
                    help="SPEC §8.8: also run V7, the retest-entry shadow of V4, on the official run, "
                         "and write one row per V4 signal into each shard's results (retest_rows). "
                         "Run it into a NEW --out; `python -m monday.replay.retest` reports it. "
                         "Refused with --compound, --compound-pass and --merge")
    ap.add_argument("--arrival-latency-ms", type=float, default=None,
                    help="EA-20: the delay from sending an entry order to the broker having it, in ms. "
                         "Default %d, the pre-declared headline; the sensitivity runs are 0, 250 and "
                         "500, each into its own --out, compared with `latency-compare`"
                         % int(round(R.ORDER_ARRIVAL_S * 1000)))
    a = ap.parse_args(argv)
    # A2B-52: the compounded account is sequential, so it cannot ride a shard's interleaved days and
    # cannot be produced by a merge. Refused loudly rather than run over the wrong day list.
    if a.compound and (a.shard or a.merge):
        ap.error("--compound cannot be combined with --shard or --merge: the compounded account trades "
                 "each session at the equity the session before it ended with, and a shard holds every "
                 "nth day. Run --compound-pass over the whole store, then --merge, which reads what it "
                 "wrote.")
    if a.compound_pass and (a.shard or a.merge):
        ap.error("--compound-pass runs the whole day list in one process; it cannot be sharded or "
                 "merged. Give it --store (and --days/--start/--limit if the run used them) and no "
                 "--shard")

    if a.retest_v7 and (a.compound or a.compound_pass or a.merge):
        ap.error("--retest-v7 runs V7 beside the independent run's shards; the compounded account and "
                 "the merge do not carry it. Run it with --shard i/n into its own --out, then report it "
                 "with `python -m monday.replay.retest`")

    cov_files = [p.strip() for arg in (a.coverage or []) for p in str(arg).split(",") if p.strip()]
    meta = {"rules_sha": None,
            "coverage_file": (cov_files[0] if len(cov_files) == 1 else None),
            "coverage_files": cov_files,
            "no_coverage_gate": bool(a.no_coverage_gate)}
    if a.retest_v7:
        meta["retest"] = "V7"
    if a.arrival_latency_ms is not None:
        if not 0.0 <= float(a.arrival_latency_ms) <= 10000.0:
            ap.error("--arrival-latency-ms must be between 0 and 10000")
        meta["arrival_s"] = float(a.arrival_latency_ms) / 1000.0
        meta["arrival_source"] = (
            "set for this run (--arrival-latency-ms %g); the pre-declared headline is %d ms"
            % (float(a.arrival_latency_ms), int(round(R.ORDER_ARRIVAL_S * 1000))))
    if a.rules:
        meta["rules_sha"] = holdout.rules_sha256(a.rules)
        meta["rules_path"] = a.rules

    # B2 (§11.5): the seal is the data root's, one file the replay and the fetcher both read, not
    # one per --out. A fresh --out used to find no seal at all, so a later --holdout-start was
    # accepted there and the sealed days were replayed as development. Only a run with no store (a
    # merge, which reads the shards that ran under the root's seal, or --synthetic) reads --out.
    home = a.store or a.out
    if a.store:
        try:
            holdout.refuse_stray(a.out, home)
        except holdout.SealError as e:
            raise SystemExit(str(e))
        if getattr(a, "no_holdout", False) and holdout.sealed_boundary(home):
            raise SystemExit(
                "--no-holdout asks for a run with no boundary, and the data root is sealed at %s (%s). "
                "A run without the boundary would read the sealed days. Nothing was run."
                % (holdout.sealed_boundary(home), os.path.join(home, holdout.SEAL_NAME)))

    # provenance: the tree that ran, the rules that are sealed, the boundary the holdout starts at.
    # The live tree's commit comes from the caller (the VPS hands it in); this tree's is read here.
    meta["trees"] = dict(meta.get("trees") or {}, replay=tree_commits())
    meta["seal"] = seal_block(home)
    # rules_final is derived, never accepted: it is true only when the seal records the holdout
    # opened AND the rules this run hashed are the rules the seal froze. A flag that could set it
    # would make every guard built on it - the index field, the checker's refusal, the dashboard -
    # a guard anyone could switch off by typing a word. --rules-final survives as an assertion: the
    # operator may claim it, and the run refuses when the seal disagrees.
    seal = meta.get("seal") or {}
    final = bool(seal.get("unsealed")) and bool(meta.get("rules_sha")) and \
        str(meta.get("rules_sha")) == str(seal.get("rules_sha256"))
    if getattr(a, "rules_final", False) and not final:
        raise SystemExit(
            "the run was told --rules-final, but %s does not record the holdout opened with these "
            "rules: seal unsealed=%r, seal sha256=%s, this run's rules sha256=%s. rules_final is "
            "derived from the seal, not declared. Nothing was run."
            % (os.path.join(home, holdout.SEAL_NAME), seal.get("unsealed"),
               seal.get("rules_sha256"), meta.get("rules_sha")))
    meta["rules_final"] = final
    meta["holdout_unbounded"] = bool(getattr(a, "no_holdout", False))
    if a.holdout_start:
        meta["holdout_start"] = a.holdout_start

    if a.merge:
        if not a.store and not meta.get("seal"):
            # a merge reads shards that ran under the data root's seal and carry it in their meta;
            # with no --store it has no seal of its own to set beside theirs
            meta.pop("seal", None)
            meta.pop("rules_final", None)
        meta["data_source"] = "sip"
        doc, md = merge(a.out, a.merge, meta)
        print("merged %s shards; wrote %s/report.md" % (a.merge, a.out))
        return 0

    if a.synthetic:
        from . import synth
        days = ["2025-02-%02d" % (d + 1) for d in range(a.synthetic)]
        store = _SyntheticStore(days)
        meta["synthetic"] = True
        meta["data_source"] = "synthetic"
        # The synthetic store has no calendar; --no-session-calendar is the fixture's way to say so,
        # and the refusal's own message names it, so the flag has to reach this run too.
        doc, md = run(days, store, a.out, meta, candidate_dump=a.candidate_dump,
                      compound_pass=a.compound, allow_no_calendar=a.no_session_calendar)
        print(md.split("\n")[0])
        print("wrote %s/report.md" % a.out)
        return 0

    if not a.store:
        ap.error("--store or --synthetic is required")
    store = Store(a.store)
    # M2-C16 (§11.7): each selector picks from days.json, and the chain below honours one of them.
    # Two given together used to drop the later ones silently; which combination is meant is not this
    # code's choice, so it is refused.
    chosen = [name for name, v in (("--day", a.day), ("--days", a.days), ("--start", a.start),
                                   ("--limit", a.limit)) if v]
    if len(chosen) > 1:
        ap.error("%s select the run's days in different ways; give one of them" % " and ".join(chosen))
    if a.day:
        if a.day not in store.days:
            ap.error("--day %s is not in %s/days.json" % (a.day, a.store))
        days = [a.day]
    elif a.days:
        want = json.load(open(a.days))
        missing = [d for d in want if d not in store.days]
        if missing:
            ap.error("--days %s names %d session(s) not in %s/days.json, starting with %s"
                     % (a.days, len(missing), a.store, missing[0]))
        days = [d for d in store.days if d in set(want)]
    elif a.start:
        days = [d for d in store.days if d >= a.start]
        if not days:
            ap.error("--start %s leaves no session in %s/days.json" % (a.start, a.store))
    else:
        days = store.days[:a.limit] if a.limit else store.days
    meta["data_source"] = "sip"
    # provenance: the tree that ran, the rules that are sealed, the boundary the holdout starts at.
    # The live tree's commit comes from the caller (the VPS hands it in); this tree's is read here.
    meta["trees"] = dict(meta.get("trees") or {}, replay=tree_commits())
    meta["seal"] = seal_block(home)

    os.makedirs(a.out, exist_ok=True)
    # C2: the boundary is the seal's, not this run's argument. With no seal the argument stands. B2:
    # the seal is the data root's, so a later --holdout-start is refused on every --out alike.
    try:
        a.holdout_start = holdout.require_boundary(home, a.holdout_start,
                                                  allow_unbounded=bool(a.no_holdout))
    except holdout.SealError as e:
        raise SystemExit(str(e))
    # M2-C11: the report's boundary is the one the run filters on. It was set above from the argument
    # alone, before the seal was read, so a run after the unseal with no --holdout-start pooled the
    # development sessions with the holdout in one report (§11.9).
    if a.holdout_start:
        meta["holdout_start"] = a.holdout_start
    # A2B-53: an authorized unseal is what makes the holdout replayable, so it is applied BEFORE the
    # days are filtered. It used to run after the filter, which meant the invocation that opened the
    # holdout replayed development dates only - and so did every invocation after it, because the
    # filter looked at the boundary and never at the seal's `unsealed` record.
    if a.unseal:
        # 16 December 2026: the holdout is opened once. A second --unseal on a seal that is already
        # open is refused here, before anything is replayed, instead of ending in a traceback. A rerun
        # after the unseal leaves --unseal off: the seal's boundary and its `unsealed` record are
        # enough to replay every session and write both reports.
        try:
            holdout.unseal(home, a.unseal, reason="cli")
        except holdout.SealError as e:
            raise SystemExit("%s. The holdout is opened once; a rerun after the unseal is run "
                             "without --unseal and still writes both reports. Nothing was run." %
                             str(e).rstrip("."))
        meta["seal"] = seal_block(home)
        # rules_final was derived above from the seal as it stood before this unseal, so a run that
        # opens the holdout in the same invocation wrote `rules_final: false` beside `unsealed: true`
        # and failed --check-index on both reports (16 December 2026). Derived again, the same way.
        seal = meta.get("seal") or {}
        meta["rules_final"] = bool(seal.get("unsealed")) and bool(meta.get("rules_sha")) and \
            str(meta.get("rules_sha")) == str(seal.get("rules_sha256"))
    if a.holdout_start and not holdout.is_unsealed(home):
        blocked = [d for d in days if d >= a.holdout_start]
        days = [d for d in days if d < a.holdout_start]
        if blocked:
            if a.day:
                raise SystemExit("--day %s is inside the sealed holdout (from %s). The holdout is "
                                 "opened once, with the unseal token, and never for a probe. No report "
                                 "was written." % (a.day, a.holdout_start))
            print("holding back %d session(s) from %s: the holdout is sealed and is not replayed"
                  % (len(blocked), a.holdout_start))
        meta["holdout_sessions_held_back"] = len(blocked)
        if not days:
            print("no sessions before the holdout start %s: nothing to replay" % a.holdout_start)
            return 2
    # M2-C12 (§11.7): "A day in the calendar with no tape is not in the run and is not counted as a
    # missed read." It used to be replayed against an empty tape and counted in every per-session
    # figure. A store with no tape folder at all is a bars-only fixture and is run as before.
    tape_dir = os.path.join(a.store, "tape")
    if os.path.isdir(tape_dir):
        no_tape = [d for d in days if not os.path.exists(os.path.join(tape_dir, "%s.json" % d))]
        if no_tape:
            if a.day:
                raise SystemExit("--day %s has no tape in %s: a day with no tape is not in the run "
                                 "(SPEC 11.7). Nothing was run." % (a.day, tape_dir))
            print("leaving out %d session(s) with no tape (SPEC 11.7), starting with %s"
                  % (len(no_tape), no_tape[0]))
            gone = set(no_tape)
            days = [d for d in days if d not in gone]
        meta["days_without_tape"] = no_tape
        if not days:
            print("no session with a tape: nothing to replay")
            return 2
    if a.holdout_start and a.rules:
        # the end of the window is the last session the store holds: §11.4 seals the last twelve
        # months of the data, so the data's own last day is where the holdout ends. Not inferred from
        # "twelve months" and not a second argument nobody would pass.
        try:
            holdout.seal(a.rules, home, a.holdout_start,
                         holdout_end=(store.days[-1] if store.days else None))
        except holdout.SealError as e:
            raise SystemExit("%s. Nothing was run." % e)
        meta["seal"] = seal_block(home)          # the seal written just now is the one the index reads
    if a.compound_pass:
        # the second invocation of a sharded run: the whole day list, one process, in day order
        start = C.start_from(a.compound_start) if a.compound_start else None
        block = compound_pass(days, store, a.out, meta, start=start,
                              allow_no_calendar=a.no_session_calendar,
                              unadjusted=a.unadjusted_diagnostic)
        print("the compounded account: %d session(s); wrote %s/%s"
              % (block["sessions"], a.out, C.FILE))
        return 0
    if a.shard:
        i, n = [int(x) for x in a.shard.split("/")]
        if not (n >= 1 and 0 <= i < n):
            ap.error("--shard %s: i must be in 0..n-1" % a.shard)
        shard_record = _shard_record(days, i, n)
        days = [d for k, d in enumerate(days) if k % n == i]
        # one line per session, as the single-process run prints: the only progress a shard shows
        # while it runs, which the box needs to see how far it got before the session (16 Dec 2026)
        doc, md = run(days, store, a.out, meta, quiet=False,
                      unadjusted=a.unadjusted_diagnostic,
                      # CAND (16 December 2026): a folder per shard under --candidate-dump. The dump's
                      # files are named by year alone, so every shard opened the same files for writing
                      # and each truncated the others'; run in waves, a later wave emptied the earlier
                      # one's. The merge states the run's counts from every shard's.
                      candidate_dump=(shard_dump_dir(a.candidate_dump, i) if a.candidate_dump
                                      else None),
                      allow_no_calendar=a.no_session_calendar,
                      # one file per shard: the shards run concurrently against one --out, and every
                      # one of them writing the same splits_applied.jsonl is a path several processes
                      # truncate at once. The merge rewrites the run's file from the shard metas.
                      splits_path="splits_applied-shard-%d.jsonl" % i,
                      gap_path="data_gap-shard-%d.jsonl" % i)
        # the shard file must carry the run's own meta (calibration, coverage, splits, data_gap,
        # sessions_run): a shard's meta is what merge() reads, and the bare argument dict has none
        # of it, which would turn a five-shard run into a report with no sessions and no splits
        # M2-C7: the run's meta, not doc["meta"]: after the unseal the doc is the development part
        json.dump(dict(_dump(*_last), meta=_last_meta, shard=shard_record),
                  open(os.path.join(a.out, "shard-%d.json" % i), "w"), default=str)
        print("shard %d/%d: %d days" % (i, n, len(days)))
        return 0
    doc, md = run(days, store, a.out, meta, unadjusted=a.unadjusted_diagnostic,
                  candidate_dump=a.candidate_dump, allow_no_calendar=a.no_session_calendar,
                  compound_pass=a.compound,
                  compound_start=(C.start_from(a.compound_start) if a.compound_start else None))
    print("wrote %s/report.md" % a.out)
    return 0


class _SyntheticStore:
    """Synthetic days for exercising the machinery. Never a result."""

    def __init__(self, days):
        from . import synth
        self.days = days
        self._bars = {}
        self._hist = {}
        self._tape = {}
        for n, d in enumerate(days):
            self._bars[d] = synth.make_day(seed=n + 1, symbols=6, trend=0.0005, vol=0.0008)
            self._hist[d] = synth.make_day(seed=n + 1, symbols=6, trend=0.0005, vol=0.0008,
                                           spike=1.0)
            self._tape[d] = synth.tape_for(self._bars[d], d)

    def bars(self, day):
        return self._bars.get(day, {})

    def hist(self, day):
        """Prior sessions, without today's volume spike: the baseline must not include today."""
        return self._hist.get(day, {})

    def tape(self, day):
        return self._tape.get(day, {})


if __name__ == "__main__":
    sys.exit(main())
