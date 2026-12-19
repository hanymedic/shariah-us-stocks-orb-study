#!/usr/bin/env python3
"""The five-year SIP pull.

Fetches one-minute bars for the 190-name pool (plus QQQ) session by session and
writes one file per session under the history directory. Resumable: a session
already recorded as ok is skipped, so a crash or a restart continues where it
stopped.

It only fetches. It computes no signal, no baseline and no ranking: the forward
walk in monday/history.py is what reads these files, and its GuardedHistory is
what enforces that no value at minute t comes from data after t.

It does not fetch the sealed holdout. The replay's seal records where the holdout
begins, and while the seal says the holdout is still closed, a session on or after
that day is skipped with a message and the run exits non-zero. The five years this
fetches run past the boundary, and the store's state lines were written before
A2B-45, so nothing in them proves a day was pulled at this width: a pull that did
not read the seal would fetch every sealed day again and write over its file.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import time
import datetime as dt

APP_DIR = os.environ.get("APP_DIR", "/opt/paper-trading")
PT_HOME = os.environ.get("PT_HOME", "/var/lib/paper-trading/current")
LIB_DIR = os.environ.get("PT_LIB", "/usr/local/lib/paper-trading")
HIST_DIR = os.environ.get("PT_HISTORY", "/var/lib/paper-trading/history")

SEAL_NAME = "HOLDOUT-SEAL.json"

sys.path.insert(0, APP_DIR)
sys.path.insert(0, LIB_DIR)

from monday.accounts import AlpacaClient              # noqa: E402
from monday.marketdata import fetch_bars, parse_iso   # noqa: E402
from trading_days import sessions as trading_sessions  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                                     # pragma: no cover
    ET = dt.timezone(dt.timedelta(hours=-5))


def log(msg):
    print("%s %s" % (dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), msg), flush=True)


def load_creds():
    for name in ("creds_data.json", "creds_a.json"):
        path = os.path.join(PT_HOME, name)
        if os.path.exists(path):
            with open(path) as fh:
                d = json.load(fh)
            key = d.get("key_id") or d.get("username")
            secret = d.get("secret") or d.get("password")
            if not key or not secret:
                continue
            if "PLACEHOLDER" in str(key).upper() or "PLACEHOLDER" in str(secret).upper():
                log("%s holds a placeholder, skipping it" % name)
                continue
            return AlpacaClient(key, secret), name
    raise SystemExit("no usable credentials in %s (placeholders do not count)" % PT_HOME)


def pool_symbols(pool_csv, benchmark="QQQ"):
    syms = []
    with open(pool_csv, newline="") as fh:
        for row in csv.DictReader(fh):
            t = (row.get("ticker") or row.get("symbol") or "").strip().upper()
            if t and t not in syms:
                syms.append(t)
    if benchmark and benchmark not in syms:
        syms.append(benchmark)
    return syms


def session_bars(bars, day):
    """Keep only 09:30:00 <= ET < 16:00:00 on that date."""
    d = dt.date.fromisoformat(day)
    out = {}
    for sym, rows in bars.items():
        keep = []
        for b in rows or []:
            try:
                t = parse_iso(b["t"]).astimezone(ET)
            except Exception:
                continue
            if t.date() != d:
                continue
            if (t.hour, t.minute) < (9, 30) or t.hour >= 16:
                continue
            keep.append(b)
        if keep:
            out[sym] = keep
    return out


def universe_id(symbols):
    """A stable id for the exact symbol set a run asks for.

    A2B-45: completion has to be a fact about what was pulled, so the record has to name the set it
    was pulled for. Sorted, so the order of the pool file cannot make one universe look like two.
    """
    return hashlib.sha256(",".join(sorted(symbols)).encode()).hexdigest()[:16]


def _fields(line):
    """The key=value pairs on a state line, after its date, status and timestamp."""
    out = {}
    for part in line.split("\t")[3:]:
        if "=" in part:
            k, _, v = part.partition("=")
            out[k.strip()] = v.strip()
    return out


def read_state(path):
    """date -> every ok record written for that date.

    A2B-45: this used to be `date -> the line`, so the date alone decided completion. A run that
    pulled three symbols for a smoke test marked the day done, and every later run over the pool
    skipped it: 270 days were recorded as complete that had never been pulled at that width, and 887
    days of the store had to be replaced. A date can now hold several records, because the same day
    can be pulled for more than one universe, and what a record proves is decided by `covers`.
    """
    done = {}
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                line = line.rstrip("\n")
                parts = line.split("\t")
                if len(parts) >= 2 and parts[1] == "ok":
                    done.setdefault(parts[0], []).append(_fields(line))
    return done


def covers(records, universe, n_symbols):
    """Does one of this date's ok records prove the date was pulled for this universe, this wide?

    A record proves it only when it names the same universe and says it asked for at least as many
    symbols as this run needs. A record with no universe - every line written before A2B-45 - proves
    nothing: it is exactly the line the thin store was built on, and the date is fetched again.
    """
    for rec in records or ():
        if rec.get("universe") != universe:
            continue
        try:
            requested = int(rec.get("requested") or 0)
        except ValueError:
            continue
        if requested >= n_symbols:
            return True
    return False


class SealUnreadable(RuntimeError):
    """The seal is there and cannot say where the holdout begins."""


def seal_path():
    """The holdout seal. B2 (SPEC §11.5): it is one file at the data root, the history directory the
    replay reads as --store, and the same file the replay and its fetcher read whatever --out they
    write to. The seal used to sit in the replay's output directory; a box that has not moved it yet
    still has it there, so that old place is read when the data root has none - a pull must never
    fetch sealed days because the seal moved. PT_HISTORY and PT_REPLAY override the box's
    directories, for a fixture store."""
    root = os.path.join(os.environ.get("PT_HISTORY", "/var/lib/paper-trading/history"), SEAL_NAME)
    if os.path.exists(root):
        return root
    return os.path.join(os.environ.get("PT_REPLAY", "/var/lib/paper-trading/replay"), SEAL_NAME)


def read_seal(path):
    """(holdout_start, unsealed) from the seal, or None when there is no seal file.

    monday/replay/holdout.py writes this file and is the one record of where the holdout begins, so
    the boundary is read from it and not from an argument here. A seal that exists and cannot answer
    is not an open one: it is raised, because guessing either way either overwrites the holdout or
    withholds the development years.
    """
    if not os.path.exists(path):
        return None
    try:
        doc = json.load(open(path))
    except Exception as exc:                      # noqa: BLE001 - an unreadable seal is not an absent one
        raise SealUnreadable("the seal at %s cannot be read (%s)" % (path, exc))
    if not isinstance(doc, dict):
        raise SealUnreadable("the seal at %s is not a JSON object" % path)
    if doc.get("unsealed"):
        return doc.get("holdout_start"), True
    start = doc.get("holdout_start")
    if not start:
        raise SealUnreadable("the seal at %s records no holdout_start, so it cannot say where the "
                             "holdout begins" % path)
    try:
        return dt.date.fromisoformat(str(start)), False
    except ValueError:
        raise SealUnreadable("the seal at %s records holdout_start=%r, which is not a date"
                             % (path, start))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--from", dest="start", default=os.environ.get("PULL_START", "2021-12-13"))
    ap.add_argument("--to", dest="end", default=None)
    ap.add_argument("--date", default=None, help="fetch exactly one session")
    ap.add_argument("--limit", type=int, default=0, help="stop after N new sessions")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--feed", default=os.environ.get("ALPACA_DATA_FEED", "sip"))
    ap.add_argument("--pool", default=os.path.join(APP_DIR, "universe", "universe_v02_pool-190.csv"))
    ap.add_argument("--out", default=os.path.join(HIST_DIR, "bars"))
    ap.add_argument("--state", default=os.path.join(HIST_DIR, "state.tsv"))
    ap.add_argument("--symbols", default=None, help="comma list, for a smoke test")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(os.path.dirname(args.state), exist_ok=True)

    if args.end is None:
        today = dt.datetime.now(ET).date().isoformat()
        args.end = trading_sessions(dt.date(2024, 1, 1), dt.date.fromisoformat(today))[-1].isoformat()

    if args.date:
        days = [dt.date.fromisoformat(args.date)]
    else:
        days = trading_sessions(dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end))

    # The sealed holdout, before anything is fetched. `covers` proves nothing for this store - every
    # one of its state lines was written before A2B-45, so no line names a universe - which is what
    # makes a plain pull over the five years fetch the sealed days again and write over their files.
    try:
        seal = read_seal(seal_path())
    except SealUnreadable as exc:
        log("REFUSED: %s. Nothing was fetched and nothing was written." % exc)
        return 1
    refused = []
    if seal is not None:
        holdout_start, unsealed = seal
        if unsealed:
            log("holdout: the seal at %s records the holdout as unsealed; no date is refused"
                % seal_path())
        else:
            refused = [d for d in days if d >= holdout_start]
            days = [d for d in days if d < holdout_start]
            log("holdout: the seal at %s is closed at %s; %d of %d requested date(s) are on or after "
                "it and will not be fetched" % (seal_path(), holdout_start, len(refused),
                                                len(refused) + len(days)))
            for d in refused:
                log("%s REFUSED: on or after the sealed holdout start %s (the seal records "
                    "unsealed=false). Not fetched, not written." % (d.isoformat(), holdout_start))
            if not days:
                log("nothing to do: every requested date is inside the sealed holdout")
                return 1

    # A2B-45: the universe is read before the plan, because the plan is a statement about it. This
    # used to come after the "nothing to do" return, so the run never had to say what it was for.
    symbols = args.symbols.split(",") if args.symbols else pool_symbols(args.pool)
    symbols = [s.strip().upper() for s in symbols if s.strip()]
    universe = universe_id(symbols)
    log("symbols: %d (pool + QQQ), universe %s" % (len(symbols), universe))

    done = read_state(args.state)
    covered = [d for d in days if covers(done.get(d.isoformat()), universe, len(symbols))]
    pending = [d for d in days if not covers(done.get(d.isoformat()), universe, len(symbols))]
    log("plan: %s..%s %d sessions, %d already complete for this universe, %d to fetch"
        % (days[0], days[-1], len(days), len(covered), len(pending)))
    # A day with an ok line that does not cover this universe is either an older format or a
    # narrower pull. It is fetched again, and the log says how many, so a re-pull is never silent.
    stale = [d for d in pending if done.get(d.isoformat())]
    if stale:
        log("%d date(s) have an ok line that does not cover this universe (older format or a narrower "
            "pull); fetching them again: %s%s"
            % (len(stale), ", ".join(d.isoformat() for d in stale[:5]),
               "" if len(stale) <= 5 else ", ..."))

    if args.dry_run:
        for d in pending[:5]:
            print("would fetch", d.isoformat())
        if len(pending) > 5:
            print("... and %d more" % (len(pending) - 5))
        return 1 if refused else 0
    if not pending:
        log("nothing to do")
        return 1 if refused else 0
    client, creds_name = load_creds()
    log("credentials: %s, feed=%s" % (creds_name, args.feed))

    fetched = 0
    for day in pending:
        d = day.isoformat()
        started = time.time()
        start_iso = "%sT12:00:00Z" % d
        end_iso = "%sT22:00:00Z" % d
        try:
            raw = fetch_bars(client, symbols, start_iso, end_iso, feed=args.feed)
        except Exception as exc:                      # noqa: BLE001
            log("%s FAILED %s" % (d, exc))
            with open(args.state, "a") as fh:
                fh.write("%s\tfailed\t%s\t%s\n" % (d, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), exc))
            return 1
        if not raw:
            log("%s FAILED: the API returned no bars at all (creds/feed/entitlement). Not recording it as done." % d)
            with open(args.state, "a") as fh:
                fh.write("%s\tfailed\t%s\tno_bars_returned\n"
                         % (d, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            return 1
        bars = session_bars(raw, d)
        total = sum(len(v) for v in bars.values())
        if total == 0:
            log("%s FAILED: bars came back but none inside the session window. Not recording it as done." % d)
            with open(args.state, "a") as fh:
                fh.write("%s\tfailed\t%s\tno_session_bars\n"
                         % (d, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            return 1
        path = os.path.join(args.out, "%s.json" % d)
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(bars, fh, separators=(",", ":"))
        os.replace(tmp, path)
        took = round(time.time() - started, 1)
        with open(args.state, "a") as fh:
            # A2B-45: what was pulled, so the next run can tell whether it covers the same ground.
            # `symbols` is how many came back with bars; `requested` is how many were asked for, and
            # that is the count completion is judged on - a name with no bars on a real day must not
            # make the date permanently incomplete.
            fh.write("%s\tok\t%s\tuniverse=%s\trequested=%d\tsymbols=%d\tbars=%d\t%s\n"
                     % (d, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        universe, len(symbols), len(bars), total, "%ss" % took))
        log("%s ok symbols=%d bars=%d %ss" % (d, len(bars), total, took))
        fetched += 1
        if args.limit and fetched >= args.limit:
            log("stopping after %d new sessions (--limit)" % fetched)
            break
    if refused:
        log("%d requested date(s) were refused as sealed; the rest of the run is unaffected"
            % len(refused))
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
