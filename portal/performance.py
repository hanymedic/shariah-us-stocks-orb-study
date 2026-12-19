"""The performance view: what the account and each book made or lost over a range of dates.

Two sources, and the page always says which one it is reading:

  live    the session directories under --sessions. One portal_live.json per session, which is what
          the engine already writes; the day's figure is the number that session published.
  replay  <replay-dir>/index.json, the neutral daily grid the replay writes beside report.md. Its
          shape is docs/replay-index.md. It is a data file, never the human-readable report.

The page does no arithmetic over time. Range totals, running totals, the drawdown and the
comparison bands are computed here, from published per-day numbers, and every figure keeps the
name of the field it came from. A subject with no row on a day is missing on that day, never zero.

What this file refuses to do, because a plausible number is worse than a missing one:

  * rank books by total profit without saying how much of the gap could be chance. The comparison
    carries the standard error of the mean daily result, its t-statistic, and a 95% band on the
    total, and rows whose bands overlap are marked as not separated.
  * treat a day with bad data as if its number were earned. A session whose data quality is not
    published is marked unknown, not clean.
  * assume a starting capital. A percentage needs a published base; without one the cell says so.
"""
import os
import threading

from datetime import date, timedelta

from portal_model import (ET, Widget, _num, clock_label, day_label, parse_when)

# The replay index this page reads. Anything else is refused by name rather than half-read.
INDEX_SCHEMA = "paperdesk.replay-index/1"

# The eight books the comparison is about, V0 first because it is the baseline the rest are
# measured against. A source that publishes a different set is drawn as it publishes it.
BOOK_ORDER = ["V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b"]


def stamp(v):
    """A seal date in the shape the page prints it: `2026-12-01 14:02`, no T, no trailing Z.

    The header and the refusal have to agree about the shape of the same instant, or a reader
    sees two different clocks on one page and cannot tell whether they are two facts.
    """
    if not v:
        return ""
    return str(v).replace("T", " ").replace("Z", "")[:16]


def is_day(v):
    return isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-"


def sessions_root(home, sessions=None):
    """Where the session directories live. --home may be one session inside that root."""
    if sessions:
        return os.path.abspath(sessions)
    home = os.path.abspath(home or ".")
    base = os.path.basename(home.rstrip(os.sep))
    if is_day(base):
        return os.path.dirname(home.rstrip(os.sep)) or home
    return home


def replay_dir_for(home, sessions=None, replay_dir=None):
    if replay_dir:
        return os.path.abspath(replay_dir)
    root = sessions_root(home, sessions)
    return os.path.join(os.path.dirname(root.rstrip(os.sep)) or root, "replay")


def _session_paths(root):
    """The root itself when it holds a payload, plus every child directory that does."""
    out = []
    if os.path.isfile(os.path.join(root, "portal_live.json")):
        out.append(root)
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    for name in names:
        d = os.path.join(root, name)
        if os.path.isdir(d) and os.path.isfile(os.path.join(d, "portal_live.json")):
            out.append(d)
    return out


# ------------------------------------------------------------------ live sessions
def _row(kind, label, pnl=None, basis=None, trades=None, wins=None, r_total=None,
         risk_sum=None, equity=None, start_equity=None, extra=None):
    return {"kind": kind, "label": label, "pnl": pnl, "pnl_basis": basis,
            "trades": trades, "wins": wins, "r_total": r_total, "risk_sum": risk_sum,
            "equity": equity, "start_equity": start_equity, "extra": extra or {}}


def _count(v):
    if isinstance(v, list):
        return len(v)
    return _num(v)



def _costs_dict(costs):
    """A costs figure published as a number is the total and nothing else."""
    if isinstance(costs, dict):
        return costs
    if isinstance(costs, (int, float)) and not isinstance(costs, bool) and costs:
        return {"total": costs}
    return {}


def _account_row(acct, label):
    acct = acct if isinstance(acct, dict) else {}
    costs = _costs_dict(acct.get("costs"))
    net = _num(costs.get("net_realized"))
    gross = _num(costs.get("gross_realized"))
    if gross is None:
        gross = _num(acct.get("realized"))
    pnl = net if net is not None else gross
    basis = ("net of costs" if net is not None
             else "gross - this payload publishes no per-account costs" if gross is not None
             else None)
    return _row("account", label, pnl=pnl, basis=basis, trades=_count(acct.get("trades")),
                wins=_num(acct.get("wins")), r_total=_num(acct.get("r_total")),
                risk_sum=_num(acct.get("risk_sum")), equity=_num(acct.get("equity")),
                start_equity=_num(acct.get("start_equity")))


def _flat_account_row(payload, label):
    costs = _costs_dict(payload.get("costs"))
    net = _num(costs.get("net_realized"))
    gross = _num(costs.get("gross_realized"))
    if gross is None:
        gross = _num(payload.get("realized"))
    pnl = net if net is not None else gross
    basis = ("net of costs" if net is not None
             else "gross - costs not published" if gross is not None else None)
    return _row("account", label, pnl=pnl, basis=basis, trades=_count(payload.get("trades")),
                wins=_num(payload.get("wins")), r_total=_num(payload.get("r_total")),
                risk_sum=_num(payload.get("risk_sum")), equity=_num(payload.get("equity")),
                start_equity=_num(payload.get("start_equity")))


def _book_row(book, label):
    b = book if isinstance(book, dict) else {}
    trades = _count(b.get("trades"))
    if trades is None:
        trades = _num(b.get("exits"))  # closed round trips, when nothing else says
    return _row("book", label, pnl=_num(b.get("realized")), basis="realised in this session",
                trades=trades, wins=_num(b.get("wins")), r_total=_num(b.get("r_total")),
                risk_sum=_num(b.get("risk_sum")), equity=_num(b.get("equity")),
                start_equity=_num(b.get("start_equity")),
                extra={"entries": _num(b.get("entries")), "exits": _num(b.get("exits"))})


def _quality_state(q):
    """Bad only on evidence. Clean only when every fact the strip draws was published and good."""
    if not q:
        return "unknown"
    if q.get("chain_ok") is False or (q.get("minutes_untrusted") or 0) > 0:
        return "bad"
    if q.get("p95_ms") is not None and q.get("chain_ok") is True and q.get("feed"):
        return "clean"
    return "unknown"


def _quality(payload):
    """The data facts a session published, for the strip under the tables."""
    sysd = payload.get("system") or {}
    lat = sysd.get("latency") or {}
    src = payload.get("data_source_info") or {}
    chain = payload.get("chain") or {}
    per = lat.get("per_minute") or {}
    p95 = None
    if isinstance(per, dict) and per:
        vals = [_num((v or {}).get("p95")) for v in per.values()]
        vals = [v for v in vals if v is not None]
        if vals:
            p95 = max(vals)
    elif _num((lat.get("overall") or {}).get("p95")) is not None:
        p95 = _num((lat.get("overall") or {}).get("p95"))
    untrusted = sysd.get("minutes_untrusted")
    if untrusted is None:
        untrusted = lat.get("minutes_untrusted")
    if untrusted is None and isinstance(per, dict):
        # A minute the engine flagged as over its warn threshold is a minute it did not trust.
        warn = _num(lat.get("warn_ms"))
        if warn is not None:
            untrusted = len([1 for v in per.values()
                             if _num((v or {}).get("p95")) is not None
                             and _num((v or {}).get("p95")) > warn])
    return {
        "p95_ms": p95,
        "warn_ms": _num(lat.get("warn_ms")),
        "minutes_untrusted": untrusted,
        "minutes_over_warn": (len(lat.get("minutes_over_warn") or [])
                              if lat.get("minutes_over_warn") is not None else None),
        "feed": payload.get("data_source") or (payload.get("heartbeat") or {}).get("feed")
                or src.get("feed"),
        "chain_ok": (chain.get("verified") if chain.get("verified") is not None
                     else (payload.get("heartbeat") or {}).get("chain_ok")),
        "entry_window": lat.get("entry_window") or sysd.get("latency_window"),
    }


def _near_miss(payload):
    nm = payload.get("near_miss")
    if not isinstance(nm, dict):
        return None
    return {
        "six_of_seven": _num(nm.get("six_of_seven")),
        "by_condition": nm.get("by_condition") or {},
        "top": nm.get("top") or [],
        "names_scored": _num(nm.get("names_scored")),
        "minutes": _num(nm.get("minutes")),
    }


def live_days(root, home=None):
    """One row per session directory: the day, and every subject that session published.

    PS1: `home` (PT_HOME, the session the engine is writing) is read as well as the archived days under
    `root`, so the view shows the current session before the first archive exists. A day present in
    both is shown once, from the record with the later asof (the archive on a tie)."""
    days = []
    paths = _session_paths(root)
    if home:
        home = os.path.abspath(home)
        if home not in paths and os.path.isfile(os.path.join(home, "portal_live.json")):
            paths.append(home)
    for path in paths:
        payload = None
        try:
            import json
            with open(os.path.join(path, "portal_live.json")) as f:
                payload = json.load(f)
        except Exception:
            payload = None
        if not isinstance(payload, dict) or not payload:
            continue
        when = parse_when(payload.get("session_date")) or parse_when(payload.get("asof"))
        if when is None:
            continue
        subs = {}
        accounts = payload.get("accounts") or {}
        if accounts:
            for name in sorted(accounts):
                subs[name] = _account_row(accounts[name], name)
            if len(accounts) > 1:
                subs["ALL"] = _sum_rows([subs[n] for n in sorted(accounts)], "both accounts")
        else:
            subs["ACCOUNT"] = _flat_account_row(payload, "Account")
        for name, book in sorted((payload.get("books") or {}).items()):
            subs[name] = _book_row(book, name)
        positions = payload.get("positions")
        if positions is None:
            positions = []
            for a in accounts.values():
                positions = positions + ((a or {}).get("positions") or [])
        days.append({
            "day": when.strftime("%Y-%m-%d"),
            "path": path,
            "asof": when.isoformat(),
            "asof_label": clock_label(when),
            "market": payload.get("market"),
            "flat": len(positions) == 0,
            "subjects": subs,
            "quality": _quality(payload),
            "near_miss": _near_miss(payload),
            "source": "live",
            "_when": parse_when(payload.get("asof")) or when,
        })
    by_day = {}
    for d in days:
        kept = by_day.get(d["day"])
        try:
            later = kept is None or d["_when"] > kept["_when"]
        except TypeError:                 # one stamp with a zone and one without: keep the first
            later = False
        if later:
            by_day[d["day"]] = d
    days = [by_day[k] for k in sorted(by_day)]
    for d in days:
        d.pop("_when", None)
    return days


def _sum_rows(rows, label):
    """Several subjects added together. Every term must be published on the day or the sum is not."""
    def total(key):
        vals = [r.get(key) for r in rows]
        return round(sum(vals), 2) if vals and all(v is not None for v in vals) else None
    bases = [r.get("pnl_basis") for r in rows if r.get("pnl_basis")]
    return _row("account", label, pnl=total("pnl"),
                basis=bases[0] if len(set(bases)) == 1 else "mixed basis",
                trades=total("trades"), wins=total("wins"), r_total=total("r_total"),
                risk_sum=total("risk_sum"), equity=total("equity"),
                start_equity=total("start_equity"))


# ------------------------------------------------------------------ replay index
_CACHE = {}          # index path -> (size, mtime_ns, doc, error)
_CACHE_LOCK = threading.Lock()


def replay_index(replay_dir):
    """The neutral daily grid the replay writes. Returns (index, path, error).

    Cached on the file's path, size and modification time. A five-year index is a few megabytes of
    JSON and the page asks for one per settled scrub position; parsing it each time would cost
    hundreds of milliseconds and, on a fast drag, every one of the server's four build slots. The
    returned document is shared between callers and must be treated as read-only.
    """
    import json
    path = os.path.join(replay_dir, "index.json")
    try:
        st = os.stat(path)
    except OSError:
        return None, path, "no index.json"
    stamp = (st.st_size, st.st_mtime_ns)
    with _CACHE_LOCK:
        hit = _CACHE.get(path)
    if hit is not None and hit[0] == stamp:
        return hit[1], path, hit[2]
    doc, err = None, None
    try:
        with open(path) as f:
            doc = json.load(f)
    except Exception as exc:
        doc, err = None, "index.json is not readable JSON (%s)" % type(exc).__name__
    if err is None and not isinstance(doc, dict):
        doc, err = None, "index.json is not a JSON object"
    if err is None and doc.get("schema") != INDEX_SCHEMA:
        err = ("index.json declares schema %r; this page reads %r"
               % (doc.get("schema"), INDEX_SCHEMA))
        doc = None
    with _CACHE_LOCK:
        if len(_CACHE) > 4:                    # one live path plus a few old ones is plenty
            _CACHE.clear()
        _CACHE[path] = (stamp, doc, err)
    return doc, path, err


SEAL_NAME = "HOLDOUT-SEAL.json"     # monday/replay/holdout.py writes this beside index.json


def seal_dir(replay_dir):
    """Where the seal in force is read from.

    SEAL-ROOT (SPEC v11 §11.5, §0.F): the replay keeps one seal at the data root,
    `<store>/HOLDOUT-SEAL.json` (B2), and refuses a different one in its --out folder. The page used
    to read it only beside index.json, so once the seal was moved to the data root, as the deploy
    says, the page found none. PORTAL_SEAL_DIR names the data root (the unit sets it to the
    history store); when it is set, that is the only place read, because a copy left in the replay
    folder is not the seal in force. Unset, the page reads beside index.json as before.
    """
    env = os.environ.get("PORTAL_SEAL_DIR")
    return env or replay_dir


def seal_file(replay_dir):
    """The original seal, read from the data root (PORTAL_SEAL_DIR) or beside index.json.

    Returns (doc, path, error). This is the copy everything else is derived from: `meta.seal` in
    the index is taken from it at run time. Re-sealing after the index was written, with a new
    boundary or a corrected rules hash, leaves both copies inside the index agreeing with each other
    and both stale, so the page reads the file itself and refuses when the three disagree.
    """
    import json
    path = os.path.join(seal_dir(replay_dir) or "", SEAL_NAME)
    if not os.path.isfile(path):
        return None, path, "no %s" % SEAL_NAME
    try:
        with open(path) as f:
            doc = json.load(f)
    except Exception as exc:
        return None, path, "%s is not readable JSON (%s)" % (SEAL_NAME, type(exc).__name__)
    if not isinstance(doc, dict):
        return None, path, "%s is not a JSON object" % SEAL_NAME
    return doc, path, None


def holdout_of(index, replay_dir=None, allow_file_only=False):
    """The holdout boundary and its seal, read from the index and checked against the seal file.

    One schema (audit external-audit-code-2ba8799 row 1, fixed 16 December 2026): the top-level
    `holdout` block is the index's holdout, the one `monday/replay/index.py` writes and
    docs/RULE-holdout.md describes:

      * `{"holdout": {"start": "2025-12-01", "end": ..., "rules_final": false, ...}}`, with the rules
        hash at the top level as `rules_sha256`, and the flat `{"holdout_start": ..., "rules_final":
        ...}` the replay's CLI already speaks;
      * `meta.seal`, the replay's own seal block `{"rules_sha256", "holdout_start", "holdout_end",
        "unsealed", ...}`, is an optional second copy. An index written from 16 December carries
        it; an index written before does not, and is read from `holdout` alone.

    When both copies are there and disagree, this returns a `conflict` and the page refuses rather
    than picking the copy it likes. `meta.seal` without `holdout` is refused: no writer produces
    that shape, so it is a hand-made or broken file. The seal file itself (HOLDOUT-SEAL.json at the
    data root) is the original, and is cross-checked whichever copies the index carries.
    `rules_final` is the seal: false or absent means the rules are still moving and nothing on or
    after `start` may be drawn.
    """
    idx = index or {}
    h = idx.get("holdout") if isinstance(idx.get("holdout"), dict) else {}
    meta = idx.get("meta") if isinstance(idx.get("meta"), dict) else {}
    seal = meta.get("seal") if isinstance(meta.get("seal"), dict) else {}

    top_start = h.get("start") or idx.get("holdout_start")
    seal_start = seal.get("holdout_start")
    top_end = h.get("end") or idx.get("holdout_end")
    seal_end = seal.get("holdout_end")
    end = top_end if top_end is not None else seal_end
    final = h.get("rules_final")
    if final is None:
        final = idx.get("rules_final")
    # The writer derives rules_final as "the seal records the holdout opened AND this run's rules are
    # the sealed ones", and writes those two facts beside it as `unsealed` and `rules_frozen`. A run
    # that opened the holdout with --unseal in the same invocation (995ca53 and earlier) derived
    # rules_final before the unseal and wrote false beside two trues. The two facts are the
    # derivation's own inputs, so they are read as what they say; the seal file still cross-checks
    # `unsealed` below when it is there.
    derived = bool(h.get("unsealed")) and bool(h.get("rules_frozen"))
    final_derived = bool(derived and not final)
    if derived:
        final = True
    top_hash = h.get("rules_sha256") or idx.get("rules_sha256")
    seal_hash = seal.get("rules_sha256")
    start = top_start if top_start is not None else seal_start
    out = {
        "start": start if is_day(start) else None,
        "declared": start,
        # The holdout is a window: `start` is its first session and `end` its last. No end means
        # open-ended, which is what the sealed runs already carry and what the page has always
        # honoured. An end that is not a date is a seal this page will not guess at.
        "end": end if is_day(end) else None,
        "declared_end": end,
        "rules_final": bool(final),
        "rules_final_derived": final_derived,
        "sealed_at": h.get("sealed_at") or seal.get("recorded_at") or idx.get("sealed_at"),
        "rules_sha256": top_hash or seal_hash,
        "copies": {"top": bool(h) or bool(top_start), "meta_seal": bool(seal)},
        "conflict": None,
    }
    has_top, has_seal = out["copies"]["top"], out["copies"]["meta_seal"]
    if has_seal and not has_top:
        # the writer always writes `holdout`; `meta.seal` alone is not a shape any run produces
        out["conflict"] = ("the index carries `meta.seal` but not `holdout`; `holdout` is the "
                           "index's holdout and a file without it is not one the replay wrote")
    elif has_top and has_seal:
        if (top_start or None) != (seal_start or None):
            out["conflict"] = ("the two copies of the boundary disagree: `holdout.start` is %r and "
                               "`meta.seal.holdout_start` is %r"
                               % (top_start, seal_start))
        elif (top_end or None) != (seal_end or None):
            out["conflict"] = ("the two copies of the holdout window disagree on where it ends: "
                               "`holdout.end` is %r and `meta.seal.holdout_end` is %r"
                               % (top_end, seal_end))
        elif top_hash and seal_hash and top_hash != seal_hash:
            out["conflict"] = ("the two copies of the seal disagree: `holdout.rules_sha256` is %r "
                               "and `meta.seal.rules_sha256` is %r"
                               % (top_hash, seal_hash))
    # The third copy, and the one the other two were taken from.
    sdoc, spath, serr = (None, None, None)
    if replay_dir:
        sdoc, spath, serr = seal_file(replay_dir)
    out["seal_file"] = {"present": bool(sdoc), "path": spath, "error": serr,
                        "unsealed": bool((sdoc or {}).get("unsealed"))}
    # Whether the holdout has been looked at is the fact that decides whether the number is a test
    # of the rules or a backtest of a decision already made. It travels with the boundary.
    def _first(*vals):
        for v in vals:
            if v is not None:
                return v
        return None
    out["unsealed"] = bool(_first((sdoc or {}).get("unsealed"), h.get("unsealed"),
                                  seal.get("unsealed")) or False)
    out["unseals"] = list(_first((sdoc or {}).get("unseals"), h.get("unseals"),
                                 seal.get("unseals")) or [])
    # Whether anything actually compared the rules this run used to the ones that were sealed.
    # Without this the page says "the rules are unchanged" whenever it holds a hash, including
    # when it only holds one copy of that hash and compared it to itself.
    file_hash = (sdoc or {}).get("rules_sha256")
    index_hash = top_hash
    seal_side_hash = file_hash or seal_hash
    out["compared"] = bool(index_hash and seal_side_hash and index_hash == seal_side_hash)
    if (out["conflict"] is None and sdoc is not None and not has_top and not has_seal
            and allow_file_only):
        # The live page with a seal file and no index: the file is the original, so it is enough on
        # its own. The replay's own `unsealed` flag is the only statement of finality there is.
        out["start"] = sdoc.get("holdout_start") if is_day(sdoc.get("holdout_start")) else None
        out["declared"] = sdoc.get("holdout_start")
        out["end"] = sdoc.get("holdout_end") if is_day(sdoc.get("holdout_end")) else None
        out["declared_end"] = sdoc.get("holdout_end")
        out["rules_final"] = bool(sdoc.get("unsealed"))
        out["sealed_at"] = sdoc.get("recorded_at")
        out["rules_sha256"] = sdoc.get("rules_sha256")
        out["file_only"] = True
    elif out["conflict"] is None and sdoc is not None:
        file_start = sdoc.get("holdout_start")
        file_hash = sdoc.get("rules_sha256")
        if not has_top and not has_seal:
            out["conflict"] = ("%s records a holdout boundary of %r, and the index carries no copy "
                               "of it at all; the page will not draw a file whose seal it cannot "
                               "cross-check" % (SEAL_NAME, file_start))
        elif (start or None) != (file_start or None):
            out["conflict"] = ("the seal file and the index disagree: %s says the boundary is %r "
                               "and the index says %r"
                               % (SEAL_NAME, file_start, start))
        elif (end or None) != ((sdoc.get("holdout_end") or None)):
            out["conflict"] = ("the seal file and the index disagree on where the holdout ends: "
                               "%s says %r and the index says %r"
                               % (SEAL_NAME, sdoc.get("holdout_end"), end))
        elif out["rules_sha256"] and file_hash and out["rules_sha256"] != file_hash:
            out["conflict"] = ("the seal file and the index disagree on the rules: %s records %r "
                               "and the index records %r"
                               % (SEAL_NAME, file_hash, out["rules_sha256"]))
        elif out["rules_final_derived"] and not out["seal_file"]["unsealed"]:
            out["conflict"] = ("the index says the holdout was opened under the sealed rules, and "
                               "%s records it sealed; one of the two is stale" % SEAL_NAME)
        elif out["seal_file"]["unsealed"] and not out["rules_final"]:
            out["conflict"] = ("%s records the holdout as opened (%d unseal record(s)) while the "
                               "index says the rules are not final; one of the two is stale"
                               % (SEAL_NAME, len(sdoc.get("unseals") or [])))
    if end is not None and not is_day(end) and out["conflict"] is None:
        out["conflict"] = ("the seal declares a holdout end of %r, which is not a date; the page "
                           "will not guess where the window stops" % (end,))
    if out["start"] and out["end"] and out["end"] < out["start"]:
        out["conflict"] = ("the holdout window ends before it starts: %s to %s"
                           % (out["start"], out["end"]))
    if out["conflict"]:
        out["start"] = None
        out["end"] = None
    return out


def replay_days(index):
    """The index's daily grid. A book with no row on a day is absent, never filled with zero."""
    days = []
    for row in (index or {}).get("days") or []:
        if not isinstance(row, dict) or not is_day(row.get("day")):
            continue
        subs = {}
        for book_id, rec in (row.get("books") or {}).items():
            if not isinstance(rec, dict):
                continue
            trades = _num(rec.get("trades"))
            risk_sum = _num(rec.get("risk_sum"))
            if risk_sum is None and _num(rec.get("risk_mean")) is not None and trades:
                risk_sum = _num(rec.get("risk_mean")) * trades
            subs[book_id] = _row(
                "book", book_id, pnl=_num(rec.get("pnl")), basis="replay, after costs",
                trades=trades, wins=_num(rec.get("wins")), r_total=_num(rec.get("r")),
                risk_sum=risk_sum, equity=_num(rec.get("end_equity")),
                extra={"entries": _num(rec.get("entries")), "filled": _num(rec.get("filled")),
                       "ambiguous": _num(rec.get("ambiguous")),
                       "r_values": [_num(x) for x in (rec.get("r_values") or [])
                                    if _num(x) is not None]})
        days.append({"day": row["day"], "subjects": subs, "source": "replay",
                     "asof": None, "asof_label": None, "market": None, "flat": None,
                     "quality": row.get("quality") if isinstance(row.get("quality"), dict) else None,
                     "near_miss": row.get("near_miss") if isinstance(row.get("near_miss"), dict) else None,
                     "path": None})
    days.sort(key=lambda d: d["day"])
    return days


# ------------------------------------------------------------------ statistics

def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _se(xs):
    """Standard error of the mean. Days are the independent unit, not trades."""
    if len(xs) < 2:
        return None
    m = _mean(xs)
    var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
    return (var / len(xs)) ** 0.5


def _subject_stats(day_rows, calendar, start_equity):
    """One subject over exactly this range: totals, the band on the total, and its drawdown."""
    present = [(d, day_rows[d]) for d in calendar if day_rows.get(d) is not None]
    with_pnl = [(d, r) for d, r in present if r.get("pnl") is not None]

    def total(key):
        vals = [r.get(key) for _d, r in present]
        return (round(sum(vals), 4) if vals and all(v is not None for v in vals) else None)

    pnl_total = round(sum(r["pnl"] for _d, r in with_pnl), 2) if with_pnl else None
    daily = [r["pnl"] for _d, r in with_pnl]
    mean_day = _mean(daily) if daily else None
    se_day = _se(daily) if daily else None
    t_stat = (round(mean_day / se_day, 2) if mean_day is not None and se_day else None)
    band = (round(1.96 * se_day * (len(daily) ** 0.5), 2)
            if se_day is not None and daily else None)

    trades = total("trades")
    wins = total("wins")
    r_total = total("r_total")
    risk_sum = total("risk_sum")

    curve, running, run_peak = [], 0.0, 0.0
    for d, r in present:
        if r.get("pnl") is None:
            curve.append({"day": d, "pnl": None, "cum": None, "pct": None, "dd": None,
                          "dd_pct": None})
            continue
        running = round(running + r["pnl"], 2)
        run_peak = max(run_peak, running)
        dd = round(running - run_peak, 2)
        curve.append({"day": d, "pnl": r["pnl"], "cum": running,
                      "pct": (round(running / start_equity * 100.0, 3)
                              if start_equity else None),
                      "dd": dd,
                      "dd_pct": (round(dd / (start_equity + run_peak) * 100.0, 3)
                                 if start_equity else None)})

    points = len([p for p in curve if p["cum"] is not None])
    peak, peak_day, worst, worst_pct = 0.0, None, 0.0, None
    dd_peak_day, dd_trough_day = None, None
    for pt in curve:
        if pt["cum"] is None:
            continue
        if pt["cum"] > peak:
            peak, peak_day = pt["cum"], pt["day"]
        drop = pt["cum"] - peak
        if drop < worst:
            worst, dd_peak_day, dd_trough_day = drop, peak_day, pt["day"]
            base = (start_equity + peak) if start_equity else None
            worst_pct = (drop / base * 100.0) if base else None

    return {
        "pnl": pnl_total,
        "pct": (round(pnl_total / start_equity * 100.0, 3)
                if pnl_total is not None and start_equity else None),
        "band": band,
        "band_pct": (round(band / start_equity * 100.0, 3)
                     if band is not None and start_equity else None),
        "se_day": round(se_day, 2) if se_day is not None else None,
        "t_stat": t_stat,
        "mean_day": round(mean_day, 2) if mean_day is not None else None,
        "trades": trades,
        "wins": wins,
        "win_rate_pct": (round(wins / trades * 100.0, 1)
                         if wins is not None and trades else None),
        "r_total": r_total,
        "r_mean": (round(r_total / trades, 4) if r_total is not None and trades else None),
        "risk_sum": risk_sum,
        "risk_mean": (round(risk_sum / trades, 2) if risk_sum is not None and trades else None),
        # A drawdown needs two points to exist, and that is the only thing it depends on. One
        # session has no drawdown to report whether it made or lost money: 0.0 would read as "no
        # risk" rather than "not measurable yet", and a figure that appears only on a losing day is
        # a rule applied to one population and not the other.
        "worst_dd": (round(worst, 2) if points > 1 else None),
        "worst_dd_pct": (round(worst_pct, 3) if worst_pct is not None else None),
        # the peak and the trough describe the same drawdown: no drawdown, no dates for one
        "dd_peak": dd_peak_day if points > 1 else None,
        "dd_trough": dd_trough_day if points > 1 else None,
        "days_present": len(with_pnl),
        "days_in_range": len(calendar),
        "curve": curve,
        "start_equity": start_equity,
        "bases": sorted({r.get("pnl_basis") for _d, r in present if r.get("pnl_basis")}),
    }


def histogram(values, lo=-1.5, hi=2.0, step=0.25):
    """The shape of the edge: where the trades landed in R, with the tails counted separately.

    Bins run from lo to hi; a value below lo or at or above hi is counted in `below` / `above`
    rather than dropped, so the bars and the trade count cannot disagree.
    """
    values = [v for v in values if v is not None]
    if not values:
        return None
    n = int(round((hi - lo) / step))
    counts = [0] * n
    below = above = 0
    for v in values:
        if v < lo:
            below += 1
        elif v >= hi:
            above += 1
        else:
            counts[min(n - 1, int((v - lo) // step))] += 1
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = (ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0)
    return {"lo": lo, "hi": hi, "step": step, "counts": counts, "below": below, "above": above,
            "n": len(values), "mean": round(_mean(values), 4), "median": round(median, 4),
            "share_positive_pct": round(len([v for v in values if v > 0]) / len(values) * 100.0, 1)}


def _r_values(day_rows, calendar):
    vals = []
    for d in calendar:
        r = day_rows.get(d)
        if not r:
            continue
        vals.extend(r.get("extra", {}).get("r_values") or [])
    return vals


def _rank(rows):
    """Ranks in bands, not in a false order.

    Rows are sorted by total, then grouped: a row joins the group above it while its 95% band
    overlaps the group's lowest edge. A group shares one rank and is marked tied, because the
    difference inside it is inside the noise. A row with no band (one session) is not ranked at
    all: with nothing to measure the spread, an order would be a guess.
    """
    ordered = sorted(rows, key=lambda r: (r["pnl"] is None, -(r["pnl"] or 0)))
    i, n = 0, len(ordered)
    while i < n:
        r = ordered[i]
        if r["pnl"] is None or r.get("band") is None:
            r["rank"], r["tied"] = None, False
            i += 1
            continue
        group = [r]
        low = r["pnl"] - r["band"]
        j = i + 1
        while j < n and ordered[j]["pnl"] is not None and ordered[j].get("band") is not None:
            cand = ordered[j]
            if cand["pnl"] + cand["band"] >= low:
                group.append(cand)
                low = min(low, cand["pnl"] - cand["band"])
                j += 1
            else:
                break
        for g in group:
            g["rank"], g["tied"] = i + 1, len(group) > 1
        i = j
    return ordered


def _spark(curve, want=48):
    """A downsampled running total for the row's own sparkline; it draws, it does not total."""
    pts = [p["cum"] for p in curve if p["cum"] is not None]
    if len(pts) < 2:
        return []
    if len(pts) <= want:
        return pts
    step = len(pts) / float(want)
    out = [pts[min(len(pts) - 1, int(i * step))] for i in range(want)]
    out[-1] = pts[-1]
    return out


def _order_subjects(ids):
    known = [b for b in BOOK_ORDER if b in ids]
    return known + sorted(x for x in ids if x not in known)


# ------------------------------------------------------------------ the payload
class Performance(object):
    def __init__(self, home, sessions=None, replay_dir=None, source="live", date_from=None,
                 date_to=None, subject=None, now=None, fixture=False, upto=None):
        self.home = os.path.abspath(home or ".")
        self.sessions_root = sessions_root(self.home, sessions)
        self.replay_dir = replay_dir_for(self.home, sessions, replay_dir)
        self.source = "replay" if str(source) == "replay" else "live"
        self.date_from, self.date_to, self.subject = date_from, date_to, subject
        self.upto = upto
        self.fixture = bool(fixture)
        self.now = now
        self.index, self.index_path, self.index_error = (None, None, None)
        self.notes = []
        if self.source == "replay":
            self.index, self.index_path, self.index_error = replay_index(self.replay_dir)
            self.days = replay_days(self.index)
            self.start_equity = _num((self.index or {}).get("start_equity"))
            self.meta = (self.index or {}).get("meta") or {}
            self.books = [b for b in ((self.index or {}).get("books") or [])
                          if isinstance(b, dict) and b.get("id")]
            self.holdout = holdout_of(self.index, self.replay_dir) if self.index else None
            if self.index is None:
                # SEAL-NOINDEX: no replay has written its index yet (the box on 16 December), but the
                # seal in force is still reported, as the live source reports it, so a missing index
                # does not read as a missing seal. With no index there are no days to withhold.
                sdoc, _sp, _se = seal_file(self.replay_dir)
                if sdoc is not None:
                    self.holdout = holdout_of({}, self.replay_dir, allow_file_only=True)
            self.data_source = str((self.index or {}).get("data_source") or "").lower()
            self.synthetic = (bool((self.index or {}).get("synthetic"))
                              or self.data_source != "sip")
        else:
            self.days = live_days(self.sessions_root, home=self.home)
            self.start_equity = None
            self.meta = {}
            self.books = []
            # The live page draws today, and today can be inside the holdout window. The boundary
            # comes from the replay's own index, and from the seal inside it: the figures never
            # come from there, only the line the page may not cross. No index, no seal to honour.
            idx, _path, _err = replay_index(self.replay_dir)
            self.holdout = holdout_of(idx, self.replay_dir) if idx else None
            if idx is None:
                # no index, but a seal file on its own still says where the boundary is
                sdoc, _sp, _se = seal_file(self.replay_dir)
                if sdoc is not None:
                    self.holdout = holdout_of({}, self.replay_dir, allow_file_only=True)
            self.data_source = ""
            self.synthetic = False

    # ------------------------------------------------------------------ the holdout
    def holdout_window(self):
        """The withheld window as `(first_day, last_day)`, or None when nothing is withheld.

        The holdout is a window, not everything after a date. Sessions before it are development
        and draw. Sessions inside it are the holdout and are withheld while the seal says the
        rules are not final. Sessions after it are the live forward test, which is not the holdout
        and must draw: a page that refused them would take the live book dark on its first real
        day, and the forward test is the whole point of having one.

        `last_day` is None when the seal gives a start and no end. That is open-ended, which is
        what the sealed runs already carry, and it withholds everything from the start onward.
        """
        if self.synthetic:
            return None
        h = self.holdout or {}
        if not h.get("start") or h.get("rules_final"):
            return None
        return (h["start"], h.get("end"))

    def withheld(self, day):
        """Is this session inside the holdout window, and may it not be drawn?"""
        w = self.holdout_window()
        if not w or not day:
            return False
        first, last = w
        if day < first:
            return False
        return True if last is None else day <= last

    def last_allowed(self):
        """The last session this page may draw, or None when there is none."""
        days = [d["day"] for d in self.days if not self.withheld(d["day"])]
        return days[-1] if days else None

    def _window_line(self, h):
        """How the page says which window it is reading, in one clause."""
        if h.get("end"):
            return "the holdout window %s to %s" % (h["start"], h["end"])
        return "an open-ended holdout from %s, with no end recorded" % h["start"]

    def gate(self):
        """None when the page may draw, or the reason it may not.

        A holdout that has been looked at is not a holdout: the five-year number becomes a backtest
        of a decision already made with the answer in view, and no later review recovers it. The
        page is the thing that has to stop the next person, so this is enforced here and not left
        to the reader's memory or to a note under a chart.

        Only a range that reaches into the window is refused. The default range draws, with the
        window's sessions left out and the page saying so, because a page that refused to open at
        all would be removed by the next person and then nothing would be guarded.
        """
        if self.synthetic:
            return None
        h = self.holdout or {}
        if self.source == "replay" and not self.index:
            return None
        if h.get("conflict"):
            return {"code": "conflict", "boundary": None, "last_allowed": None, "asked_to": None,
                    "why": ("This page will not guess which holdout boundary to honour: %s. Two "
                            "copies of a seal that do not agree are worse than none, because the "
                            "page cannot tell you which one the run was made under. Fix the index "
                            "and reload." % h["conflict"])}
        if not h.get("start"):
            if self.source != "replay":
                return None          # a live deployment with no replay index has no seal to honour
            return {"code": "no-boundary", "boundary": None, "last_allowed": None,
                    "asked_to": None,
                    "why": ("This index declares no holdout boundary, so this page cannot tell "
                            "where the holdout starts and cannot stop you looking at it. A holdout "
                            "that has been looked at is not a holdout, so nothing is drawn from "
                            "this file until the replay writes `holdout.start` and "
                            "`holdout.rules_final` (see docs/replay-index.md).")}
        if h.get("rules_final"):
            return None
        first, last = self.holdout_window()
        seal = h.get("sealed_at")
        sha = (h.get("rules_sha256") or "")[:12]
        seal_line = ("The seal was recorded %s" % stamp(seal)) if seal else "The seal carries no date"
        if sha:
            seal_line += " against rules %s" % sha
        lo = self.date_from
        hi = self.date_to or self.upto
        if hi is None:
            # the default range: everything the page has, with the window left out
            return None
        if hi < first:
            return None                      # wholly before the window: development
        if last is not None and lo is not None and lo > last:
            return None                      # wholly after it: the live forward test
        inside_lo = lo is not None and lo >= first and (last is None or lo <= last)
        inside_hi = last is None or hi <= last
        before = self.last_before(first) or "the day before the boundary"
        if last is None:
            ways_out = "End the range on or before %s, or finish the rules and seal them" % before
        else:
            ways_out = ("End the range on or before %s, or start it on or after %s, past the "
                        "window" % (before, self._day_after(last) or "the day after it"))
        if inside_lo and inside_hi:
            return {"code": "inside", "boundary": first, "window_end": last,
                    "last_allowed": self.last_before(first), "asked_to": hi,
                    "why": ("The range you asked for, %s to %s, sits entirely inside %s. The "
                            "seal does not say the rules are final, so nothing inside the window "
                            "is drawn: a holdout that has been looked at is not a holdout. %s. %s."
                            % (lo, hi, self._window_line(h), ways_out, seal_line))}
        return {"code": "crosses", "boundary": first, "window_end": last,
                "last_allowed": self.last_before(first), "asked_to": hi,
                "why": ("The range you asked for runs %s to %s, into %s. The seal does not say "
                        "the rules are final, so no session inside the window is drawn: a holdout "
                        "that has been looked at is not a holdout, and the number would stop being "
                        "a test of the rules. %s. %s."
                        % (lo or "the first session", hi, self._window_line(h), ways_out,
                           seal_line))}

    def last_before(self, day):
        """The last session the page may draw before `day`, falling back to the day before it."""
        days = [d["day"] for d in self.days if d["day"] < day and not self.withheld(d["day"])]
        return days[-1] if days else self._day_before(day)

    @staticmethod
    def _day_before(day):
        try:
            return (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _day_after(day):
        try:
            return (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------------ range
    def calendar(self):
        return [d["day"] for d in self.days
                if (not self.date_from or d["day"] >= self.date_from)
                and (not self.date_to or d["day"] <= self.date_to)
                and not self.withheld(d["day"])]

    def available(self):
        days = [d["day"] for d in self.days if not self.withheld(d["day"])]
        return (days[0] if days else None, days[-1] if days else None)

    def subject_ids(self):
        # A book the source declares is a row even when it never ran: "missing" is the answer to
        # "how did V6b do", and dropping the row would quietly answer a different question.
        ids = [b["id"] for b in self.books]
        for d in self.days:
            for k in d["subjects"]:
                if k not in ids:
                    ids.append(k)
        return _order_subjects(ids)

    def pick_subject(self):
        ids = self.subject_ids()
        if self.subject in ids:
            return self.subject
        for candidate in ("ALL", "ACCOUNT", "A", "V0"):
            if candidate in ids:
                return candidate
        return ids[0] if ids else None

    def _kind(self, sid):
        for d in self.days:
            r = d["subjects"].get(sid)
            if r:
                return r["kind"]
        return "book"

    def _label(self, sid):
        for b in self.books:
            if b.get("id") == sid and b.get("label"):
                return str(b["label"])
        return {"ALL": "Both accounts", "ACCOUNT": "Account"}.get(sid, sid)

    def _start_equity(self, sid):
        for b in self.books:
            if b.get("id") == sid and _num(b.get("start_equity")) is not None:
                return _num(b.get("start_equity"))
        return self.start_equity

    def _base_equity(self, sid, calendar):
        """The published equity a live percentage divides by: the close before the range."""
        if self.source == "replay":
            return self._start_equity(sid)
        prior = [d for d in self.days if not calendar or d["day"] < calendar[0]]
        for d in reversed(prior):
            eq = (d["subjects"].get(sid) or {}).get("equity")
            if eq is not None:
                return eq
        for d in self.days:
            eq = (d["subjects"].get(sid) or {}).get("start_equity")
            if eq is not None:
                return eq
        return None

    # ------------------------------------------------------------------ one range, or its prefix
    def _rows(self, cal):
        """Every subject over exactly these sessions, ranked. The only place the sums are made."""
        rows = []
        for s in self.subject_ids():
            day_rows = {d["day"]: d["subjects"].get(s) for d in self.days}
            base = self._base_equity(s, cal)
            st = _subject_stats(day_rows, cal, base)
            st.update({"id": s, "label": self._label(s), "kind": self._kind(s),
                       "start_equity": base})
            rows.append(st)
        return _rank(rows)

    def _asof(self, cal):
        """The same sums over the sessions up to the scrubbed date, computed here and nowhere else.

        The page asks the server for the date it is scrubbing to and draws the answer. There is no
        second implementation of the band, the total or the rank in the browser to drift from this
        one: a scrub costs a round trip and buys a single source for every number on the page.
        """
        cut = [d for d in cal if not self.upto or d <= self.upto]
        if not cut:
            return {"day": None, "sessions": 0, "of": len(cal), "whole_range": False,
                    "rows": []}
        out = []
        for r in self._rows(cut):
            out.append({"id": r["id"], "label": r["label"], "kind": r["kind"],
                        "rank": r.get("rank"), "tied": bool(r.get("tied")),
                        "pnl": r["pnl"], "pct": r["pct"], "band": r["band"],
                        "t": r["t_stat"], "trades": r["trades"],
                        "winPct": r["win_rate_pct"], "r": r["r_total"],
                        "riskMean": r["risk_mean"], "dd": r["worst_dd"],
                        "sessions": r["days_present"], "of": len(cut)})
        return {"day": cut[-1], "sessions": len(cut), "of": len(cal),
                "whole_range": len(cut) == len(cal), "rows": out}

    # ------------------------------------------------------------------ cards
    def build(self):
        refused = self.gate()
        cal = self.calendar()
        avail_from, avail_to = self.available()
        if refused is None and not cal and self.holdout_window() is not None:
            h = self.holdout or {}
            seal = h.get("sealed_at")
            refused = {"code": "all-inside", "boundary": h.get("start"),
                       "window_end": h.get("end"), "last_allowed": None, "asked_to": None,
                       "why": ("%s, and the seal does not say the rules are final, so there is "
                               "nothing this page may draw. %s %s."
                               % (("Every session this source has is on or after the holdout "
                                   "boundary of %s" % h.get("start"))
                                  if not h.get("end") else
                                  ("Every session this source has falls inside %s"
                                   % self._window_line(h)),
                                  ("Sessions after the window would draw: they are the forward "
                                   "test, not the holdout.") if h.get("end") else "",
                                  ("The seal was recorded %s." % stamp(seal)) if seal
                                  else "The seal carries no date."))}
        if refused is not None:
            return self._refused(refused, avail_from, avail_to)
        sid = self.pick_subject()
        ordered = self._rows(cal)
        chosen = next((r for r in ordered if r["id"] == sid), None)

        source = self._source_info()
        widgets = [
            self._compare_widget(ordered, cal, source),
            self._chart_widget(ordered, chosen, cal, source),
            self._subject_widget(chosen, cal, source),
            self._days_widget(chosen, cal, cal[-1] if cal else None),
            self._hist_widget(chosen, cal),
            self._gap_widget(cal, source),
            self._near_miss_widget(cal, source),
            self._quality_widget(cal, source, cal[-1] if cal else None),
        ]
        out = [w.out(None, None) for w in widgets]
        for w in out:
            if w["mode"] == "event" and w["asof"]:
                w["asof_label"] = day_label(parse_when(w["asof"]))
            if w["mode"] == "range":
                w["freshness"] = "range"
                w["stale"] = False
        gaps = [{"widget": w["title"], "id": w["id"],
                 "fields": [m["field"] for m in w["missing"]]}
                for w in out if w["missing"]]
        return {
            "source": source,
            "range": {
                "from": cal[0] if cal else self.date_from,
                "to": cal[-1] if cal else self.date_to,
                "sessions": len(cal),
                "available_from": avail_from,
                "available_to": avail_to,
                "is_everything": bool(cal) and cal[0] == avail_from and cal[-1] == avail_to,
            },
            "subjects": [{"id": r["id"], "label": r["label"], "kind": r["kind"]}
                         for r in ordered],
            "all_days": [d["day"] for d in self.days if not self.withheld(d["day"])],
            "selected": sid,
            "asof": self._asof(cal),
            "screens": {"performance": out},
            "gaps": gaps,
            "notes": self.notes,
        }

    def _refused(self, refusal, avail_from, avail_to):
        """The page in words instead of a chart: what was asked, where the boundary is, why."""
        return {
            "source": self._source_info(),
            "range": {"from": avail_from, "to": avail_to, "sessions": len(self.calendar()),
                      "available_from": avail_from, "available_to": avail_to,
                      "is_everything": False},
            "subjects": [],
            "all_days": [d["day"] for d in self.days if not self.withheld(d["day"])],
            "selected": None,
            "refused": refusal,
            "asof": {"day": None, "sessions": 0, "of": 0, "whole_range": False, "rows": []},
            "screens": {"performance": []},
            "gaps": [],
            "notes": self.notes,
        }

    def _source_info(self):
        if self.source == "replay":
            idx = self.index or {}
            declared = str(idx.get("data_source") or "").lower()
            synthetic = bool(idx.get("synthetic")) or declared != "sip"
            return {
                "id": "replay",
                "label": "Five-year replay",
                "path": self.index_path,
                "present": bool(self.index),
                "error": self.index_error,
                "synthetic": synthetic,
                "data_source": idx.get("data_source"),
                "generated_at": idx.get("generated_at"),
                "universe": idx.get("universe"),
                "rules_sha256": idx.get("rules_sha256"),
                "ambiguous": idx.get("ambiguous"),
                "sessions": len(self.days),
                "holdout": ({"start": (self.holdout or {}).get("start"),
                             "end": (self.holdout or {}).get("end"),
                             "open_ended": bool((self.holdout or {}).get("start")) and not (self.holdout or {}).get("end"),
                             "rules_final": bool((self.holdout or {}).get("rules_final")),
                             "sealed_at": (self.holdout or {}).get("sealed_at"),
                             "last_allowed": self.last_allowed(),
                             "declared": (self.holdout or {}).get("declared"),
                             "declared_end": (self.holdout or {}).get("declared_end"),
                             "withheld": len([d for d in self.days if self.withheld(d["day"])]),
                             "enforced": self.holdout_window() is not None,
                             "compared": bool((self.holdout or {}).get("compared")),
                             "unsealed": bool((self.holdout or {}).get("unsealed")),
                             "unseals": (self.holdout or {}).get("unseals") or []}
                            if (self.holdout or {}).get("start") else None),
                "seal_found": bool((self.holdout or {}).get("start")),
                "seal_path": self.index_path,
                "seal_file": bool(((self.holdout or {}).get("seal_file") or {}).get("present")),
                "seal_name": SEAL_NAME,
                "seal_file_path": ((self.holdout or {}).get("seal_file") or {}).get("path"),
            }
        return {
            "id": "live",
            "label": "Live sessions",
            "path": self.sessions_root,
            # The live page draws today, and today can be inside the holdout window. It does not
            # fail closed when no seal is found (a dashboard that goes dark on a missing directory
            # is worse than one that says it is unprotected), so it says which way it went.
            "seal_found": bool((self.holdout or {}).get("start")),
            "seal_path": self.index_path,
            "seal_file": bool(((self.holdout or {}).get("seal_file") or {}).get("present")),
            "seal_name": SEAL_NAME,
            "seal_file_path": ((self.holdout or {}).get("seal_file") or {}).get("path"),
            "holdout": ({"start": (self.holdout or {}).get("start"),
                         "end": (self.holdout or {}).get("end"),
                         "open_ended": bool((self.holdout or {}).get("start")) and not (self.holdout or {}).get("end"),
                         "rules_final": bool((self.holdout or {}).get("rules_final")),
                         "sealed_at": (self.holdout or {}).get("sealed_at"),
                         "last_allowed": self.last_allowed(),
                         "declared": (self.holdout or {}).get("declared"),
                         "declared_end": (self.holdout or {}).get("declared_end"),
                         "withheld": len([d for d in self.days if self.withheld(d["day"])]),
                         "enforced": self.holdout_window() is not None,
                         "compared": bool((self.holdout or {}).get("compared")),
                         "unsealed": bool((self.holdout or {}).get("unsealed")),
                         "unseals": (self.holdout or {}).get("unseals") or []}
                        if (self.holdout or {}).get("start") else None),
            "present": bool(self.days),
            "error": None if self.days else "no session directory holds a portal_live.json",
            "synthetic": False,
            "data_source": None,
            "sessions": len(self.days),
        }

    # ------------------------------------------------------------------ comparison
    def _compare_widget(self, rows, cal, source):
        w = Widget("perf.compare", "The books, side by side", "range",
                   asof=None, asof_source="the range's own sessions")
        w.sub = ("%d session%s, the same sessions for every row" %
                 (len(cal), "" if len(cal) == 1 else "s"))
        if not rows:
            w.need(False, "days[] with a pnl per book",
                   "no session has a published figure yet, so there is nothing to compare")
            w.note = ("No sessions in this range. Nothing is drawn rather than an empty table: a "
                      "comparison with no sessions in it would still read as a comparison.")
            return w
        out = []
        for r in rows:
            out.append({
                "id": r["id"], "label": r["label"], "kind": r["kind"],
                "rank": r.get("rank"), "tied": bool(r.get("tied")),
                "pnl": r["pnl"], "pct": r["pct"], "band": r["band"], "band_pct": r["band_pct"],
                "se_day": r["se_day"], "t_stat": r["t_stat"], "mean_day": r["mean_day"],
                "trades": r["trades"], "win_rate_pct": r["win_rate_pct"],
                "r_total": r["r_total"], "r_mean": r["r_mean"],
                "risk_mean": r["risk_mean"],
                "worst_dd": r["worst_dd"], "worst_dd_pct": r["worst_dd_pct"],
                "dd_peak": r["dd_peak"], "dd_trough": r["dd_trough"],
                "days_present": r["days_present"], "days_in_range": r["days_in_range"],
                "start_equity": r["start_equity"], "bases": r["bases"],
                "spark": _spark(r["curve"]),
            })
        w.data = {
            "rows": out,
            "sessions": len(cal),
            "basis": ("The band is the 95% interval on the total, from the spread of the daily "
                      "figures: a book whose band overlaps the row below it is not separated "
                      "from it, whatever the order of the totals."),
        }
        if not any(r["pnl"] is not None for r in out):
            w.need(False, "days[].books[].pnl")
        if all(r["band"] is None for r in out):
            w.need(False, "two or more sessions with a daily figure",
                   "a band needs more than one day, and this range has %d" % len(cal))
        if all(r["pct"] is None for r in out):
            w.need(False, "start_equity",
                   "a percentage needs a published starting capital; this source publishes none")
        if all(r["r_total"] is None for r in out):
            w.need(False, "days[].books[].r",
                   "no R per session is published, so no R column can be drawn")
        if all(r["risk_mean"] is None for r in out):
            w.need(False, "days[].books[].risk_sum",
                   "mean dollars at risk needs the dollars risked per session")
        if all(r["win_rate_pct"] is None for r in out):
            w.need(False, "days[].books[].wins", "a win rate needs the wins, not a percentage")
        if any(r["days_present"] != r["days_in_range"] for r in out):
            w.note = ("Some rows do not cover every session in the range: the sessions column "
                      "says how many each one has. A row with fewer sessions is not comparable "
                      "on total alone.")
        return w

    # ------------------------------------------------------------------ overlay
    def _chart_widget(self, rows, chosen, cal, source):
        w = Widget("perf.chart", "Every book on the same axes", "range",
                   asof=None, asof_source="the range's own sessions")
        # A shared day list and one array per subject: the page's scrubber sums any prefix of it
        # without a round trip, and every figure it shows is a sum of these published per-day
        # numbers, never an interpolation.
        day_list = [d["day"] for d in self.days if (not cal or cal[0] <= d["day"] <= cal[-1])]
        series = []
        for r in rows:
            by_day = {p["day"]: p for p in r["curve"]}
            subs = {d["day"]: (d["subjects"] or {}).get(r["id"]) for d in self.days}
            series.append({
                "id": r["id"], "label": r["label"], "kind": r["kind"],
                "start_equity": r["start_equity"],
                "pnl": [(by_day.get(d) or {}).get("pnl") for d in day_list],
                "r": [(subs.get(d) or {}).get("r_total") for d in day_list],
                "trades": [(subs.get(d) or {}).get("trades") for d in day_list],
                "wins": [(subs.get(d) or {}).get("wins") for d in day_list],
                "risk": [(subs.get(d) or {}).get("risk_sum") for d in day_list],
                "cum": [(by_day.get(d) or {}).get("cum") for d in day_list],
                "points": [{"day": p["day"], "cum": p["cum"], "pct": p["pct"],
                            "dd": p["dd"], "dd_pct": p["dd_pct"]}
                           for p in r["curve"] if p["cum"] is not None],
            })
        drawn = [s for s in series if len(s["points"]) > 1]
        w.data = {
            "series": series,
            "days": day_list,
            # The sessions in this range that the holdout withholds. The chart gives them their
            # x-space and breaks the curve across them, so a window the page refused to draw
            # cannot look like a straight line between the sessions on either side of it.
            "withheld": [d["day"] for d in self.days
                         if self.withheld(d["day"]) and day_list
                         and day_list[0] <= d["day"] <= day_list[-1]],
            "dd": ({"peak": chosen["dd_peak"], "trough": chosen["dd_trough"],
                    "worst": chosen["worst_dd"], "pct": chosen["worst_dd_pct"],
                    "label": chosen["label"]} if chosen and chosen["worst_dd"] else None),
            "focus": chosen["id"] if chosen else None,
            "sessions": len(cal),
            "unit": "pct" if all(s["start_equity"] for s in drawn) and drawn else "dollars",
        }
        if not drawn:
            w.need(False, "two sessions with a daily figure",
                   "a cumulative curve needs at least two sessions; this range has %d" % len(cal))
            w.note = ("No curve is drawn from one session. A single point would be a line "
                      "invented between two dates that have no figure between them.")
            return w
        if chosen and chosen["worst_dd"]:
            w.sub = ("worst drawdown on %s: %s" %
                     (chosen["label"], chosen["worst_dd"]))
        return w

    # ------------------------------------------------------------------ one subject
    def _subject_widget(self, chosen, cal, source):
        w = Widget("perf.subject", "One account on its own", "range",
                   asof=None, asof_source="the range's own sessions")
        if chosen is None:
            w.need(False, "days[] with a pnl per subject")
            return w
        w.sub = chosen["label"]
        w.data = {
            "id": chosen["id"], "label": chosen["label"], "kind": chosen["kind"],
            "pnl": chosen["pnl"], "pct": chosen["pct"], "band": chosen["band"],
            "band_pct": chosen["band_pct"], "t_stat": chosen["t_stat"],
            "mean_day": chosen["mean_day"], "se_day": chosen["se_day"],
            "trades": chosen["trades"], "win_rate_pct": chosen["win_rate_pct"],
            "r_total": chosen["r_total"], "r_mean": chosen["r_mean"],
            "risk_mean": chosen["risk_mean"], "worst_dd": chosen["worst_dd"],
            "worst_dd_pct": chosen["worst_dd_pct"], "dd_peak": chosen["dd_peak"],
            "dd_trough": chosen["dd_trough"], "days_present": chosen["days_present"],
            "days_in_range": chosen["days_in_range"], "start_equity": chosen["start_equity"],
            "curve": chosen["curve"], "bases": chosen["bases"],
        }
        if chosen["pct"] is None:
            w.need(False, "start_equity",
                   "no published starting capital, so no percentage is drawn")
        if chosen["worst_dd"] is None:
            w.need(False, "days[].books[].pnl")
        return w

    # ------------------------------------------------------------------ per day
    def _days_widget(self, chosen, cal, last_day=None):
        w = Widget("perf.days", "Session by session", "event",
                   asof=parse_when(last_day) if last_day else None,
                   asof_source="the last session in the range; each row carries its own date")
        if chosen is None:
            w.need(False, "days[] with a pnl per subject")
            return w
        by_day = {d["day"]: d for d in self.days}
        rows, running = [], 0.0
        for day in cal:
            d = by_day.get(day) or {}
            r = (d.get("subjects") or {}).get(chosen["id"])
            q = d.get("quality") or {}
            state = _quality_state(q)
            pnl = (r or {}).get("pnl")
            if pnl is not None:
                running = round(running + pnl, 2)
            rows.append({
                "day": day,
                "pnl": pnl,
                "r": (r or {}).get("r_total"),
                "cum": running if pnl is not None else None,
                "trades": (r or {}).get("trades"),
                "wins": (r or {}).get("wins"),
                "present": r is not None,
                "quality": state,
                "market": d.get("market"),
                "flat": d.get("flat"),
            })
        w.sub = chosen["label"]
        # The population rule is not the same on the two sources, so the sentence is not either.
        # The replay's contract forbids a gap outright (every declared book has a row on every
        # session, and a book that sat one out is a published zero); the live source can genuinely
        # have no row for a book on a day. Saying the wrong one under a table is how a reader
        # learns the wrong rule.
        rule = ("running total starts at zero on the first session in the range; every declared "
                "book has a row on every session, so a book that sat one out is a published zero, "
                "not a gap." if self.source == "replay" else
                "running total starts at zero on the first session in the range; a session this "
                "subject did not run is marked, not counted as zero.")
        w.data = {"rows": rows, "subject": chosen["id"], "label": chosen["label"],
                  "sessions": len(cal), "rule": rule, "source": self.source}
        if not rows:
            w.empty = True
            w.note = ("No session in this range. The table says so rather than showing a zero "
                      "for a day that never ran.")
        return w

    # ------------------------------------------------------------------ R distribution
    def _hist_widget(self, chosen, cal):
        w = Widget("perf.hist", "The shape of the edge, in R", "range",
                   asof=None, asof_source="the range's own sessions")
        if chosen is None:
            w.need(False, "days[] with a pnl per subject")
            return w
        day_rows = {d["day"]: d["subjects"].get(chosen["id"]) for d in self.days}
        values = _r_values(day_rows, cal)
        w.sub = chosen["label"]
        if not values:
            w.need(False, "days[].books[].r_values",
                   "the R of each trade is what a distribution needs; this source publishes only "
                   "the day's R total")
            w.note = ("A histogram cannot be drawn from a daily sum. The page will draw it the "
                      "moment each session carries the R of its own trades.")
            return w
        w.data = {"hist": histogram(values), "subject": chosen["id"], "label": chosen["label"],
                  "sessions": len(cal)}
        return w

    # ------------------------------------------------------------------ A against V0
    def _gap_widget(self, cal, source):
        w = Widget("perf.gap", "The real account against V0", "range",
                   asof=None, asof_source="the range's own sessions")
        ids = self.subject_ids()
        acct = next((x for x in ("ALL", "ACCOUNT", "A") if x in ids), None)
        book = "V0" if "V0" in ids else None
        if acct is None or book is None:
            missing = []
            if acct is None:
                missing.append("accounts.A | accounts (no real account published)")
            if book is None:
                missing.append("books.V0")
            for field in missing:
                w.need(False, field)
            w.note = ("The gap needs both the real account and V0 on the same session. One of "
                      "them is not published here, so no gap is drawn: a gap against a book "
                      "that did not run would measure the calendar, not the execution.")
            return w
        rows, cum = [], 0.0
        gaps = []
        for day in cal:
            d = next((x for x in self.days if x["day"] == day), {})
            a = (d.get("subjects") or {}).get(acct)
            b = (d.get("subjects") or {}).get(book)
            ap = (a or {}).get("pnl")
            bp = (b or {}).get("pnl")
            gap = round(ap - bp, 2) if ap is not None and bp is not None else None
            if gap is not None:
                cum = round(cum + gap, 2)
                gaps.append(gap)
            rows.append({"day": day, "account": ap, "book": bp, "gap": gap,
                         "cum": cum if gap is not None else None})
        a_total = _subject_stats({d["day"]: d["subjects"].get(acct) for d in self.days},
                                 cal, self._base_equity(acct, cal))
        b_total = _subject_stats({d["day"]: d["subjects"].get(book) for d in self.days},
                                 cal, self._base_equity(book, cal))
        gap_total = (round(a_total["pnl"] - b_total["pnl"], 2)
                     if a_total["pnl"] is not None and b_total["pnl"] is not None else None)
        se = _se(gaps) if gaps else None
        w.data = {
            "account": acct, "book": book,
            "account_total": a_total["pnl"], "book_total": b_total["pnl"],
            "gap_total": gap_total,
            "gap_band": round(1.96 * se * (len(gaps) ** 0.5), 2) if se else None,
            "rows": rows,
            "worst": sorted([r for r in rows if r["gap"] is not None],
                            key=lambda r: -abs(r["gap"]))[:5],
        }
        w.sub = "%s minus %s, session by session" % (self._label(acct), self._label(book))
        if gap_total is None:
            w.need(False, "a published pnl for both %s and %s on the same session" % (acct, book))
        return w

    # ------------------------------------------------------------------ near misses
    def _near_miss_widget(self, cal, source):
        w = Widget("perf.nearmiss", "Why we did not trade", "range",
                   asof=None, asof_source="the range's own sessions")
        by_day = {d["day"]: d for d in self.days}
        six, conditions, top, days_with = 0, {}, [], 0
        for day in cal:
            nm = (by_day.get(day) or {}).get("near_miss")
            if not nm:
                continue
            days_with += 1
            six += nm.get("six_of_seven") or 0
            for cond, n in (nm.get("by_condition") or {}).items():
                conditions[cond] = conditions.get(cond, 0) + (n or 0)
            for row in (nm.get("top") or [])[:5]:
                if isinstance(row, dict):
                    top.append({"day": day, "symbol": row.get("symbol"),
                                "rank": row.get("rank"), "failed": row.get("failed"),
                                "score": row.get("score")})
        if not days_with:
            w.need(False, "near_miss (six_of_seven, by_condition, top)",
                   "the engine writes near-miss events, but this source publishes none")
            w.note = ("Without near-miss records the page cannot say why a quiet session was "
                      "quiet, and it will not guess.")
            return w
        top.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0))
        w.data = {"six_of_seven": six, "by_condition": conditions, "top": top[:12],
                  "days_with": days_with, "days_in_range": len(cal)}
        w.sub = "%d names reached six of seven" % six
        return w

    # ------------------------------------------------------------------ data quality
    def _quality_widget(self, cal, source, last_day=None):
        w = Widget("perf.quality", "The data behind each session", "event",
                   asof=parse_when(last_day) if last_day else None,
                   asof_source="the last session in the range; each row carries its own date")
        by_day = {d["day"]: d for d in self.days}
        rows, bad, unknown, clean = [], 0, 0, 0
        for day in cal:
            q = (by_day.get(day) or {}).get("quality") or {}
            state = _quality_state(q)
            if state == "bad":
                bad += 1
            elif state == "clean":
                clean += 1
            else:
                unknown += 1
            rows.append({"day": day, "p95_ms": q.get("p95_ms"), "warn_ms": q.get("warn_ms"),
                         "minutes_untrusted": q.get("minutes_untrusted"),
                         "feed": q.get("feed"), "chain_ok": q.get("chain_ok"),
                         "state": state})
        w.data = {"rows": rows, "bad": bad, "unknown": unknown, "clean": clean,
                  "sessions": len(cal)}
        if not cal:
            w.empty = True
            w.note = "No session in this range, so there is no data to report on."
            return w
        if unknown == len(cal):
            w.need(False, "system.latency, data_source, chain.verified",
                   "this source publishes no per-session data-quality facts")
            w.note = ("Every session in this range is marked unknown rather than clean: the "
                      "page cannot see whether the data was good, so it will not imply it was.")
        return w


def build_performance(home, sessions=None, replay_dir=None, source="live", date_from=None,
                      date_to=None, subject=None, now=None, fixture=False, upto=None):
    return Performance(home, sessions=sessions, replay_dir=replay_dir, source=source,
                       date_from=date_from, date_to=date_to, subject=subject, now=now,
                       fixture=fixture, upto=upto).build()


# ------------------------------------------------------------------ index validation
def validate_index(doc, replay_dir=None):
    """Check an index against what this page reads, before a five-year run is spent on it.

    Errors are things that make the file unusable. Warnings are things that will draw as missing:
    the file is readable, but a column on the page will say so.
    """
    errors, warnings = [], []
    if not isinstance(doc, dict):
        return {"ok": False, "errors": ["the file is not a JSON object"], "warnings": []}
    if doc.get("schema") != INDEX_SCHEMA:
        errors.append("schema is %r; this page reads %r" % (doc.get("schema"), INDEX_SCHEMA))
    start = _num(doc.get("start_equity"))
    if start is None or start <= 0:
        errors.append("start_equity is missing or not a positive number")
    books = doc.get("books") or []
    if not isinstance(books, list) or not books:
        errors.append("books[] is missing or empty")
        books = []
    declared = []
    for b in books:
        if not isinstance(b, dict) or not b.get("id"):
            errors.append("a books[] entry has no id")
            continue
        declared.append(str(b["id"]))
        if _num(b.get("start_equity")) is None:
            warnings.append("books[%s] has no start_equity; it uses the file's" % b["id"])
        if b.get("kind") not in ("book", "account"):
            warnings.append("books[%s].kind is %r; it is drawn as a book" % (b["id"], b.get("kind")))
    days = doc.get("days") or []
    if not isinstance(days, list) or not days:
        errors.append("days[] is missing or empty")
        days = []
    seen_days, seen_books, no_r, no_risk, no_wins = set(), set(), 0, 0, 0
    absent_days = 0
    for row in days:
        if not isinstance(row, dict) or not is_day(row.get("day")):
            errors.append("a days[] row has no YYYY-MM-DD day")
            continue
        if row["day"] in seen_days:
            errors.append("day %s appears twice" % row["day"])
        seen_days.add(row["day"])
        recs = row.get("books")
        if not isinstance(recs, dict) or not recs:
            errors.append("%s has no books{}" % row["day"])
            continue
        # Every declared book has a row on every session: the replay's writer seeds an idle row
        # (pnl 0, trades 0) for a book that sat a session out, so a gap is a broken file rather
        # than a book that chose not to trade. A gap is what turns a range mean into a mean over a
        # subset while the page still prints the session count beside it.
        gap = [b for b in declared if b not in recs]
        if gap:
            absent_days += 1
            if absent_days <= 5:
                errors.append("%s has no row for %s; every declared book has a row on every "
                              "session (a book that sat the session out is pnl 0, trades 0)"
                              % (row["day"], ", ".join(gap)))
        for bid, rec in recs.items():
            seen_books.add(bid)
            if bid not in declared:
                warnings.append("day %s has book %r that books[] does not declare" % (row["day"], bid))
            if not isinstance(rec, dict) or _num(rec.get("pnl")) is None:
                errors.append("%s books[%s] has no numeric pnl" % (row["day"], bid))
                continue
            if _num(rec.get("trades")) is None:
                warnings.append("%s books[%s] has no trades" % (row["day"], bid))
            if _num(rec.get("r")) is None:
                no_r += 1
            if _num(rec.get("risk_sum")) is None and _num(rec.get("risk_mean")) is None:
                no_risk += 1
            if _num(rec.get("wins")) is None:
                no_wins += 1
    if absent_days > 5:
        errors.append("%d sessions in all are missing at least one declared book" % absent_days)
    for bid in declared:
        if bid not in seen_books:
            warnings.append("book %r is declared but has no day rows: it will show as missing"
                            % bid)
    if no_r:
        warnings.append("%d day-book rows have no r: the R column will say missing there" % no_r)
    if no_risk:
        warnings.append("%d day-book rows have no risk_sum: mean $ at risk will be missing there"
                        % no_risk)
    if no_wins:
        warnings.append("%d day-book rows have no wins: the win rate will be missing there" % no_wins)
    if not any(isinstance(r, dict) and r.get("near_miss") for r in days):
        warnings.append("no day carries near_miss: the 'why we did not trade' panel will be empty")
    if not any(isinstance(r, dict) and r.get("quality") for r in days):
        warnings.append("no day carries quality: every session will be marked data unknown")
    ds = str(doc.get("data_source") or "").lower()
    if ds != "sip":
        warnings.append("data_source is %r: the page will mark the whole view as synthetic"
                        % doc.get("data_source"))
    # The holdout: the page refuses to draw a real index without a boundary, refuses to cross it
    # while the seal says the rules are not final, and refuses to guess when its two copies
    # disagree. The check says the same thing up front, so a five-year run is not spent on a file
    # the page will not show.
    synthetic = bool(doc.get("synthetic")) or ds != "sip"
    ho = holdout_of(doc, replay_dir)
    if ho["conflict"]:
        errors.append(ho["conflict"])
    start = ho["start"]
    if ho["declared"] is not None and not is_day(ho["declared"]):
        errors.append("holdout.start is %r; it must be YYYY-MM-DD" % (ho["declared"],))
    if ho["declared_end"] is not None and not is_day(ho["declared_end"]):
        errors.append("holdout.end is %r; it must be YYYY-MM-DD" % (ho["declared_end"],))
    if not synthetic and not start and not ho["conflict"]:
        errors.append("no holdout boundary: holdout.start is null or absent, and a real run's "
                      "index must carry it, or the page refuses to draw it at all")
    top = doc.get("holdout") if isinstance(doc.get("holdout"), dict) else {}
    if top.get("unbounded"):
        # --no-holdout: the run replayed whatever it was given, the holdout included. Readable, and
        # never a result (docs/RULE-holdout.md item 1).
        warnings.append("holdout.unbounded is true: this run declared itself unbounded "
                        "(--no-holdout) and replayed whatever it was given, the holdout included; "
                        "it is not a result and nothing downstream may read it as one")
    # The one checker both sides run. It errors, not warns, on a session inside the window while
    # the seal does not say the rules are final: the page will refuse to draw those sessions, so a
    # file that carries them cannot be shown as a result, and a run that traded through its own
    # holdout has spent it. Sessions after the window are the forward test and are not an error.
    #
    # This one is not exempted for a synthetic file. The page does not enforce a window on a
    # synthetic run (it is not a result either way), but a file that declares a window and carries
    # sessions inside it is malformed whatever it is labelled, and the checker is the thing that
    # has to say so before a run is spent on it.
    if start and not ho["rules_final"] and seen_days:
        end = ho.get("end")
        inside = sorted(d for d in seen_days if d >= start and (end is None or d <= end))
        if inside:
            window = ("%s to %s" % (start, end)) if end else ("from %s onward" % start)
            listed = ", ".join(inside[:3])
            if len(inside) > 3:
                listed += " and %d more" % (len(inside) - 3)
            errors.append("%d session(s) lie inside the holdout window (%s) while the seal does "
                          "not say the rules are final: %s. The page refuses to draw those sessions, so this "
                          "file cannot be shown as a result, and a run that traded through its own "
                          "holdout has spent it. Two ways out, and only one of them is free: move "
                          "the window past the last session, or unseal the holdout with --unseal "
                          "and record why. Unsealing spends the holdout - it is the one look, the "
                          "page will then call every figure from the boundary a backtest, and no "
                          "later run gets the holdout back. Do not hand-edit rules_final: sealing "
                          "does not set it, so a hand-edited file says something the seal does not."
                          % (len(inside), window, listed))
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "sessions": len(seen_days), "books": declared,
            "holdout": {"start": start, "end": ho.get("end"),
                        "rules_final": bool(ho.get("rules_final")),
                        "window": ("%s to %s" % (start, ho["end"])) if start and ho.get("end")
                        else (("from %s onward" % start) if start else None)},
            "first_day": min(seen_days) if seen_days else None,
            "last_day": max(seen_days) if seen_days else None}
