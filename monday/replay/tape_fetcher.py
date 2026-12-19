#!/usr/bin/env python3
"""Fetch the ask path the replay needs: NBBO quotes for exactly the qualifying minutes.

Why this exists: the §6 limit entry is tested against the recorded ask path, and without one the
replay refuses every entry with no_quote. Which minutes to fetch is not decided here: it comes from
the coverage gate (tape_coverage), which computes the requirement with the replay's own rule
functions, and from its pull list when one is given. §11.3 is why that is not lookahead - the
requirement is computed from data at or before t.

    python3 -m monday.replay.tape_fetcher --store DIR --out DIR --day 2024-06-03 --dry-run
    python3 -m monday.replay.tape_fetcher --store DIR --out DIR --days 2024-06-03 2024-06-04
    python3 -m monday.replay.tape_fetcher --store DIR --out DIR --all

It writes tape/<day>.json in exactly the shape the replay reads:

    {symbol: {"<minute index>": [[seconds_since_09:30, bid, ask, null], ...]}}

and nothing else. A minute it cannot fetch stays absent: no quote is ever invented, and the replay
will refuse that entry with no_quote, which is the honest outcome.

Resumable per day and per symbol: state lives in <out>/tape-state.json, and a symbol already done
for a day is skipped. Progress goes to <out>/tape-progress.log, one line per day.

Rate limits: Algo Trader Plus allows 10,000 historical calls a minute. This defaults to 240 a
minute and backs off on 429 and on 5xx, so a stalled API slows it down rather than hammering it.
"""
import argparse
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from . import bars as bars_mod   # noqa: E402
from . import corporate   # noqa: E402
from . import signals as sig   # noqa: E402

DATA_API = "https://data.alpaca.markets"
QUOTES = "/v2/stocks/quotes"
TRADES = "/v2/stocks/trades"     # EA-33: the 20-day trades sample only, never the whole tape


class RateLimited(RuntimeError):
    pass


# the empty note says WHY a minute has no quote: a window that was refused, one that stopped at
# the page cap, or an answer with no rows in it. A capped or refused window was never answered, so
# it is not an empty minute and the coverage gate keeps asking for it.
EMPTY_NOTE_VERSION = 2
REASON_NO_ROWS = "no_rows"
REASON_CAPPED = "capped"
REASON_REFUSED = "refused"


class PageCapReached(RuntimeError):
    """A quote request that stopped at the page cap with pages still to come.

    Not an answer. Rows arrive oldest first, so the minutes missing past the cap are the later
    ones - the exit minutes of a long hold - and filing them as "the feed had nothing" hides a
    hole the gate then stops asking about.
    """


class AlpacaQuotes:
    """GET /v2/stocks/quotes, following next_page_token, with a backoff that never hammers."""

    def __init__(self, key, secret, feed="sip", calls_per_minute=240, log=None, sleep=time.sleep,
                 adopt_rate_header=True, jitter=random.uniform):
        self.key, self.secret, self.feed = key, secret, feed
        # the rate is a parameter, not a number nobody checked: `calls_per_minute` is the cap, and
        # `X-RateLimit-Limit` on a live response replaces the guess with the account's own figure
        # (never above the cap). Until a header is seen the configured rate is used and said so.
        self.rate_cap = max(0, int(calls_per_minute))       # 0 means: take the account's own figure
        self.base_interval = 60.0 / (self.rate_cap or 240)
        self.min_interval = self.base_interval
        self.rate_source = ("configured %d/min (no X-RateLimit-Limit seen yet)" % self.rate_cap
                            if self.rate_cap else "fallback 240/min (no X-RateLimit-Limit seen yet)")
        self.adopt_rate_header = adopt_rate_header
        self.rate_adopted = False
        self.jitter = jitter
        self.consecutive_refusals = 0
        self.pinned_since = None        # when the interval first went above the "this is slow" mark
        self.stall_logged = False
        self.last_call = 0.0
        self.calls = 0
        self.log = log or (lambda *a: None)
        self.sleep = sleep
        # ONE pace for the whole process, not one per worker. The rate limit is on the account, so a
        # lock per thread would multiply the rate by the number of workers: eight workers at 240 a
        # minute is 1,920 a minute, which is a 429 at three in the morning with nobody watching.
        self.pace = threading.Lock()
        # ONE pause for the whole process, set when the server says we are over the limit and slept
        # out inside the pace. Backing off outside the lock made the wait per worker: one worker slept
        # sixty seconds while the other seven kept asking at the paced interval, which is how a 429
        # becomes a storm on hour nine with nobody watching.
        self.pause_until = 0.0

    def _note_stall(self):
        """Say once, in the log, that the rate is pinned - the failure that looks like it is working.

        At one request a minute the pull is not broken; it is hundreds of thousands of requests from
        finished. A successor reading the log needs that sentence, not a quiet line of progress.
        """
        if self.min_interval <= STALL_INTERVAL_SEC:
            self.pinned_since, self.stall_logged = None, False
            return
        if self.pinned_since is None:
            self.pinned_since = time.time()
        elif not self.stall_logged and time.time() - self.pinned_since > STALL_AFTER_SEC:
            self.stall_logged = True
            self.log("rate pinned: %.1fs between requests for %.0f minutes (%.0f requests a minute). "
                     "The pull is running and is far slower than the account allows; check the "
                     "refusals in this log." % (self.min_interval, (time.time() - self.pinned_since) / 60.0,
                                                60.0 / self.min_interval))

    def _wait_turn(self):
        """Take the one shared pace slot: sleep out the interval or a shared backoff, then stamp."""
        self._note_stall()
        with self.pace:
            wait = max(self.last_call + self.min_interval, self.pause_until) - time.time()
            if wait > 0:
                self.sleep(wait)
            self.last_call = time.time()
            self.calls += 1

    def _back_off(self, seconds):
        """Hold every worker for `seconds` from now: the server's limit is the account's, not a thread's."""
        with self.pace:
            self.pause_until = max(self.pause_until, time.time() + float(seconds))

    def _headers(self, resp):
        """The rate headers on a response, as a plain dict. Absent headers are absent, never guessed."""
        h = getattr(resp, "headers", None)
        if h is None:
            return {}
        try:
            return {str(k).lower(): str(v) for k, v in h.items()}
        except Exception:
            return {}

    def _observe_ok(self, h):
        """A good response: adopt the account's limit if it names one, and walk the interval back down."""
        limit = h.get("x-ratelimit-limit")
        if self.adopt_rate_header and limit and not self.rate_adopted:
            try:
                n = int(float(limit))
            except ValueError:
                n = 0
            if n > 0:
                adopted = min(n, self.rate_cap) if self.rate_cap else n
                self.base_interval = 60.0 / max(1, adopted)
                self.min_interval = min(self.min_interval, self.base_interval)
                self.rate_source = "X-RateLimit-Limit %d/min, pacing at %d/min" % (n, adopted)
                self.rate_adopted = True
                self.log("rate: the account allows %d calls a minute; pacing at %.2fs" % (n, self.min_interval))
        self.consecutive_refusals = 0
        # a throttle should cost minutes, not the rest of the night: ease back toward the configured
        # rate on every success instead of staying where the last refusal left us
        if self.min_interval > self.base_interval:
            with self.pace:
                self.min_interval = max(self.base_interval, self.min_interval * 0.95)

    def _pause_seconds(self, attempt, h=None):
        """How long every worker waits after a refusal: the server's own figure first, else converge."""
        h = h or {}
        reset = h.get("x-ratelimit-reset")
        if reset:
            try:
                secs = float(reset) - time.time()
                if 0 < secs <= 600:
                    return secs
            except ValueError:
                pass
        retry = h.get("retry-after")
        if retry:
            try:
                secs = float(retry)
                if 0 < secs <= 600:
                    return secs
            except ValueError:
                pass
        # nothing on the response to go on: converge, do not pick a value. 2 s, doubling, cap 60, and
        # about 20% of jitter so eight workers do not resume in lockstep and re-trigger it together
        back = min(60.0, (2 ** max(0, attempt)) * 2.0)
        return back * self.jitter(0.8, 1.2)

    def _once(self, params, attempt=0, path=QUOTES):
        self._wait_turn()
        url = DATA_API + path + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"APCA-API-KEY-ID": self.key,
                                                  "APCA-API-SECRET-KEY": self.secret})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                headers = self._headers(r)
                body = json.loads(r.read().decode())
            self._observe_ok(headers)
            return body
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 6:
                if e.code == 429:
                    self.consecutive_refusals += 1
                    # three refusals in a row is not a burst, it is a rate the account will not grant:
                    # halve it, so the pull converges instead of sitting at a number that never works
                    if self.consecutive_refusals >= 3:
                        with self.pace:
                            self.min_interval = min(60.0, self.min_interval * 2.0)
                        self.log("rate: %d refusals in a row, interval now %.2fs" %
                                 (self.consecutive_refusals, self.min_interval))
                back = self._pause_seconds(attempt, self._headers(e))
                self.log("backoff %.1fs on HTTP %d, every worker waits" % (back, e.code))
                self._back_off(back)
                return self._once(params, attempt + 1, path)
            raise
        except urllib.error.URLError:
            if attempt < 6:
                back = self._pause_seconds(attempt)
                self.log("backoff %.1fs on a network error, every worker waits" % back)
                self._back_off(back)
                return self._once(params, attempt + 1, path)
            raise

    def quotes(self, symbols, start_iso, end_iso, limit=10000, max_pages=40):
        """Quotes for one symbol or several in the same interval, as {symbol: [quote, ...]}.

        The endpoint takes a comma-separated symbol list and applies the limit across all of them,
        so several names can share one request. The response is a list for one symbol and a map
        for several; both shapes are handled here so the caller does not care.
        """
        syms = symbols if isinstance(symbols, str) else ",".join(sorted(symbols))
        out, token, pages = {}, None, 0
        while True:
            if pages >= int(max_pages) and token:
                msg = ("the page cap was reached: %d page(s) with a next_page_token still present "
                       "(%d symbol(s), %s..%s); the window was not answered"
                       % (pages, len(syms.split(",")), start_iso, end_iso))
                self.log("quote page cap: " + msg)
                raise PageCapReached(msg)
            params = {"symbols": syms, "start": start_iso, "end": end_iso,
                      "feed": self.feed, "limit": limit}
            if token:
                params["page_token"] = token
            body = self._once(params)
            got = body.get("quotes") or {}
            if isinstance(got, dict):
                for sym, rows in got.items():
                    out.setdefault(sym, []).extend(rows or [])
            else:
                for q in got:
                    out.setdefault(q.get("S") or syms.split(",")[0], []).append(q)
            token = body.get("next_page_token")
            pages += 1
            if not token:
                break
        return out

    def trades(self, symbols, start_iso, end_iso, limit=10000, max_pages=40):
        """Trade prints for one symbol or several, as {symbol: [trade, ...]} (EA-33's sample only).

        The same paging, pace and backoff as quotes; the endpoint is /v2/stocks/trades and each
        row carries `t` (time), `p` (price) and `s` (size).
        """
        syms = symbols if isinstance(symbols, str) else ",".join(sorted(symbols))
        out, token, pages = {}, None, 0
        while True:
            if pages >= int(max_pages) and token:
                raise PageCapReached("trade page cap: %d page(s) for %s..%s"
                                     % (pages, start_iso, end_iso))
            params = {"symbols": syms, "start": start_iso, "end": end_iso,
                      "feed": self.feed, "limit": limit}
            if token:
                params["page_token"] = token
            body = self._once(params, path=TRADES)
            got = body.get("trades") or {}
            if isinstance(got, dict):
                for sym, rows in got.items():
                    out.setdefault(sym, []).extend(rows or [])
            else:
                for q in got:
                    out.setdefault(q.get("S") or syms.split(",")[0], []).append(q)
            token = body.get("next_page_token")
            pages += 1
            if not token:
                break
        return out


_FRACTION = re.compile(r"\.(\d+)")


def _parse_ts(ts):
    """A feed timestamp as a datetime with an offset, whatever precision it carries.

    Alpaca stamps quotes to the nanosecond ("2021-12-14T14:30:05.123456789Z"), and datetime's
    fromisoformat before 3.11 refuses more than six fractional digits, so the fraction is trimmed
    rather than the row being dropped: a silently dropped quote is an empty tape that looks like a
    completed pass.
    """
    t = (ts or "").strip().replace("Z", "+00:00")
    m = _FRACTION.search(t)
    if m and len(m.group(1)) > 6:
        t = t[:m.start(1)] + m.group(1)[:6] + t[m.end(1):]
    return datetime.fromisoformat(t)


def _add(tape, day, sym, q, minutes, only_minute=None):
    """One quote into the tape, only if it falls in a minute we asked for."""
    ts = (q or {}).get("t") or ""
    try:
        when = _parse_ts(ts)
    except ValueError:
        return
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)      # the feed stamps UTC; a naive stamp is UTC
    # the minute is measured on the exchange's clock, not on UTC: converting first is what makes a
    # 14:30Z quote in December land on the 09:30 bar and not on a bar five hours away
    seconds = (when.astimezone(ET) - _open_et(day)).total_seconds()
    minute = int(seconds // 60)
    if minute not in minutes:
        return
    if only_minute is not None and minute != only_minute:
        return
    tape.setdefault(sym, {}).setdefault(str(minute), []).append(
        [round(seconds, 3), q.get("bp"), q.get("ap"), None])


MEM_FLOOR_BYTES = 4 * 1024 ** 3          # about 4 GiB: under this the fetch pauses, it does not OOM
STALL_INTERVAL_SEC = 10.0                # slower than this per request and the pull is pinned
STALL_AFTER_SEC = 15 * 60                # for this long, and the log says so once          # about 4 GiB: under this the fetch pauses, it does not OOM


def available_bytes(path="/proc/meminfo"):
    """MemAvailable in bytes, or None where the kernel does not publish it (not Linux)."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def total_bytes(path="/proc/meminfo"):
    """MemTotal in bytes, or None where the kernel does not publish it."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def wait_for_memory(floor, sleep=time.sleep, log=None, available=available_bytes, interval=5.0,
                    total=total_bytes):
    """Pause while available memory is under `floor`, and return once it is back above it.

    A pause that never resumes is a fetch that silently ends, so this is a loop and not a check: it
    keeps asking until the answer is above the floor. An unknown reading (no /proc/meminfo) is not a
    pause - the fetcher cannot police what it cannot see, and stalling on a platform that publishes
    nothing would end the pull on the first check.
    """
    log = log or (lambda *a: None)
    t = total()
    if t is not None and t <= floor:
        # a machine with less memory in total than the floor can never satisfy it, and a pause it can
        # never leave is a fetch that silently ends: the floor is off, and the log says so once
        log("memory floor: this machine has %.1f GiB in total, under the %.1f GiB floor; the floor is "
            "off for this run" % (t / 2.0 ** 30, floor / 2.0 ** 30))
        return 0.0
    waited = 0.0
    while True:
        a = available()
        if a is None or a >= floor:
            if waited:
                log("memory floor: %.1f GiB available, resuming after %.0fs"
                    % ((a or 0) / 2.0 ** 30, waited))
            return waited
        if not waited:
            log("memory floor: %.1f GiB available, under the %.1f GiB floor; pausing"
                % (a / 2.0 ** 30, floor / 2.0 ** 30))
        sleep(interval)
        waited += interval


def _write_json_atomic(path, obj, **kw):
    """Write beside the target and rename over it, so a crash cannot leave a half-written file.

    The tape is the expensive artifact here (seven hours to build, 26 GB in the store). A truncating
    write that dies mid-dump leaves a file that exists, parses as nothing and is skipped as present by
    the next run. `os.replace` is atomic on the same filesystem: the reader sees the old file or the
    new one, never half of either.
    """
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "." + os.path.basename(path) + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, **kw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:                                  # the rename itself is durable only once the folder is
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def clear_stale_tmp(out):
    """Remove the half-written files an interrupted run left. They are never tape and never state."""
    removed = []
    for sub in ("tape", "tape-empty", ""):
        d = os.path.join(out, sub) if sub else out
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            if name.startswith(".") and name.endswith(".tmp"):
                try:
                    os.remove(os.path.join(d, name))
                    removed.append(os.path.join(d, name))
                except OSError:
                    pass
    return removed


def plan_day(store, day, splits=None, log=None):
    """{symbol: {minute: role}}: the entry minutes the replay will read, from the coverage gate.

    The fetcher no longer decides which minutes to ask for. It used to carry its own reading of
    conditions 1-6 and its own guess at the exit minutes, and a second copy of a rule is a second
    thing that can be wrong: a tape that disagreed with the replay simply lost trades. The gate
    (tape_coverage) computes the requirement with the replay's own functions on the replay's own
    inputs, writes it to a pull list, and this is that list read back - the fetcher fetches what it
    is told and decides nothing.
    """
    from . import cli as cli_mod
    from . import tape_coverage as TC
    st = cli_mod.Store(store)
    if splits is None:
        splits = cli_mod.load_splits(st)
    day_bars, history, qqq, _atr, _k = TC.day_inputs(st, day, splits)
    ends = cli_mod.load_session_ends(st)
    _close_i, flat_i = TC.session_bounds(day_bars, ends.get(str(day)))
    return TC.entry_requirement(day_bars, history, qqq, flat_i)


def _windows(minutes, gap=5):
    """Contiguous minute runs, so one call covers a burst instead of one call per minute."""
    out = []
    for m in minutes:
        if out and m - out[-1][1] <= gap:
            out[-1][1] = m
        else:
            out.append([m, m])
    return out


def _open_et(day):
    """09:30 on `day` in New York time, with the offset that day actually had.

    Alpaca wants RFC3339 with an offset and rejects a naive timestamp, and the run spans five years,
    so the offset has to come from the zone and not from a constant: 09:30 is 14:30Z in December and
    13:30Z in July.
    """
    return datetime.fromisoformat("%sT09:30:00" % day).replace(tzinfo=ET)


def _iso(day, minute, end=False):
    """The request bound for `minute` as RFC3339 with its real offset, so DST cannot skew it."""
    t = _open_et(day) + timedelta(minutes=minute + (1 if end else 0))
    return t.isoformat()


class SealedDay(RuntimeError):
    """A day inside the sealed holdout: not fetched, not written."""


class TapeUnreadable(RuntimeError):
    """The day's tape file is on disk and cannot be read, so it cannot be merged into."""


def refuse_sealed(day, seal_dir):
    """Raise SealedDay when the seal in seal_dir is closed and the day is on or after its start.

    The seal is the one record of where the holdout begins (holdout.py). With no seal there is
    nothing to refuse; an unsealed seal refuses nothing; a seal that cannot be read refuses.
    """
    if not seal_dir:
        return
    from . import holdout as _holdout
    try:
        start = _holdout.sealed_boundary(seal_dir)
    except Exception as e:                       # noqa: BLE001 - an unreadable seal is not open
        raise SealedDay("the seal in %s cannot be read (%s); nothing was fetched" % (seal_dir, e))
    if not start or _holdout.is_unsealed(seal_dir):
        return
    if str(day) >= str(start):
        raise SealedDay("%s is on or after the sealed holdout start %s and the seal is closed: "
                        "not fetched, not written" % (day, start))


def merge_tape(path, fresh):
    """EA-32: the day's file on disk, with this pass's quotes added where the disk has none.

    A pass that asks only for the minutes the gate says are missing must not leave the day holding
    only those minutes. The rule is per symbol and minute: a minute already on disk is kept exactly as
    it is, and this pass's rows for that same minute are dropped (the disk copy was the one the gate
    passed); a minute the disk does not have is added whole. Nothing on disk is ever removed.
    Returns (merged, stats).
    """
    old = {}
    if os.path.exists(path):
        try:
            old = json.load(open(path))
        except Exception as e:                   # noqa: BLE001 - never write over what we cannot read
            raise TapeUnreadable("%s cannot be read (%s): it was not written over" % (path, e))
        if not isinstance(old, dict):
            raise TapeUnreadable("%s is not a tape object: it was not written over" % path)
    stats = {"minutes_on_disk": sum(len(v or {}) for v in old.values()),
             "minutes_added": 0, "minutes_already_on_disk": 0}
    merged = {sym: dict(mins or {}) for sym, mins in old.items()}
    for sym, mins in (fresh or {}).items():
        per = merged.setdefault(sym, {})
        for minute, rows in (mins or {}).items():
            if minute in per:
                stats["minutes_already_on_disk"] += 1
                continue
            per[minute] = rows
            stats["minutes_added"] += 1
    return merged, stats


def fetch_day(day, store, source, out, state, dry_run=False, log=print, batch="auto", pull=None,
              workers=8, mem_floor=MEM_FLOOR_BYTES, sleep=time.sleep, available=available_bytes,
              total=total_bytes, seal_dir=None):
    """Fetch one day's quotes for the minutes the pull plan names, and nothing else.

    pull: {symbol: {minute: role}} or {symbol: set(minute)}, from the coverage gate. When it is not
    given the gate's own entry requirement is computed here, which is the same function, so there is
    still one copy of the rules; the exit and cancel minutes only exist once the entry minutes are in
    the tape, so those come back as a pull list from a second gate run.

    seal_dir: B2 (§11.5) - the seal is the data root's, so the store's own seal is read on every call
    and a sealed day is refused by default, not only when a caller remembers to name the folder. A
    seal_dir that is not the store is read as well, never instead.
    """
    refuse_sealed(day, store)
    if seal_dir and os.path.abspath(seal_dir) != os.path.abspath(store):
        refuse_sealed(day, seal_dir)
    bars_path = os.path.join(store, "bars", "%s.json" % day)
    if not os.path.exists(bars_path):
        log("%s: no bars, skipped" % day)
        return None
    day_bars = bars_mod.normalise_day(json.load(open(bars_path)), day=day)
    splits = corporate.require(store, [day], what="the tape fetcher")
    given_list = pull is not None
    if pull is None:
        pull = plan_day(store, day, splits)
    # a pull list is authoritative: a symbol marked done may still have minutes the gate now asks
    # for, and the retry marker on a row means the last attempt came back empty
    done = set() if given_list else set((state.get(day) or {}).get("done") or [])
    tape, minutes_total, quotes_total, symbols_qualified = {}, 0, 0, 0
    t0 = time.time()

    plan, per_symbol = {}, {}
    for sym in sorted(day_bars):
        if sym == "QQQ" or sym in done:
            continue
        minutes = sorted(int(m) for m in (pull.get(sym) or ()))
        if not minutes:
            done.add(sym)
            continue
        symbols_qualified += 1
        minutes_total += len(minutes)
        per_symbol[sym] = set(minutes)
        for m in minutes:
            plan.setdefault(m, []).append(sym)

    # one request per MINUTE that has any qualifying symbol, carrying every symbol that qualifies
    # in it, instead of one request per symbol per contiguous run. The endpoint applies the limit
    # across symbols and returns a map, so this is fewer calls for the same minutes fetched.
    windows = sum(len(_windows(sorted(ms))) for ms in per_symbol.values())
    minutes_union = len(plan)
    # the cheaper plan wins: per-symbol contiguous runs when the runs are long, one request per
    # minute when many symbols share the same minutes. Neither is always better; the dry run
    # prints both so the choice is made on the day's own shape rather than on a guess.
    if batch == "auto":
        batch = minutes_union < windows
    calls_planned = minutes_union if batch else windows
    if dry_run:
        # L29: a dry run PLANS and reports. It must not mark anything done: `done | set(per_symbol)`
        # used to be written into tape-state.json, so every symbol the plan touched was recorded as
        # fetched, a real run afterwards skipped them all, and the day was recorded complete with zero
        # quotes in the tape. It must not touch the caller's state either - that dict is the run's.
        return {"day": day, "symbols": symbols_qualified, "minutes": minutes_total, "quotes": 0,
                "seconds": round(time.time() - t0, 2), "calls": 0,
                "calls_planned": calls_planned, "windows": windows,
                "minute_buckets": minutes_union, "plan": "minute" if batch else "window"}

    # the day is fetched by a pool, not one request at a time. The rate is still the account's, and it
    # is still enforced once, in the source's shared pace: N workers under one lock give N times one
    # worker's throughput, not N times the rate.
    jobs = []
    if batch:
        jobs = [("minute", m) for m in sorted(plan)]
    else:
        for sym, minutes in per_symbol.items():
            for a, b in _windows(sorted(minutes)):
                jobs.append(("window", (sym, a, b)))

    def _run(job):
        kind, key = job
        wait_for_memory(mem_floor, sleep=sleep, log=log, available=available, total=total)
        try:
            if kind == "minute":
                return job, source.quotes(plan[key], _iso(day, key), _iso(day, key, end=True)), None
            sym, a, b = key
            return job, source.quotes(sym, _iso(day, a), _iso(day, b, end=True)), None
        except Exception as e:                       # a failed window stays absent, never invented
            return job, None, e

    failed_symbols = set()      # a refused or broken window is not a fetched one, and not an empty one
    failed_reasons = {}         # symbol -> why its window was not answered (capped or refused)

    def _fail(syms, err):
        reason = REASON_CAPPED if isinstance(err, PageCapReached) else REASON_REFUSED
        for sym in syms:
            failed_reasons[sym] = reason

    def _merge(job, got, err):
        nonlocal quotes_total, done, failed_symbols
        kind, key = job
        if kind == "minute":
            minute = key
            syms = plan[minute]
            if err is not None:
                log("%s minute %d: %s -> %d symbols stay absent"
                    % (day, minute, type(err).__name__, len(syms)))
                failed_symbols |= set(syms)      # never counted as done: the next run asks again
                _fail(syms, err)
                return
            for sym, rows in (got or {}).items():
                for q in rows or []:
                    _add(tape, day, sym, q, per_symbol.get(sym) or set(), minute)
                    quotes_total += 1
            state[day] = {"done": sorted(set(state.get(day, {}).get("done") or []) | set(syms))}
            done |= set(syms)
        else:
            sym, a, b = key
            minutes = per_symbol[sym]
            if err is not None:
                log("%s %s: %s -> window %d-%d stays absent" % (day, sym, type(err).__name__, a, b))
                failed_symbols.add(sym)          # never counted as done: the next run asks again
                _fail([sym], err)
                return
            per = tape.setdefault(sym, {})
            for q in (got.get(sym) or []) if isinstance(got, dict) else got:
                _add(tape, day, sym, q, minutes, None)
                quotes_total += 1
            if not per:
                tape.pop(sym, None)
    if workers and int(workers) > 1 and len(jobs) > 1:
        with ThreadPoolExecutor(max_workers=int(workers)) as ex:
            futures = [ex.submit(_run, job) for job in jobs]
            # assemble each window as it lands instead of holding the whole day's payloads until the
            # last one returns: peak memory follows the workers, not the day
            for fut in as_completed(futures):
                job, got, err = fut.result()
                _merge(job, got, err)
    else:
        for job in jobs:
            _merge(*_run(job))

    done |= set(per_symbol)
    done -= failed_symbols
    elapsed = time.time() - t0
    # the tape lands first, atomically, and the state that calls it done is written only after it is
    # on disk: a crash between the two costs the day's fetch, never a state that skips a day whose
    # tape was never written
    merge_stats = None
    if tape:
        # EA-32: merged into the day's file, never written over it
        tape_path = os.path.join(out, "tape", "%s.json" % day)
        merged, merge_stats = merge_tape(tape_path, tape)
        _write_json_atomic(tape_path, merged)
    state[day] = {"done": sorted(done), "symbols": symbols_qualified,
                  "minutes": minutes_total, "quotes": quotes_total, "seconds": round(elapsed, 1)}
    _write_state(out, state)
    # what was asked for and came back empty: the coverage gate reads this and counts it apart from
    # what was never pulled, because a minute the feed has no quote in is not a minute nobody asked
    # a window that was refused or broke is not a minute the feed has no quote in, so it is not an
    # empty note either: only the symbols that were actually answered are counted here
    _note_empty(out, day, per_symbol, tape, failed=failed_reasons)
    return {"day": day, "symbols": symbols_qualified, "minutes": minutes_total,
            "quotes": quotes_total, "seconds": round(elapsed, 1),
            "calls": getattr(source, "calls", 0), "calls_planned": calls_planned,
            "windows": windows, "minute_buckets": minutes_union,
            "plan": "minute" if batch else "window",
            # how many symbols were refused or broken rather than answered: a day carrying refused > 0
            # will be asked for again, and without this its progress row looks like a clean slow day
            "refused": len(failed_symbols)}


def store_prior(store, day, sessions=20):
    """The prior sessions' bars, loaded once: {symbol: [(day, bars), ...]}."""
    days_path = os.path.join(store, "days.json")
    if not os.path.exists(days_path):
        return {}
    days = json.load(open(days_path))
    i = days.index(day) if day in days else len(days)
    out = {}
    for d in days[max(0, i - sessions):i]:
        p = os.path.join(store, "bars", "%s.json" % d)
        if not os.path.exists(p):
            continue
        for sym, rows in bars_mod.normalise_day(json.load(open(p)), day=d).items():
            out.setdefault(sym, []).append((d, rows))
    return out


def store_hist(store, day, sym, sessions=20):
    days_path = os.path.join(store, "days.json")
    if not os.path.exists(days_path):
        return []
    days = json.load(open(days_path))
    i = days.index(day) if day in days else len(days)
    out = []
    for d in days[max(0, i - sessions):i]:
        p = os.path.join(store, "bars", "%s.json" % d)
        if os.path.exists(p):
            rows = json.load(open(p)).get(sym)
            if rows:
                out.append((d, rows))
    return out


def _upgrade_note(doc):
    """A note in the version-2 shape, carrying a pre-fix one over without losing a row.

    A pre-fix note is `{symbol: {minute: attempts}}` and says nothing about why the minute was
    empty: it was written by a fetcher that called a page-capped window an empty answer. Its rows
    are kept, with `reason: null`, so the gate can tell them from a real empty answer and ask for
    those minutes again. Nothing is deleted: the old note is evidence of what the old path did.
    """
    if not isinstance(doc, dict):
        return {"version": EMPTY_NOTE_VERSION, "empty": {}, "failed": {}}
    if "empty" in doc or "failed" in doc:
        out = {"version": int(doc.get("version") or EMPTY_NOTE_VERSION),
               "empty": doc.get("empty") or {}, "failed": doc.get("failed") or {}}
        for key in ("migrated_from",):
            if doc.get(key):
                out[key] = doc[key]
        return out
    empty = {}
    for sym, per in doc.items():
        for m, n in (per or {}).items():
            empty.setdefault(sym, {})[str(m)] = {"attempts": int(n or 0), "reason": None}
    return {"version": EMPTY_NOTE_VERSION, "empty": empty, "failed": {},
            "migrated_from": "pre-fix note: attempts only, the reason was never recorded"}


def _note_empty(out, day, per_symbol, tape, failed=None):
    """Record every requested minute the tape holds no quote in, with its attempt count and why.

    `empty` is a window that was answered and had no rows there. `failed` is a window that was
    refused or stopped at the page cap: never answered, so never an empty minute. The gate reads
    the difference and keeps asking for the second kind.
    """
    path = os.path.join(out, "tape-empty", "%s.json" % day)
    cur = json.load(open(path)) if os.path.exists(path) else {}
    doc = _upgrade_note(cur)
    failed = failed or {}
    changed = False
    for sym, minutes in per_symbol.items():
        have = tape.get(sym) or {}
        why = failed.get(sym)
        for m in minutes:
            if have.get(str(m)) or have.get(m):
                continue
            if why in (REASON_CAPPED, REASON_REFUSED):
                per = doc["failed"].setdefault(sym, {})
                reason = why
            else:
                per = doc["empty"].setdefault(sym, {})
                reason = REASON_NO_ROWS
            prev = per.get(str(int(m))) or {}
            per[str(int(m))] = {"attempts": int(prev.get("attempts") or 0) + 1, "reason": reason}
            changed = True
    if changed or doc != cur:
        _write_json_atomic(path, doc)


def _load_pull_list(path):
    """The gate's pull list, as {day: {symbol: set(minute)}}. One JSON row per line."""
    out = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            out.setdefault(str(row["day"]), {}).setdefault(row["symbol"], set()).add(int(row["minute"]))
    return out


def _write_state(out, state):
    """Write the day state. ONE PROCESS PER --out, ALWAYS.

    The whole state dict is rewritten each time, so two processes sharing an `--out` would overwrite
    each other's days and one of them would silently drop the other's work. That is why the pull runs as
    a single process with `--workers 8` and is never sharded by `--out`: the pool is how the pull gets
    its parallelism, and the state file is why it cannot also be split into processes. `clear_stale_tmp`
    assumes the same thing - it deletes every `.tmp` in the output, which is only safe when no other
    process is mid-write.
    """
    _write_json_atomic(os.path.join(out, "tape-state.json"), state, indent=1)


def _log_line(out, text):
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "tape-progress.log"), "a") as f:
        f.write(text + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--day", default=None)
    ap.add_argument("--days", nargs="*", default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="one day, counts only, no writes")
    ap.add_argument("--feed", default="sip")
    ap.add_argument("--calls-per-minute", type=int, default=0,
                    help="cap in calls a minute. 0 (the default) takes the account's own "
                         "X-RateLimit-Limit from the first response and paces at that, falling back to "
                         "240 a minute until a header is seen")
    ap.add_argument("--no-batch", action="store_true",
                    help="force one request per symbol per contiguous run")
    ap.add_argument("--batch", action="store_true",
                    help="force one request per minute; default picks the cheaper of the two")
    ap.add_argument("--workers", type=int, default=8,
                    help="parallel requests. The rate limit is still one shared pace across them, so "
                         "this raises throughput and not the rate")
    ap.add_argument("--mem-floor-gib", type=float, default=MEM_FLOOR_BYTES / 2.0 ** 30,
                    help="pause fetching while available memory is under this, and resume above it")
    ap.add_argument("--pull-list", default=None,
                    help="the coverage gate's pull list (JSONL): fetch exactly the minutes it names. "
                         "Without it the fetcher asks the gate for the entry minutes only, and the "
                         "exit and cancel minutes come from a second gate run")
    ap.add_argument("--seal-dir", default=None,
                    help="a further folder holding a HOLDOUT-SEAL.json to honour. The seal in force is "
                         "the data root's, <--store>/HOLDOUT-SEAL.json, and it is always read: while "
                         "it is closed, a day on or after its holdout start is refused - not fetched, "
                         "not written. This adds a second seal to refuse on; it never replaces the "
                         "store's")
    a = ap.parse_args(argv)
    # B2 (§11.5): one seal, at the data root, read by default. fetch_day reads the store's seal on
    # every call; --seal-dir only adds another.
    seal_dir = a.seal_dir
    sealed_refused = []

    # the splits check comes before the credentials: it is the cheaper refusal, and a tape built
    # on an unadjusted baseline is wrong even if every quote came back
    days_all = json.load(open(os.path.join(a.store, "days.json")))
    corporate.require(a.store, days_all, what="the tape fetcher")

    key = os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_KEY_ID")
    secret = os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        print("set APCA_API_KEY_ID and APCA_API_SECRET_KEY (paper keys read SIP: the subscription "
              "is tied to the owner)")
        return 2
    for gone in clear_stale_tmp(a.out):
        print("removed an interrupted write: %s" % gone)
    state_path = os.path.join(a.out, "tape-state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}
    source = AlpacaQuotes(key, secret, feed=a.feed, calls_per_minute=a.calls_per_minute,
                          log=lambda s: _log_line(a.out, s))
    if a.day:
        days = [a.day]
    elif a.days:
        days = a.days
    elif a.all:
        days = json.load(open(os.path.join(a.store, "days.json")))
    else:
        ap.error("--day, --days or --all")
    pull = _load_pull_list(a.pull_list) if a.pull_list else {}
    rows = []
    for day in days:
        mode = "window" if a.no_batch else (True if a.batch else "auto")
        def _both(text):
            # the per-window "stays absent" lines belong in the log, not only on a terminal nobody is
            # watching at hour six
            print(text)
            _log_line(a.out, text)

        try:
            r = fetch_day(day, a.store, source, a.out, state, dry_run=a.dry_run, batch=mode,
                          pull=pull.get(str(day)) if pull else None,
                          workers=a.workers, mem_floor=int(a.mem_floor_gib * 2.0 ** 30), log=_both,
                          seal_dir=seal_dir)
        except SealedDay as e:
            sealed_refused.append(day)
            _both("%s REFUSED: %s" % (day, e))
            continue
        except Exception as e:
            # one bad day must not end a nine-hour pull: the day is left not-done, which is what makes
            # the next run ask for it again, and the loop carries on. Nobody is awake at hour nine.
            msg = "%s: %s: %s -> the day stays not-done and the next run asks for it again" % (
                day, type(e).__name__, e)
            print(msg)
            _log_line(a.out, msg)
            continue
        if r:
            rows.append(r)
            print(json.dumps(r))
            _log_line(a.out, json.dumps(r))
    if rows and not a.dry_run:
        total = "%d days fetched, %d symbols refused (a refused symbol is asked for again on the next run)" % (
            len(rows), sum(int(r.get("refused") or 0) for r in rows))
        print(total)
        _log_line(a.out, total)
    if a.dry_run and rows:
        r = rows[0]
        print("\none day: %d symbols qualified, %d minutes, %d quotes, %.2fs. "
              "API calls: %d planned by the cheaper plan (%s), %d minute-buckets, %d per-symbol "
              "windows, %d made. "
              "Extrapolate the full pass from those before starting it."
              % (r["symbols"], r["minutes"], r["quotes"], r["seconds"],
                 r.get("calls_planned") or 0, r.get("plan"),
                 r.get("minute_buckets") or 0, r.get("windows") or 0, r["calls"]))
    if sealed_refused:
        print("%d day(s) refused inside the sealed holdout; nothing was written for them"
              % len(sealed_refused))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
