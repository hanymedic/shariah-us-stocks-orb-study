#!/usr/bin/env python3
"""Paper-trading engine for the Friday 11 Dec 2026 session.

One invocation = one decision cycle. Driven by the agent's 5-minute wake schedule.
Paper account only (Alpaca paper-api). Long only, cash only, no margin, no shorting,
no options. Append-only, hash-chained logs written before any order is sent.
"""
import json
import os
import re
import sys
import time
import hashlib
import fcntl
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timezone, timedelta

# The data directory (log/, state.json, config.json, creds.json) defaults to this file's directory,
# exactly as the engine ran on 11 Dec 2026. PT_HOME points it elsewhere, so the code and a session's
# data can live apart (the repository keeps each session under sessions/<date>/).
BASE = os.environ.get("PT_HOME") or os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(BASE, "log")
STATE_PATH = os.path.join(BASE, "state.json")
CONFIG_PATH = os.path.join(BASE, "config.json")
CREDS_PATH = os.path.join(BASE, "creds.json")
LOCK_PATH = os.path.join(BASE, "engine.lock")
HEAD_PATH = os.path.join(LOG, "head.json")

TRADE_API = "https://paper-api.alpaca.markets"
DATA_API = "https://data.alpaca.markets"

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))  # EST in December


# ---------------------------------------------------------------- config/io
def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def now_et():
    return datetime.now(timezone.utc).astimezone(ET)


def stamp(dt=None):
    dt = dt or now_et()
    return dt.strftime("%Y-%m-%d %H:%M:%S ET")


def load_creds():
    c = load_json(CREDS_PATH, {})
    return c.get("username", ""), c.get("password", "")


# ---------------------------------------------------------------- http
def http(method, url, headers, body=None, timeout=20):
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers = dict(headers, **{"Content-Type": "application/json"})
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw}
        return e.code, payload
    except Exception as e:
        return 0, {"error": str(e)}


class Api:
    def __init__(self):
        self.kid, self.sec = load_creds()
        self.h = {
            "APCA-API-KEY-ID": self.kid,
            "APCA-API-SECRET-KEY": self.sec,
            "accept": "application/json",
        }

    def get(self, path, params=None, data=False):
        base = DATA_API if data else TRADE_API
        url = base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        return http("GET", url, self.h)

    def post(self, path, body):
        return http("POST", TRADE_API + path, self.h, body)

    def delete(self, path):
        return http("DELETE", TRADE_API + path, self.h)


# ---------------------------------------------------------------- append-only log
CHAIN_FILES = ("decisions.jsonl", "rejections.jsonl", "fills.jsonl", "shadow.jsonl",
               "system.jsonl", "equity.jsonl", "quotes.jsonl")

LAST_VERIFY_ERROR = None
LAST_VERIFY_RESTARTS = []
# Events that may start a new chain at genesis in the middle of a file. 11 Dec 2026, 13:29:40 ET:
# the six per-file chains were joined into one, and that record is the only legitimate restart.
CHAIN_BOUNDARY_EVENTS = frozenset({"chain_unified"})
# Market-data feed. "iex" is what the 11 Dec 2026 session used; the specification moves the
# Monday run to "sip" (Algo Trader Plus). main() sets it from config.json "data_feed".
DATA_FEED = "iex"


class ChainIntegrityError(RuntimeError):
    """A record does not hash to what it stores, or the chain does not join up."""


def _head():
    """The single chain head across every log file. One chain, so no log can be edited alone."""
    try:
        with open(HEAD_PATH) as f:
            return json.load(f).get("head", "genesis")
    except Exception:
        return "genesis"


def _last_hash(path):
    if not os.path.exists(path):
        return "genesis"
    last = ""
    with open(path) as f:
        for line in f:
            if line.strip():
                last = line
    if not last:
        return "genesis"
    try:
        return json.loads(last).get("hash", "genesis")
    except Exception:
        return "genesis"


def _head_doc(path=None):
    try:
        with open(path or HEAD_PATH) as f:
            doc = json.load(f)
            return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


def _count_records(path):
    if not os.path.exists(path):
        return 0
    with open(path) as f:
        return sum(1 for line in f if line.strip())


def append_log(name, rec):
    """Append one record. Each line carries the previous line's hash and its own,
    so any edit or deletion of an earlier line breaks the chain.

    head.json is the chain's manifest (spec 2.9): the single head, plus each file's record count
    and last hash under "files". A file cut short at its end leaves every remaining link intact,
    so without the manifest a deleted tail is invisible unless that file holds the head; with it,
    verify_chain compares every file with what the writer last recorded."""
    path = os.path.join(LOG, name)
    doc = _head_doc()
    prev = doc.get("head", "genesis")
    files = dict(doc.get("files") or {})
    rec = dict(rec)
    rec["prev"] = prev
    rec["ts_et"] = rec.get("ts_et") or stamp()
    rec["log"] = name
    blob = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    rec["hash"] = hashlib.sha256((prev + blob).encode()).hexdigest()[:16]
    before = files[name]["count"] if name in files else _count_records(path)
    with open(path, "a") as f:
        f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())
    files[name] = {"count": before + 1, "last": rec["hash"]}
    tmp = HEAD_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"head": rec["hash"], "at": rec["ts_et"], "file": name, "files": files}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, HEAD_PATH)
    return rec


def verify_chain(log_dir=None, strict=True):
    """Certify the log: RECOMPUTE every hash, then check that every record joins the chain.

    The previous version of this function only walked pointers: it looked each record up by the
    hash it carried and followed `prev` back to genesis. A record whose content had been edited,
    with its stored hash left untouched, still satisfied that walk, because nothing ever hashed the
    content again. The tool that certifies the log therefore certified nothing about the content.

    This version hashes every record again. For each line it rebuilds the record without its hash
    field, computes sha256(prev + record)[:16] exactly as append_log does, and compares that with
    the hash the line stores. Then it checks the joins: the head exists, no hash appears twice, and
    every record in every file is reachable, either from the head or by following `prev` back from
    its own file's last record. Anything unreachable is a record whose link was cut, which is what
    deleting or reordering a line looks like.

    On the first mismatch it fails loudly: the file, the line number, the hash the record stores
    and the hash its content actually produces. strict=True raises ChainIntegrityError;
    strict=False records the failure in LAST_VERIFY_ERROR and returns ok=False, which is what a
    running cycle uses so a broken log is reported without stopping trading.

    Returns (ok, records_in_head_chain, first_record).
    """
    global LAST_VERIFY_ERROR
    LAST_VERIFY_ERROR = None
    log_dir = log_dir or LOG

    def fail(detail):
        global LAST_VERIFY_ERROR
        LAST_VERIFY_ERROR = detail
        if strict:
            raise ChainIntegrityError(detail)
        return (False, 0, None)

    files = {}
    for name in CHAIN_FILES:
        path = os.path.join(log_dir, name)
        if not os.path.exists(path):
            continue
        rows = []
        with open(path) as f:
            for lineno, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception as e:
                    return fail(f"{name} line {lineno}: not a JSON record ({e})")
                stored = rec.get("hash")
                if not stored:
                    return fail(f"{name} line {lineno}: record carries no hash, so it cannot be verified")
                computed = recompute_hash(rec)
                if computed != stored:
                    return fail(
                        f"{name} line {lineno}: content does not match its hash. "
                        f"stored {stored}, recomputed {computed}, prev {rec.get('prev')}, "
                        f"ts {rec.get('ts_et')}, symbol {rec.get('symbol') or rec.get('sym')}")
                rows.append((lineno, rec))
        files[name] = rows

    if not files:
        return fail(f"no log files found in {log_dir}")

    index = {}
    for name, rows in files.items():
        for lineno, rec in rows:
            index.setdefault(rec["hash"], []).append((name, lineno))
    dupes = {h: v for h, v in index.items() if len(v) > 1}
    if dupes:
        h, where = next(iter(dupes.items()))
        return fail(f"hash {h} appears {len(where)} times: {where}")

    head = _head_for(log_dir)
    tips = {rows[-1][1]["hash"] for rows in files.values() if rows}
    if head not in tips:
        return fail(
            f"head {head} is not the last record of any log file; the newest record is one of {sorted(tips)}")

    # Every record must follow the line above it in its own file, unless its prev is a record that
    # lives in another file. The second case is real: from 13:29:40 ET on 11 Dec 2026 the six logs
    # shared one chain, so a record in one file can point at a record in another. The first case is
    # the ordinary one, and it is what makes a deleted or reordered line visible.
    restarts = []
    for name, rows in files.items():
        for i, (lineno, rec) in enumerate(rows):
            prev = rec.get("prev")
            if prev == "genesis":
                # A file's first record starts at genesis. A later record may also start at genesis
                # only where a chain boundary is itself a logged event (the 13:29:40 ET
                # chain_unified record on 11 Dec 2026). Each one is counted and named, so a
                # boundary is visible rather than silently permitted.
                if i > 0:
                    if rec.get("event") not in CHAIN_BOUNDARY_EVENTS:
                        return fail(
                            f"{name} line {lineno}: starts a new chain at genesis without being a logged "
                            f"chain boundary ({sorted(CHAIN_BOUNDARY_EVENTS)}); lines have been reordered "
                            f"or a record was inserted")
                    restarts.append({"file": name, "line": lineno, "ts_et": rec.get("ts_et"),
                                     "event": rec.get("event") or rec.get("kind")})
                continue
            if i == 0:
                loc = index.get(prev)
                if not loc:
                    return fail(f"{name} line {lineno}: prev {prev} is in no log file")
                if all(n == name for n, _ in loc):
                    return fail(f"{name} line {lineno}: first record of the file points inside the same file at {prev}")
                continue
            above = rows[i - 1][1]["hash"]
            if prev == above:
                continue
            loc = index.get(prev)
            if not loc:
                return fail(
                    f"{name} line {lineno}: prev {prev} is in no log file; the record it followed is gone "
                    f"(the line above it is {above})")
            if any(n == name for n, _ in loc):
                return fail(
                    f"{name} line {lineno}: prev {prev} points inside this file but is not the line above "
                    f"it ({above}); lines have been reordered or inserted")

    # The manifest in head.json (written since the 12 Dec 2026 audit): each file must still hold the
    # count and the last record the writer recorded. Logs written before it carry no "files" key.
    manifest = _head_doc(os.path.join(log_dir, "head.json")).get("files") or {}
    for name, want in manifest.items():
        rows = files.get(name, [])
        last = rows[-1][1]["hash"] if rows else None
        if len(rows) != want.get("count") or last != want.get("last"):
            return fail(
                f"{name}: head.json records {want.get('count')} records ending {want.get('last')}, "
                f"the file holds {len(rows)} ending {last}; records were removed or added after the writer")

    # A chain boundary names each file's head at the moment of the transition. Before it, each
    # file had a chain of its own, so deleting a file's last pre-boundary record broke no link:
    # nothing pointed at it. The boundary record is what still names it (audit finding 13).
    for r in restarts:
        rec = files[r["file"]][r["line"] - 1 - _blank_offset(files[r["file"]], r["line"])][1]
        for name, h in (rec.get("per_file_heads_at_transition") or {}).items():
            loc = [x for x in index.get(h, []) if x[0] == name]
            if not loc:
                return fail(
                    f"{r['file']} line {r['line']}: the chain boundary names {h} as the head of {name} at "
                    f"the transition, and {name} no longer holds it")
            rows = files.get(name, [])
            pos = next(i for i, (ln, x) in enumerate(rows) if x["hash"] == h)
            counted = ((rec.get("unprotected_window") or {}).get("records") or {}).get(name)
            if counted is not None and pos + 1 != counted:
                return fail(
                    f"{r['file']} line {r['line']}: the chain boundary counted {counted} records in {name} "
                    f"before the transition, the file now holds {pos + 1} up to {h}")

    def walk(start):
        seen, cur, dangling = [], start, None
        while cur and cur != "genesis":
            if cur not in index:
                dangling = cur
                break
            if cur in seen:
                return seen, cur          # a loop: the chain folds back on itself
            seen.append(cur)
            name, lineno = index[cur][0]
            cur = files[name][lineno - 1][1].get("prev")
        return seen, dangling

    head_chain, head_dangling = walk(head)
    if head_dangling:
        name, lineno = index[head_chain[-1]][0]
        return fail(
            f"{name} line {lineno} points at prev {head_dangling}, which is in no log file: "
            f"the record it followed was removed or rewritten")

    # Order and reachability. Walking back from the head gives every record of the single chain its
    # place. Inside each file those places must rise line by line: once records interleave across
    # files, a swapped pair inside one file still points at records in other files, so the line
    # checks above cannot see it. A record outside the head chain is legitimate only before a
    # logged chain boundary (the per-file chains of the morning of 11 Dec 2026).
    place = {h: n for n, h in enumerate(reversed(head_chain))}
    for name, rows in files.items():
        last_place, seen_head_chain = -1, False
        for lineno, rec in rows:
            p = place.get(rec["hash"])
            if p is None:
                if seen_head_chain or not restarts:
                    return fail(
                        f"{name} line {lineno}: record {rec['hash']} is not reachable from the head "
                        f"{head}; it was inserted, or the records after it were rewritten")
                continue
            seen_head_chain = True
            if p <= last_place:
                return fail(
                    f"{name} line {lineno}: record {rec['hash']} comes before the line above it in the "
                    f"chain; lines have been reordered")
            last_place = p

    if head_chain:
        _n, _l = index[head_chain[-1]][0]
        first = files[_n][_l - 1][1]
    else:
        first = None
    global LAST_VERIFY_RESTARTS
    LAST_VERIFY_RESTARTS = restarts
    return (True, len(head_chain), first)


def _blank_offset(rows, lineno):
    """rows hold (lineno, rec) with blank lines skipped; return how far lineno is from its index."""
    for i, (ln, _r) in enumerate(rows):
        if ln == lineno:
            return lineno - 1 - i
    return 0


def _head_for(log_dir):
    try:
        with open(os.path.join(log_dir, "head.json")) as f:
            return json.load(f).get("head", "genesis")
    except Exception:
        return "genesis"


def recompute_hash(rec):
    """The hash a record must carry: sha256(prev + record_without_hash)[:16], as append_log writes it."""
    r = dict(rec)
    r.pop("hash", None)
    blob = json.dumps(r, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(((r.get("prev") or "") + blob).encode()).hexdigest()[:16]


def verify_report(log_dir=None):
    """A full, non-raising integrity report: head, counts, per-file coverage, first failure."""
    log_dir = log_dir or LOG
    ok, n, first = verify_chain(log_dir, strict=False)
    files = {}
    total = 0
    for name in CHAIN_FILES:
        path = os.path.join(log_dir, name)
        if not os.path.exists(path):
            continue
        rows = [json.loads(x) for x in open(path) if x.strip()]
        total += len(rows)
        files[name] = {"records": len(rows),
                       "first": rows[0].get("ts_et") if rows else None,
                       "last": rows[-1].get("ts_et") if rows else None,
                       "last_hash": rows[-1].get("hash") if rows else None}
    return {"ok": bool(ok), "head": _head_for(log_dir), "records_in_head_chain": n,
            "total_records": total, "files": files,
            "chain_restarts": LAST_VERIFY_RESTARTS,
            "error": None if ok else LAST_VERIFY_ERROR}


# ---------------------------------------------------------------- market data
def get_clock(api):
    code, body = api.get("/v2/clock")
    return body if code == 200 else {}


def get_account(api):
    code, body = api.get("/v2/account")
    return body if code == 200 else {}


def get_positions(api):
    code, body = api.get("/v2/positions")
    return body if code == 200 and isinstance(body, list) else []


def get_snapshots(api, symbols):
    if not symbols:
        return {}
    code, body = api.get(
        "/v2/stocks/snapshots", {"symbols": ",".join(symbols), "feed": DATA_FEED}, data=True
    )
    return body if code == 200 and isinstance(body, dict) else {}


BARS_PAGE_LIMIT = 10000     # Alpaca's maximum per request for multi-symbol bars
BARS_MAX_PAGES = 50         # 500,000 bars: far beyond 190 symbols x 390 minutes (74,100)


def get_bars(api, symbols, start_iso):
    """1-minute bars since start_iso for every symbol, following next_page_token to the end.

    Alpaca's multi-symbol endpoint applies `limit` to the whole response, not to each symbol, sorts
    by symbol, and returns next_page_token for the rest. Until the 12 Dec 2026 audit this function
    asked for limit=1000 and read one page. On 11 Dec the six-symbol watchlist crossed 1,000 bars
    at about 11:22 ET, and from then on the symbols late in the alphabet stopped getting new bars:
    TSLA from 11:22, NVDA 11:36, NFLX 11:57, GOOGL 13:43, AVGO 15:08 (rejection records with the
    same orh/vwap/ema9 cycle after cycle). With 100 symbols the first page would end before 09:40.

    A page that fails is logged to system.jsonl as bars_page_failed and the bars gathered so far are
    returned; compute_signal's staleness guard then refuses to score a symbol whose last bar is old.
    """
    if not symbols:
        return {}
    params = {
        "symbols": ",".join(symbols),
        "timeframe": "1Min",
        "start": start_iso,
        "limit": BARS_PAGE_LIMIT,
        "adjustment": "raw",
        "feed": DATA_FEED,
        "sort": "asc",
    }
    out, token, pages = {}, None, 0
    while pages < BARS_MAX_PAGES:
        q = dict(params, page_token=token) if token else params
        code, body = api.get("/v2/stocks/bars", q, data=True)
        pages += 1
        if code != 200 or not isinstance(body, dict):
            try:
                append_log("system.jsonl", {"event": "bars_page_failed", "page": pages, "code": code,
                                            "symbols": len(symbols),
                                            "symbols_with_bars": len(out),
                                            "detail": str(body)[:200]})
            except Exception:
                pass
            break
        for sym, rows in (body.get("bars") or {}).items():
            out.setdefault(sym, []).extend(rows or [])
        token = body.get("next_page_token")
        if not token:
            break
    else:
        try:
            append_log("system.jsonl", {"event": "bars_page_failed", "page": pages, "code": "max_pages",
                                        "symbols": len(symbols), "symbols_with_bars": len(out)})
        except Exception:
            pass
    return out


def ema(values, period):
    if not values:
        return None
    k = 2.0 / (period + 1.0)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def quote_prices(snap):
    """Best available live price: ask for buys, bid for sells, last trade as fallback."""
    q = (snap or {}).get("latestQuote") or {}
    t = (snap or {}).get("latestTrade") or {}
    ask = q.get("ap") or 0
    bid = q.get("bp") or 0
    last = t.get("p") or (snap or {}).get("dailyBar", {}).get("c") or 0
    if not ask:
        ask = last
    if not bid:
        bid = last
    return {"ask": ask, "bid": bid, "last": last, "quote_ts": q.get("t") or t.get("t") or ""}


def quote_check(snap, cfg, now=None):
    """Is the live quote fit to decide on? Returns (valid, spread_pct, reason).

    quote_prices falls back to the last trade when the bid or the ask is missing, which is right
    for a mark but wrong for a spread: a halted name, or one whose quote dropped out, read as
    bid = ask = last, a spread of 0.000%, and passed c7. An inverted quote (bid above ask) gave a
    negative spread and passed too. Neither is a tradeable market (reported by the second code
    review, 11 Dec 2026, T28-T30). The quote is valid only when both sides are present, the ask is
    not below the bid, the spread is inside max_spread_pct, and, when `now` is given, the quote is
    no older than max_quote_age_sec (60 s by default)."""
    q = (snap or {}).get("latestQuote") or {}
    try:
        bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
    except Exception:
        bid, ask = 0.0, 0.0
    if bid <= 0 or ask <= 0:
        return False, None, "no_quote"
    if ask < bid:
        return False, round((ask - bid) / ((ask + bid) / 2) * 100, 3), "crossed_quote"
    spread = (ask - bid) / ((ask + bid) / 2) * 100
    if now is not None and q.get("t"):
        try:
            age = (now - parse_iso(q["t"])).total_seconds()
            if age > float(cfg.get("max_quote_age_sec", 60)):
                return False, round(spread, 3), "quote_stale"
        except Exception:
            pass
    if spread > float(cfg.get("max_spread_pct", 0.3)):
        return False, round(spread, 3), "spread_wide"
    return True, round(spread, 3), "ok"


def day_change(snap):
    d = (snap or {}).get("dailyBar") or {}
    p = (snap or {}).get("prevDailyBar") or {}
    try:
        return round((d["c"] / p["c"] - 1) * 100, 2)
    except Exception:
        return None


def session_vwap(snap):
    d = (snap or {}).get("dailyBar") or {}
    vw = d.get("vw")
    try:
        return float(vw) if vw else None
    except Exception:
        return None


# ---------------------------------------------------------------- signals
COND_LABELS = {
    "c1": "اختراق قناة الافتتاح وإغلاق شمعة فوقه",
    "c2": "فوق متوسط الجلسة VWAP",
    "c3": "فوق المتوسط القصير EMA9",
    "c4": "شمعة خضراء",
    "c5": "فوليوم أعلى من المعتاد (مقارنة بنفس الدقيقة آخر 20 جلسة)",
    "c6": "أقوى من QQQ",
    "c7": "سبريد ضيق",
}
# Gates that are not one of the seven conditions but still stop an entry. They are reported in
# `fail` beside the conditions so the rejection log says why, and the score stays out of 7.
GATE_LABELS = {
    "data_stale": "بيانات الشموع قديمة: آخر شمعة مكتملة أقدم من الحد المسموح",
    "no_quote": "مفيش سعر عرض أو طلب حقيقي (السهم موقوف أو السعر مقطوع)",
    "crossed_quote": "سعر الطلب أعلى من سعر العرض: السعر مقلوب ومش صالح",
    "quote_stale": "السعر قديم: آخر تحديث أقدم من الحد المسموح",
}


VOL_BASE = {}   # symbol -> {"HH:MM": average volume of that same minute over the prior 20 sessions}


def load_vol_baseline(api, symbols, today, cfg):
    """Same-minute 20-session average volume per symbol, IEX on both sides, cached per session."""
    global VOL_BASE
    path = os.path.join(BASE, "vol_base.json")
    cache = load_json(path, {}) or {}
    if cache.get("date") == today and all(s in (cache.get("base") or {}) for s in symbols):
        VOL_BASE = cache["base"]
        return VOL_BASE
    look = int(cfg.get("vol_lookback_days", 20))
    feed = cfg.get("data_feed", "iex")
    start = (now_et() - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = now_et().strftime("%Y-%m-%dT00:00:00Z")
    base = {}
    for sym in symbols:
        rows, token = [], None
        while True:
            params = {"timeframe": "1Min", "start": start, "end": end, "feed": feed,
                      "limit": 10000, "adjustment": "raw"}
            if token:
                params["page_token"] = token
            code, r = api.get("/v2/stocks/%s/bars" % sym, params, data=True)
            if code != 200:
                break
            rows += (r or {}).get("bars") or []
            token = (r or {}).get("next_page_token")
            if not token:
                break
        per = {}
        for b in rows:
            t = bar_dt(b)
            if not t:
                continue
            hh = t.strftime("%H:%M")
            if not ("09:30" <= hh <= "15:59"):
                continue
            per.setdefault(hh, {}).setdefault(t.strftime("%Y-%m-%d"), []).append(float(b.get("v") or 0))
        base[sym] = {}
        for hh, byday in per.items():
            days = sorted(byday)[-look:]
            vals = [v for d in days for v in byday[d]]
            if vals:
                base[sym][hh] = sum(vals) / len(vals)
        append_log("system.jsonl", {"event": "vol_baseline", "symbol": sym, "minutes": len(base[sym]),
                                    "sessions": look, "feed": feed})
    save_json(path, {"date": today, "base": base})
    VOL_BASE = base
    return base


def shadow_payload(st, equity):
    """Shadow trades for the portal: what the passed-over signals would have done."""
    closed = st.get("shadow_closed") or []
    open_ = st.get("shadow") or []
    realized = sum(float(c.get("pnl") or 0) for c in closed)
    real_closed = sum(float(c.get("pnl") or 0) for c in (st.get("closed") or []))
    return {
        "count": len(closed) + len(open_),
        "closed_count": len(closed),
        "open_count": len(open_),
        "realized": round(realized, 2),
        "wins": sum(1 for c in closed if float(c.get("pnl") or 0) > 0),
        "reconstructed_count": sum(1 for c in closed if c.get("reconstructed")) + sum(1 for r in open_ if r.get("reconstructed")),
        "losses": sum(1 for c in closed if float(c.get("pnl") or 0) <= 0),
        "open": [{"symbol": r["symbol"], "qty": r["qty"], "entry": round(r["entry"], 2),
                  "stop": r["stop"], "target": r["target"], "t_in": r["t_in"],
                  "reconstructed": bool(r.get("reconstructed"))} for r in open_[-6:]],
        "closed": [{"symbol": c["symbol"], "qty": c["qty"], "entry": round(c["entry"], 2),
                    "exit": round(c["exit"], 2), "pnl": c["pnl"], "rule": c.get("rule"),
                    "t_in": c["t_in"], "t_out": c.get("t_out"),
                    "reconstructed": bool(c.get("reconstructed"))} for c in closed[-12:]],
        "real_pnl": round(real_closed, 2),
        "unlimited_pnl": round(real_closed + realized, 2),
        "cap_effect": round(-realized, 2),
    }


def count_rejections_today():
    """Number of rejected signals logged for today's session (one record per stock per check)."""
    path = os.path.join(LOG, "rejections.jsonl")
    if not os.path.exists(path):
        return 0
    today = now_et().strftime("%Y-%m-%d")
    n = 0
    with open(path) as f:
        for line in f:
            if line.strip() and ('"ts_et":"%s' % today) in line:
                n += 1
    return n


def count_rej(st, keys):
    rc = st.setdefault("rej_counts", {})
    for k in keys or []:
        rc[k] = int(rc.get(k, 0)) + 1


def parse_iso(s):
    """Parse an API timestamp that may carry 1-9 fractional digits, which fromisoformat rejects.

    Python 3.11 accepts any number of fractional digits; 3.10 accepts only 3 or 6, so a timestamp
    with one digit or nine (Alpaca sends nine) raised there. The fractional part is normalised to
    six digits, which both accept. This changes no recorded data and no decision: it is the same
    instant, parsed on the interpreter Ubuntu 22.04 ships.
    """
    t = str(s or "").strip().replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", t)
    if m:
        frac = m.group(2) or ""
        if frac:
            frac = (frac + "000000")[:7]
        t = m.group(1) + frac + (m.group(3) or "")
    return datetime.fromisoformat(t)


def bar_dt(b):
    try:
        return parse_iso(b["t"]).astimezone(ET)
    except Exception:
        return None


def completed_bars(rows, now):
    out = []
    for b in rows:
        t = bar_dt(b)
        if t is None:
            continue
        if (now - t).total_seconds() < 60:
            continue
        out.append((t, b))
    return out


def compute_signal(symbol, snap, rows, now, qqq_gain, cfg):
    """Opening-range breakout with confirmation, on 1-minute candles.

    All seven must hold at the same moment:
      c1 broke the 09:30-09:35 opening-range high AND the last 1-minute candle closed above it
      c2 price above session VWAP
      c3 price above EMA9 on the 1-minute
      c4 the candle is green
      c5 the last candle's volume >= volume_mult (1.5) x the same minute's average over the
         previous 20 sessions (VOL_BASE, from load_vol_baseline)
      c6 the stock's gain from the open is greater than QQQ's
      c7 bid-ask spread <= max_spread_pct (0.30% in config.json)

    One gate sits outside the seven: data_stale. The last completed candle must have closed within
    max_bar_age_sec (180 s by default). Otherwise the bar feed stopped delivering this symbol, as it
    did on 11 Dec 2026 when the bars request was truncated, and the conditions would be read off a
    candle that is minutes old. The symbol is then not ready, whatever its score.
    """
    out = {"symbol": symbol, "signal": "no data", "detail": "", "score": 0, "of": 7,
           "cond": {}, "fail": [], "ready": False, "fail_ar": ""}
    px = quote_prices(snap)
    out.update({"price": px["last"], "quote": px["last"], "ask": px["ask"], "bid": px["bid"],
                "quote_ts": px["quote_ts"]})
    bars = completed_bars(rows, now)
    if not bars:
        out["detail"] = "no completed bars yet"
        return out

    orh = orl = None
    for t, b in bars:
        if t.hour == 9 and 30 <= t.minute < 35:
            h = float(b["h"])
            l = float(b["l"])
            orh = h if orh is None else max(orh, h)
            orl = l if orl is None else min(orl, l)

    closes = [float(b["c"]) for _, b in bars]
    last_t, last = bars[-1]
    last_c = float(last["c"])
    last_o = float(last["o"])
    last_v = float(last.get("v") or 0)
    period = int(cfg.get("ema_period", 9))
    e9 = ema(closes[-40:], period) if len(closes) >= period else None
    vwap = session_vwap(snap)
    dbar = snap.get("dailyBar") or {}
    day_open = float(dbar.get("o") or 0)
    live_px = px["last"] or last_c
    stock_gain = (live_px / day_open - 1) * 100 if day_open else None
    q_ok, q_spread, q_why = quote_check(snap, cfg, now)
    spread = q_spread
    vol_base = (VOL_BASE.get(symbol) or {}).get(last_t.strftime("%H:%M"))
    vol_med = vol_base or 0
    vol_ratio = round(last_v / vol_base, 2) if vol_base else None

    c1 = orh is not None and last_c > orh and (px["ask"] or live_px) > orh
    c2 = vwap is not None and live_px > vwap
    c3 = e9 is not None and live_px > e9
    c4 = last_c > last_o
    c5 = vol_base is not None and last_v >= float(cfg.get("volume_mult", 1.5)) * vol_base
    c6 = stock_gain is not None and qqq_gain is not None and stock_gain > qqq_gain
    c7 = spread is not None and 0 <= spread <= float(cfg.get("max_spread_pct", 0.3))
    cond = {"c1": bool(c1), "c2": bool(c2), "c3": bool(c3), "c4": bool(c4),
            "c5": bool(c5), "c6": bool(c6), "c7": bool(c7)}
    score = sum(1 for v in cond.values() if v)
    fail = [k for k, v in cond.items() if not v]
    out.update({
        "cond": cond, "score": score, "fail": fail, "ready": score == 7,
        "orh": round(orh, 2) if orh else None, "orl": round(orl, 2) if orl else None,
        "vwap": round(vwap, 2) if vwap else None, "ema9": round(e9, 2) if e9 else None,
        "ema_period": period,
        "day_open": round(day_open, 2) if day_open else None,
        "stock_gain": round(stock_gain, 2) if stock_gain is not None else None,
        "qqq_gain": round(qqq_gain, 2) if qqq_gain is not None else None,
        "spread_pct": round(spread, 3) if spread is not None else None,
        "bar_t": last_t.strftime("%H:%M"), "bar_o": round(last_o, 2), "bar_c": round(last_c, 2),
        "bar_v": last_v, "vol_base": round(vol_base, 1) if vol_base else None,
        "vol_ref_minute": last_t.strftime("%H:%M"), "vol_ratio": vol_ratio,
    })
    bar_age = (now - (last_t + timedelta(seconds=60))).total_seconds()
    max_age = float(cfg.get("max_bar_age_sec", 180))
    out["bar_age_sec"] = round(bar_age, 1)
    if bar_age > max_age:
        fail = fail + ["data_stale"]
    if q_why in ("no_quote", "crossed_quote", "quote_stale"):
        fail = fail + [q_why]
    if len(fail) > len([k for k, v in cond.items() if not v]):
        out["fail"] = fail
        out["ready"] = False
    out["quote_check"] = q_why
    labels = dict(COND_LABELS, **GATE_LABELS)
    out["signal"] = "LONG SETUP" if out["ready"] else (
        "NO VALID DATA" if set(fail) & set(GATE_LABELS) else "%d/7" % score)
    out["detail"] = "all seven met" if out["ready"] else "missing: " + "; ".join(labels.get(k, k) for k in fail)
    out["fail_ar"] = "، ".join(labels.get(k, k) for k in fail)
    return out


def session_open_iso(day):
    """09:30 New York time on `day` (YYYY-MM-DD) as ISO-8601 with the right UTC offset.

    The cycle used f"{today}T09:30:00-05:00". That is right from November to March only; under
    daylight saving New York is -04:00, and the bars request would start at 10:30 local, after the
    opening range it is meant to measure."""
    y, m, d = (int(x) for x in day.split("-"))
    return datetime(y, m, d, 9, 30, tzinfo=ET).isoformat()


# ---------------------------------------------------------------- orders
def submit_market(api, symbol, side, qty, tag):
    coid = f"{tag}-{symbol}-{int(time.time()*1000)}"
    body = {
        "symbol": symbol,
        "qty": str(int(qty)),
        "side": side,
        "type": "market",
        "time_in_force": "day",
        "client_order_id": coid,
        "extended_hours": False,
    }
    code, resp = api.post("/v2/orders", body)
    return code, resp, coid


def cancel_and_confirm(api, order_id, tries=12, delay=0.5):
    """Cancel one order and wait until the broker confirms a terminal status."""
    code, body = api.delete(f"/v2/orders/{order_id}")
    if code not in (200, 204):
        append_log("system.jsonl", {"event": "cancel_failed", "order_id": order_id,
                                    "http": code, "resp": str(body)[:200]})
        return None
    terminal = ("canceled", "filled", "rejected", "expired", "done_for_day")
    for _ in range(tries):
        c, o = api.get(f"/v2/orders/{order_id}")
        if c == 200 and o.get("status") in terminal:
            append_log("system.jsonl", {"event": "cancel_confirmed", "order_id": order_id,
                                        "status": o.get("status"), "filled_qty": o.get("filled_qty")})
            return o
        time.sleep(delay)
    c, o = api.get(f"/v2/orders/{order_id}")
    append_log("system.jsonl", {"event": "cancel_unconfirmed", "order_id": order_id,
                                "status": (o or {}).get("status")})
    return None


def _with_classification(rec):
    """Every exit row carries its classification at the source, so no artefact has to infer it later."""
    try:
        import exits as _exits
        rec["classification"], rec["classification_evidence"] = _exits.classify(rec)
    except Exception:
        pass
    return rec


def record_cancel_filled(st, p, o):
    """A cancel that comes back `filled` is an execution, not a cancellation.

    11 Dec 2026, 15:50:54 ET: the flatten sent a cancel for the MSFT sell, Alpaca answered
    `filled`, the caller counted it as cancelled, and the exit never reached fills.jsonl,
    the blotter or the closed list. It was repaired by hand at 15:51:05. This records it here.
    """
    sym = p.get("symbol")
    side = (p.get("side") or "").lower()
    qf = float(o.get("filled_qty") or p.get("qty") or 0)
    px = float(o.get("filled_avg_price") or 0)
    if qf < 1 or not px:
        append_log("decisions.jsonl", {"kind": "cancel_returned_filled_unrecordable", "symbol": sym,
                                       "order_id": p.get("order_id"), "filled_qty": qf, "fill": px})
        return None
    append_log("fills.jsonl", {"order_id": p.get("order_id"), "symbol": sym, "side": side,
                               "qty": qf, "fill": px, "reconciled": True,
                               "source": "cancel_returned_filled",
                               "client_order_id": p.get("client_order_id", "")})
    if side == "buy":
        st.setdefault("entries", {})[sym] = {"stop": p.get("sl"), "target": p.get("tp"), "entry": px}
        st.setdefault("blotter", []).append({
            "t": stamp(), "sym": sym, "side": "BUY", "qty": int(qf), "px": round(px, 2),
            "sl": p.get("sl"), "tp": p.get("tp"), "pnl": None, "code": "entry",
            "ar": p.get("ar", ""), "reason": p.get("reason", "entry filled before the cancel")})
    else:
        entry_px = float(p.get("entry") or 0)
        pnl = (px - entry_px) * qf if entry_px else 0.0
        st["realized"] = float(st.get("realized") or 0) + pnl
        st.setdefault("closed", []).append({"symbol": sym, "qty": int(qf), "entry": entry_px,
                                            "exit": px, "pnl": round(pnl, 2),
                                            "reason": p.get("reason", "exit filled before the cancel"),
                                            "ts_et": stamp()})
        st.setdefault("blotter", []).append(_with_classification({
            "t": stamp(), "sym": sym, "side": "SELL", "qty": int(qf), "px": round(px, 2),
            "sl": None, "tp": None, "pnl": round(pnl, 2), "code": p.get("code") or "time",
            "ar": p.get("ar", ""), "reason": p.get("reason", "exit filled before the cancel")}))
        st.get("entries", {}).pop(sym, None)
        start_cooldown(st, sym, o.get("filled_at"), now_et())
        if p.get("code") == "stop":
            mark_stopped(st, sym)
    append_log("decisions.jsonl", {"kind": "cancel_returned_filled", "symbol": sym, "side": side,
                                   "qty": qf, "fill": px, "order_id": p.get("order_id"),
                                   "note": "the order had already filled when the cancel was sent; recorded as an execution"})
    p["fill"] = px
    p["filled"] = True
    return px


def start_cooldown(st, sym, filled_at=None, now=None):
    """Start the 30-minute no-entry window for sym from its exit.

    Until the 12 Dec 2026 audit only sell_all's immediate-fill path set it. An exit recorded on the
    next cycle (reconciled) or found when a cancel came back `filled` left no cooldown, so the
    symbol could be bought again a minute later. The window runs from the broker's filled_at
    when it is given, else from the cycle that recorded the exit."""
    t = None
    if filled_at:
        try:
            t = parse_iso(filled_at).astimezone(ET)
        except Exception:
            t = None
    t = t or now or now_et()
    st.setdefault("blocked", {})[sym] = t.strftime("%H:%M")


def deployed_notional(positions, st, snaps):
    """Money at work: held positions at market, plus buys still working at the current ask.
    A working buy counts at its full planned size, so a partly filled one is counted twice for the
    filled part: the cap errs on the side of deploying less."""
    total = sum(abs(float(p.get("market_value") or 0)) for p in positions or [])
    for x in st.get("pending") or []:
        if (x.get("side") or "").lower() != "buy":
            continue
        px = quote_prices(snaps.get(x.get("symbol"), {}))["ask"] or float(x.get("ask") or 0)
        total += float(x.get("qty") or 0) * float(px or 0)
    return total


def mark_stopped(st, sym):
    """No re-entry today after a real stop. Recorded when the stop has executed, not when it was
    decided: the ban used to be written before the sell was even sent."""
    st.setdefault("stopped", [])
    if sym not in st["stopped"]:
        st["stopped"].append(sym)


def cancel_all_working(api, st, cfg, why, attempts=2):
    """Cancel every working order and wait for the broker to confirm, before anything is closed.

    Used at the flat time (since 11 Dec 13:21 ET) and, since the 12 Dec 2026 audit, by the daily
    stop. A cancel the broker does not confirm is sent once more; an order that is still not
    confirmed stays on the pending list and is logged. A cancel that comes back `filled` is an
    execution and is recorded as one; a partial buy is settled on what filled."""
    before = list(st.get("pending") or [])
    left = []
    for p in before:
        oc = None
        for _ in range(max(1, attempts)):
            oc = cancel_and_confirm(api, p["order_id"])
            if oc is not None:
                break
        if oc is None:
            left.append(p)
        elif oc.get("status") == "filled":
            record_cancel_filled(st, p, oc)
        elif (p.get("side") or "").lower() == "buy":
            settle_partial_buy(api, st, p, oc, cfg)
    st["pending"] = left
    append_log("decisions.jsonl", {"kind": "flat_cancel_all" if why == "flat_by" else "cancel_all_working",
                                   "why": why, "pending_before": len(before), "still_pending_after": len(left)})
    return left


def settle_partial_buy(api, st, p, o, cfg):
    """A buy that will not complete: keep what filled, and anchor the levels on the average fill."""
    sym = p["symbol"]
    qf = float((o or {}).get("filled_qty") or 0)
    px = float((o or {}).get("filled_avg_price") or 0)
    if qf < 1 or not px:
        append_log("decisions.jsonl", {"kind": "entry_partial_settled", "symbol": sym,
                                       "planned_qty": p.get("qty"), "filled_qty": qf,
                                       "action": "remainder cancelled, nothing filled"})
        return None
    sl = round(px * (1 - float(cfg["stop_loss_pct"]) / 100.0), 2)
    tp = round(px * (1 + float(cfg["take_profit_pct"]) / 100.0), 2)
    old_sl, old_tp = p.get("sl"), p.get("tp")
    st.setdefault("entries", {})[sym] = {"stop": sl, "target": tp, "entry": px,
                                          "ask": p.get("ask"), "settled_partial": True}
    ev = list(p.get("ev") or []) + [
        f"تنفيذ جزئي: اتلغى الباقي، واتنفذ {int(qf)} سهم بمتوسط {px:.2f} — الستوب والهدف اتحسبوا من متوسط التنفيذ مش من سعر القرار (قرار المستخدم 13:21)",
        f"الستوب بقى {sl:.2f} بدل {old_sl} والهدف بقى {tp:.2f} بدل {old_tp}"]
    st.setdefault("blotter", []).append({
        "t": stamp(), "sym": sym, "side": "BUY", "qty": int(qf), "px": round(px, 2),
        "signal_price": p.get("signal_price"), "ask": p.get("ask"),
        "sl": sl, "tp": tp, "pnl": None, "code": "entry_partial", "ar": p.get("ar", ""), "ev": ev,
        "reason": "partial fill settled: remainder cancelled, stop and target recomputed from the average fill"})
    append_log("decisions.jsonl", {"kind": "entry_partial_settled", "symbol": sym,
                                   "planned_qty": p.get("qty"), "filled_qty": int(qf), "avg_fill": px,
                                   "stop_from": old_sl, "stop_to": sl, "target_from": old_tp, "target_to": tp,
                                   "rule": "user decision 13:21 ET: a partial buy does not stay working; levels anchor on the average fill"})
    return {"qty": qf, "px": px, "sl": sl, "tp": tp}


def await_fill(api, order_id, tries=10, delay=1.0):
    for _ in range(tries):
        code, o = api.get(f"/v2/orders/{order_id}")
        if code == 200 and o.get("status") in ("filled", "partially_filled", "canceled", "rejected", "expired"):
            return o
        time.sleep(delay)
    code, o = api.get(f"/v2/orders/{order_id}")
    return o if code == 200 else {}


# ---------------------------------------------------------------- cycle
def acquire_lock():
    """One engine instance at a time. A second instance exits without touching state or orders."""
    f = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


def main():
    os.makedirs(LOG, exist_ok=True)
    lock = acquire_lock()
    if lock is None:
        try:
            holder = open(LOCK_PATH).read().strip()
        except Exception:
            holder = ""
        # Not on the chain: the holder may be between reading the head and writing its record, and a
        # second writer would fork the chain. A plain side file keeps the evidence instead.
        try:
            with open(os.path.join(BASE, "lock_skips.log"), "a") as f:
                f.write("%s pid %s skipped: another engine instance holds the lock (holder %s)\n"
                        % (stamp(), os.getpid(), holder))
        except Exception:
            pass
        print(json.dumps({"ok": True, "skipped": "another engine instance holds the lock", "holder_pid": holder}))
        return
    cfg = load_json(CONFIG_PATH, {})
    global DATA_FEED
    DATA_FEED = cfg.get("data_feed", DATA_FEED)
    api = Api()
    now = now_et()
    today = now.strftime("%Y-%m-%d")
    start_capital = float(cfg.get("start_capital", 100000))
    st = load_json(STATE_PATH, {}) or {}
    if st.get("session_date") != today:
        st = {
            "session_date": today,
            "start_capital": start_capital,
            "halted": False,
            "realized": 0.0,
            "closed": [],
            "entries": {},
            "blotter": [],
            "cycles": 0,
            "pending": [],
        }
        save_json(os.path.join(LOG, "curve.json"), [])

    clock = get_clock(api)
    acct = get_account(api)
    if not acct:
        append_log("system.jsonl", {"event": "account_unavailable"})
        print(json.dumps({"ok": False, "error": "account unavailable"}))
        return

    equity = float(acct.get("equity") or 0)
    cash = float(acct.get("cash") or 0)
    positions = get_positions(api)
    held = {p["symbol"]: p for p in positions}
    watch = cfg.get("watchlist", [])

    # ---- reconcile any order still working from the previous cycle
    still_pending = []
    for p in st.get("pending", []):
        code, o = api.get(f"/v2/orders/{p['order_id']}")
        if code != 200 or not isinstance(o, dict):
            # The status could not be read. That says nothing about the order, which may be filling
            # right now; cancelling it on a failed GET (the old behaviour for buys) acts on no evidence.
            # Keep it working and read it again next cycle.
            append_log("system.jsonl", {"event": "order_status_unavailable", "order_id": p["order_id"],
                                        "symbol": p["symbol"], "side": p["side"], "http": code,
                                        "action": "kept pending; read again next cycle"})
            still_pending.append(p)
            continue
        if o.get("status") == "filled":
            px = float(o.get("filled_avg_price") or 0)
            append_log(
                "fills.jsonl",
                {"order_id": p["order_id"], "symbol": p["symbol"], "side": p["side"],
                 "qty": float(o.get("filled_qty") or p["qty"]), "planned_qty": p.get("qty"), "fill": px,
                 "reconciled": True, "client_order_id": p.get("client_order_id", "")},
            )
            qf = float(o.get("filled_qty") or p["qty"])
            if p["side"] == "buy":
                st.setdefault("entries", {})[p["symbol"]] = {"stop": p.get("sl"), "target": p.get("tp"), "entry": px}
                st.setdefault("blotter", []).append({
                    "t": stamp(), "sym": p["symbol"], "side": "BUY", "qty": int(qf), "px": round(px, 2),
                    "sl": p.get("sl"), "tp": p.get("tp"), "pnl": None, "code": "entry", "ar": p.get("ar", ""),
                    "reason": p.get("reason", "reconciled entry")})
            else:
                entry_px = float(p.get("entry") or 0)
                pnl = (px - entry_px) * qf if entry_px else 0.0
                st["realized"] = float(st.get("realized") or 0) + pnl
                st.setdefault("closed", []).append({"symbol": p["symbol"], "qty": int(qf), "entry": entry_px,
                                                    "exit": px, "pnl": round(pnl, 2),
                                                    "reason": p.get("reason", "reconciled exit"), "ts_et": stamp()})
                st.setdefault("blotter", []).append(_with_classification({
                    "t": stamp(), "sym": p["symbol"], "side": "SELL", "qty": int(qf), "px": round(px, 2),
                    "sl": None, "tp": None, "level": p.get("level"), "pnl": round(pnl, 2),
                    "code": p.get("code") or "reconciled", "exit_validity": p.get("exit_validity"),
                    "ar": p.get("ar", ""), "reason": p.get("reason", "reconciled exit")}))
                st.get("entries", {}).pop(p["symbol"], None)
                # the 30-minute cooldown runs from the exit, however the exit came to be recorded
                start_cooldown(st, p["symbol"], o.get("filled_at"), now)
                if p.get("code") == "stop":
                    mark_stopped(st, p["symbol"])
            p["fill"] = px
            p["filled"] = True
        elif o.get("status") in ("canceled", "rejected", "expired"):
            append_log("fills.jsonl", {"order_id": p["order_id"], "symbol": p["symbol"],
                                       "side": p["side"], "status": o.get("status"), "reconciled": True})
        else:
            # condition 2: a partial buy does not stay working. Cancel the remainder, keep what filled.
            if p.get("side") == "buy":
                oc = cancel_and_confirm(api, p["order_id"])
                if oc is not None:
                    settle_partial_buy(api, st, p, oc, cfg)
                    p["settled"] = True
                else:
                    still_pending.append(p)
            else:
                still_pending.append(p)
    st["pending"] = still_pending

    # ---- hard daily stop
    stop_level = start_capital * (1 - float(cfg.get("daily_stop_pct", 2.0)) / 100.0)
    if equity <= stop_level and not st.get("halted"):
        st["halted"] = True
        append_log("decisions.jsonl", {"kind": "daily_stop", "equity": equity,
                                       "level": round(stop_level, 2),
                                       "action": "liquidate all, stop trading for the day"})
    if st.get("halted"):
        if st.get("pending"):
            # Working orders go first: a working buy can fill after the liquidation and leave a
            # position open on a halted day; a working sell would double the sale.
            cancel_all_working(api, st, cfg, "daily_stop")
            positions = get_positions(api)
            held = {p["symbol"]: p for p in positions}
        for sym, p in held.items():
            sell_all(api, st, sym, p, "daily stop hit - flatten", code="daily_stop",
                     ar=ar_sell("daily_stop", float(p.get("avg_entry_price") or 0)),
                     ev=[f"القاعدة اللي اشتغلت: وقف اليوم، حقوق الملكية {equity:,.2f} نزلت تحت {stop_level:,.2f}",
                         "القاعدة: تصفية كل المراكز وإيقاف التداول لبقية اليوم"])
        positions = get_positions(api)
        held = {p["symbol"]: p for p in positions}
        acct = get_account(api) or acct
        equity = float(acct.get("equity") or equity)
        cash = float(acct.get("cash") or cash)

    # ---- market data
    symbols = sorted(set([w["symbol"] for w in watch]) | set(held.keys()))
    bench = cfg.get("benchmark", "QQQ")
    snaps = get_snapshots(api, symbols + [bench])
    open_iso = session_open_iso(today)
    bars = get_bars(api, symbols, open_iso)
    bq = snaps.get(bench, {}) or {}
    b_open = float((bq.get("dailyBar") or {}).get("o") or 0)
    b_last = quote_prices(bq)["last"]
    qqq_gain = ((b_last / b_open - 1) * 100) if b_open and b_last else None
    try:
        load_vol_baseline(api, symbols, today, cfg)
    except Exception as e:
        append_log("system.jsonl", {"event": "vol_baseline_failed", "error": str(e)})
    signals = {s: compute_signal(s, snaps.get(s, {}), bars.get(s, []), now, qqq_gain, cfg) for s in symbols}

    hhmm = now.strftime("%H:%M")
    in_session = bool(clock.get("is_open"))
    entries_open = in_session and cfg.get("entry_window_start", "09:35") <= hhmm < cfg.get("entry_window_end", "15:30")
    flat_by = cfg.get("flat_by", "15:50")
    force_flat = in_session and hhmm >= flat_by

    # condition 3: at the flat time, cancel every working order and confirm before closing anything
    if force_flat and st.get("pending"):
        cancel_all_working(api, st, cfg, "flat_by")
        positions = get_positions(api)
        held = {x["symbol"]: x for x in positions}

    busy = {x["symbol"] for x in st.get("pending", [])}

    # ---- exits
    for sym, p in list(held.items()):
        pend = [x for x in (st.get("pending") or []) if x.get("symbol") == sym]
        if pend:
            # condition 1: an exit on a symbol with a working order cancels it first, then sells what is held
            if any(x.get("side") == "sell" for x in pend):
                continue
            for x in pend:
                oc = cancel_and_confirm(api, x["order_id"])
                if oc is None:
                    continue
                if oc.get("status") == "filled":
                    record_cancel_filled(st, x, oc)
                else:
                    settle_partial_buy(api, st, x, oc, cfg)
            st["pending"] = [x for x in (st.get("pending") or []) if x.get("symbol") != sym]
            positions = get_positions(api)
            held_now = {y["symbol"]: y for y in positions}
            if sym not in held_now:
                continue
            p = held_now[sym]
        entry = float(p.get("avg_entry_price") or 0)
        qty = float(p.get("qty") or 0)
        px = quote_prices(snaps.get(sym, {}))
        meta = st.get("entries", {}).get(sym, {})
        sl = float(meta.get("stop", entry * (1 - cfg["stop_loss_pct"] / 100)))
        tp = float(meta.get("target", entry * (1 + cfg["take_profit_pct"] / 100)))
        # his rule: exits happen at the first VALID bid. A bid is valid only when its spread is inside the entry cap.
        _bid, _ask, _last = px["bid"], px["ask"], px["last"]
        quote_valid, _spread, _qwhy = quote_check(snaps.get(sym, {}), cfg)
        if not quote_valid and _bid and ((_bid <= sl) or (_bid >= tp)):
            append_log("quotes.jsonl", {
                "symbol": sym, "bid": _bid, "ask": _ask,
                "spread_pct": round(_spread, 3) if _spread is not None else None,
                "last": _last, "stop": sl, "target": tp,
                "would_have_fired": "stop" if _bid <= sl else "target",
                "action": "refused the quote, compared the levels against the last trade instead",
                "rule": "his specification: the exit is taken at the first VALID bid, and a bid outside the 0.30% spread cap is not valid"})
        mark = _bid if quote_valid else (_last or _bid or entry)
        reason = None
        code = "manual"
        level = None
        if force_flat:
            reason = "time stop: flat before the close"
            code = "time"
        elif mark <= sl:
            reason = f"stop-loss hit ({mark:.2f} <= {sl:.2f})"
            code = "stop"
            level = sl
        elif mark >= tp:
            reason = f"take-profit hit ({mark:.2f} >= {tp:.2f})"
            code = "target"
            level = tp
        else:
            sig = signals.get(sym, {})
            vwap = sig.get("vwap")
            if vwap and px["last"] and px["last"] < vwap:
                reason = f"trend exit: price {px['last']:.2f} below session VWAP {vwap:.2f}"
                code = "vwap"
                level = vwap
        if reason:
            ev = []
            if code == "target":
                ev.append(f"القاعدة اللي اشتغلت: الهدف زائد {cfg['take_profit_pct']}% أي {tp:.2f}")
            elif code == "stop":
                ev.append(f"القاعدة اللي اشتغلت: الستوب ناقص {cfg['stop_loss_pct']}% أي {sl:.2f}")
            elif code == "vwap":
                ev.append(f"القاعدة اللي اشتغلت: النزول تحت متوسط الجلسة (VWAP) {level:.2f}")
            elif code == "time":
                ev.append(f"القاعدة اللي اشتغلت: تصفية إجبارية قبل الإغلاق الساعة {flat_by}")
            ev.append(f"السعر وقت القرار: bid {px['bid']:.2f} وآخر صفقة {px['last']:.2f} الساعة {iso_t(px['quote_ts'])} بتوقيت نيويورك")
            d_ps = mark - entry
            ev.append(f"تقدير قبل التنفيذ على bid وقت القرار: الدخول كان {entry:.2f}، والفرق {abs(d_ps):.2f} للسهم {'لصالحك' if d_ps >= 0 else 'ضدك'} في {int(qty)} سهم، أي {abs(d_ps * qty):,.2f} دولار {'ربح' if d_ps >= 0 else 'خسارة'} — الرقم النهائي في سطر التنفيذ الفعلي")
            sig_x = signals.get(sym, {})
            if sig_x.get("vwap"):
                ev.append(f"حالة السوق وقت الخروج: السعر {px['last']:.2f} ومتوسط الجلسة {sig_x['vwap']:.2f} والمتوسط القصير {sig_x.get('ema9') or 0:.2f}")
            if level:
                ev.append(f"المستوى كان {level:.2f} والتنفيذ طلب السوق على أول bid متاح {px['bid']:.2f} — الفرق {px['bid'] - level:+.2f} للسهم")
            sell_all(api, st, sym, p, reason, qty=qty, bid=px["bid"], code=code,
                     ar=ar_sell(code, mark, level, entry), ev=ev, level=level,
                     # Since the quote-validity gate (11 Dec, 13:34 ET) every exit is decided on a
                     # valid price: the bid when the quote is inside the cap, the last trade when it
                     # is not. exit_validity records that; mark_source says which price it was.
                     validity="valid", mark_source="bid" if quote_valid else "last_trade",
                     spread=round(_spread, 3) if _spread is not None else None)
            held.pop(sym, None)

    # ---- shadow trades: track the signals that were passed over
    # Same exit rules as the real book (rules 2.5A): the level is read off the bid only when the
    # quote is inside the spread cap; otherwise off the last trade, as the real exits do.
    for rec in list(st.get("shadow") or []):
        px_s = quote_prices(snaps.get(rec["symbol"], {}))
        b_s, a_s, l_s = px_s["bid"], px_s["ask"], px_s["last"]
        valid_s, sp_s, _w = quote_check(snaps.get(rec["symbol"], {}), cfg)
        mark_s = b_s if valid_s else (l_s or b_s)
        if not mark_s:
            continue
        if mark_s <= rec["stop"]:
            close_shadow(st, rec, px_s, "stop", now, mark=mark_s, valid=valid_s)
        elif mark_s >= rec["target"]:
            close_shadow(st, rec, px_s, "target", now, mark=mark_s, valid=valid_s)
        elif in_session and hhmm >= flat_by:
            close_shadow(st, rec, px_s, "flat_by_1550", now, mark=mark_s, valid=valid_s)

    # ---- entries: all seven conditions, then priority by strength versus QQQ
    if entries_open and not st.get("halted"):
        max_pos = int(cfg.get("max_positions", 2))
        # A buy still working holds its slot: it can fill at any moment. Before the 12 Dec 2026 audit
        # only held positions counted, so a partial buy plus one held position left room for a third.
        open_syms = set(held.keys()) | {x["symbol"] for x in (st.get("pending") or [])
                                        if (x.get("side") or "").lower() == "buy"}
        stopped = set(st.get("stopped", []))
        cands = []
        for w in watch:
            sym = w["symbol"]
            sig = signals.get(sym, {})
            if sym in open_syms or sym in busy:
                continue
            if sym in stopped:
                append_log("rejections.jsonl", {"symbol": sym, "score": sig.get("score", 0),
                                                "failed": ["no_reentry_after_stop"],
                                                "failed_ar": "ممنوع الرجوع للسهم بعد ضرب الستوب النهاردة"})
                count_rej(st, ["no_reentry_after_stop"])
                continue
            if not sig.get("ready"):
                append_log("rejections.jsonl", {
                    "symbol": sym, "score": sig.get("score", 0),
                    "failed": sig.get("fail", []), "failed_ar": sig.get("fail_ar", ""),
                    "ask": sig.get("ask"), "orh": sig.get("orh"), "vwap": sig.get("vwap"),
                    "ema9": sig.get("ema9"), "vol_ratio": sig.get("vol_ratio"),
                    "vol_base": sig.get("vol_base"), "spread_pct": sig.get("spread_pct"),
                    "stock_gain": sig.get("stock_gain"), "qqq_gain": sig.get("qqq_gain")})
                count_rej(st, sig.get("fail", []))
                continue
            cands.append(sym)
        cands.sort(key=lambda x: -((signals.get(x, {}).get("stock_gain") or 0)
                                   - (signals.get(x, {}).get("qqq_gain") or 0)))
        for sym in cands:
            sig = signals[sym]
            rel = round((sig.get("stock_gain") or 0) - (sig.get("qqq_gain") or 0), 3)
            last_exit = st.get("blocked", {}).get(sym)
            if last_exit and mins_since(last_exit, now) < 30:
                append_log("rejections.jsonl", {"symbol": sym, "score": sig.get("score", 0),
                                                "failed": ["cooldown_30m"],
                                                "failed_ar": "ممنوع الدخول ٣٠ دقيقة بعد خروج"})
                count_rej(st, ["cooldown_30m"])
                continue
            if len(open_syms) >= max_pos:
                append_log("rejections.jsonl", {"symbol": sym, "score": 7, "failed": ["max_positions"],
                                                "failed_ar": "الحد مركزين مفتوحين — الإشارة الأقوى خدت المكان",
                                                "rel_strength": rel})
                count_rej(st, ["max_positions"])
                add_shadow(api, st, sym, sig, snaps, cfg, equity, now)
                continue
            px = quote_prices(snaps.get(sym, {}))
            ask = px["ask"]
            if not ask:
                continue
            acct = get_account(api) or acct
            equity = float(acct.get("equity") or equity)
            cash = float(acct.get("cash") or cash)
            # The 40% cap is on what is deployed in total. It used to be applied as 40% of equity per
            # order, which can never bind below the 20% position size, so the cap did not exist.
            invested = deployed_notional(get_positions(api), st, snaps)
            room = equity * float(cfg.get("max_invested_pct", 40)) / 100.0 - invested
            notional = min(equity * cfg["position_pct"] / 100.0, max(0.0, room), cash * 0.98)
            qty = int(notional // ask)
            if qty < 1:
                append_log("rejections.jsonl", {"symbol": sym, "score": sig.get("score", 0),
                                                "failed": ["deployment_cap"],
                                                "failed_ar": "سقف الـ ٤٠٪ من رأس المال مستخدم بالكامل",
                                                "invested": round(invested, 2), "equity": round(equity, 2)})
                count_rej(st, ["deployment_cap"])
                continue
            sl = round(ask * (1 - cfg["stop_loss_pct"] / 100.0), 2)
            tp = round(ask * (1 + cfg["take_profit_pct"] / 100.0), 2)
            signal_px = sig.get("bar_c")
            ar = ar_buy(sig, ask, sl, tp, cfg)
            ev = entry_evidence(sig, ask, px, cfg, equity, cash, notional, qty, sl, tp)
            append_log(
                "decisions.jsonl",
                {"kind": "entry", "symbol": sym, "side": "buy", "qty": qty,
                 "decision_price": ask, "signal_price": signal_px,
                 "slip_vs_signal_pct": round((ask / signal_px - 1) * 100, 4) if ask and signal_px else None,
                 "quote_ts": px["quote_ts"], "rel_strength": rel,
                 "conditions": sig.get("cond"), "score": sig.get("score"),
                 "orh": sig.get("orh"), "vwap": sig.get("vwap"), "ema9": sig.get("ema9"),
                 "bar_t": sig.get("bar_t"), "bar_o": sig.get("bar_o"), "bar_c": sig.get("bar_c"),
                 "bar_v": sig.get("bar_v"), "vol_base": sig.get("vol_base"),
                 "vol_ratio": sig.get("vol_ratio"), "spread_pct": sig.get("spread_pct"),
                 "stock_gain": sig.get("stock_gain"), "qqq_gain": sig.get("qqq_gain"),
                 "stop_loss": sl, "take_profit": tp,
                 "commission": round(qty * cfg["commission_per_share"], 2),
                 "reason": "opening-range breakout, 7/7 conditions",
                 "reason_ar": ar, "evidence_ar": ev,
                 "notional": round(qty * ask, 2)},
            )
            code, resp, coid = submit_market(api, sym, "buy", qty, "pt")
            if code in (200, 201):
                o = await_fill(api, resp.get("id"))
                fill = float(o.get("filled_avg_price") or 0)
                append_log("fills.jsonl", {"order_id": resp.get("id"), "client_order_id": coid,
                                           "symbol": sym, "side": "buy",
                                           "qty": float(o.get("filled_qty") or 0), "planned_qty": qty,
                                           "decision_price": ask, "signal_price": signal_px, "fill": fill,
                                           "slip_vs_signal_pct": round((fill / signal_px - 1) * 100, 4) if fill and signal_px else None,
                                           "slippage_bps": round((fill / ask - 1) * 10000, 2) if ask and fill else None,
                                           "commission": round(qty * cfg["commission_per_share"], 2),
                                           "status": o.get("status")})
                if o.get("status") == "filled":
                    st.setdefault("entries", {})[sym] = {"stop": sl, "target": tp, "entry": fill,
                                                         "signal_price": signal_px, "ask": ask}
                    ev = ev + [f"التنفيذ الفعلي: شراء {qty} سهم على {fill:.2f} — الفرق عن سعر القرار {ask:.2f} هو {fill - ask:+.2f} للسهم"]
                    st.setdefault("blotter", []).append({
                        "t": stamp(), "sym": sym, "side": "BUY", "qty": qty, "px": round(fill, 2),
                        "signal_price": signal_px, "ask": ask,
                        "slip_vs_signal_pct": round((fill / signal_px - 1) * 100, 4) if fill and signal_px else None,
                        "sl": sl, "tp": tp, "pnl": None, "code": "entry", "ar": ar, "ev": ev,
                        "reason": "opening-range breakout, 7/7 conditions"})
                    open_syms.add(sym)
                else:
                    st.setdefault("pending", []).append({"order_id": resp.get("id"), "symbol": sym,
                                                         "side": "buy", "qty": qty, "client_order_id": coid,
                                                         "sl": sl, "tp": tp, "ar": ar, "ev": ev,
                                                         "reason": "opening-range breakout, 7/7 conditions"})
                    open_syms.add(sym)
            else:
                append_log("fills.jsonl", {"symbol": sym, "side": "buy", "error": resp, "status": "rejected"})

    # ---- mark to market
    acct = get_account(api) or acct
    equity = float(acct.get("equity") or equity)
    cash = float(acct.get("cash") or cash)
    positions = get_positions(api)
    unreal = sum(float(p.get("unrealized_pl") or 0) for p in positions)
    realized = float(st.get("realized") or 0)
    pct = (equity / start_capital - 1) * 100

    st["cycles"] = int(st.get("cycles") or 0) + 1
    st["last_cycle"] = stamp(now)
    st["equity"] = equity
    st["cash"] = cash
    st["realized"] = realized
    save_json(STATE_PATH, st)

    append_log("equity.jsonl", {"session_date": today, "equity": round(equity, 2), "cash": round(cash, 2),
                                "realized": round(realized, 2), "unrealized": round(unreal, 2),
                                "positions": len(positions), "market_open": in_session})

    # ---- portal payload
    curve = [p for p in (load_json(os.path.join(LOG, "curve.json"), []) or []) if p.get("d") == today]
    curve.append({"d": today, "t": now.strftime("%H:%M"), "v": round(equity, 2)})
    save_json(os.path.join(LOG, "curve.json"), curve)

    closed = st.get("closed", [])
    wins = [c for c in closed if c.get("pnl", 0) > 0]
    bl = st.get("blotter") or []
    chain = verify_report()
    ch_ok, ch_n = chain["ok"], chain["records_in_head_chain"]
    if not ch_ok:
        append_log("system.jsonl", {"event": "chain_broken", "detail": chain.get("error"),
                                    "head": chain.get("head"),
                                    "action": "the cycle continues; the payload reports verified false and the log says why"})
    comm_paid = sum(float(b.get("qty") or 0) * float(cfg["commission_per_share"]) for b in bl)
    slip_mod = sum(float(b.get("qty") or 0) * float(b.get("px") or 0) * float(cfg["slippage_pct"]) / 100.0 for b in bl)
    payload = {
        "asof": stamp(now),
        "cycle": st["cycles"],
        "market": "OPEN" if in_session else ("PRE-OPEN" if hhmm < "09:30" else "CLOSED"),
        "clock_next_open": clock.get("next_open", ""),
        "equity": round(equity, 2),
        "cash": round(cash, 2),
        "realized": round(realized, 2),
        "costs": {
            "commission_paid": round(comm_paid, 2),
            "slippage_modelled": round(slip_mod, 2),
            "total": round(comm_paid + slip_mod, 2),
            "gross_realized": round(realized, 2),
            "net_realized": round(realized - comm_paid - slip_mod, 2),
            "executions": len(bl),
        },
        "unrealized": round(unreal, 2),
        "pct": round(pct, 2),
        "target_pct": 10.0,
        "deployed_pct": round(sum(float(p.get("market_value") or 0) for p in positions) / equity * 100, 1) if equity else 0,
        "trades": len(closed),
        "win_rate": round(len(wins) / len(closed) * 100, 0) if closed else 0,
        "halted": bool(st.get("halted")),
        "stop_level": round(stop_level, 2),
        "heartbeat": {"at": stamp(now), "cycle": st["cycles"],
                      "market_open": in_session, "feed": cfg.get("data_feed", "iex")},
        "hash": _head(),
        "chain": {"head": chain["head"], "records": ch_n, "verified": bool(ch_ok),
                  "records_in_all_files": chain["total_records"],
                  "files": {k: v["records"] for k, v in chain["files"].items()},
                  "boundaries": chain["chain_restarts"],
                  "error": chain.get("error"),
                  "method": "every record re-hashed: sha256(prev + record)[:16] compared with the stored hash, then every link checked",
                  "covers": "decisions, rejections, fills, shadow, system, equity, quotes"},
        "qqq": {"last": round(b_last, 2) if b_last else None,
                "gain_pct": round(qqq_gain, 3) if qqq_gain is not None else None,
                "open": round(b_open, 2) if b_open else None},
        "params": {
            "positions_max": int(cfg.get("max_positions", 2)),
            "position_pct": cfg.get("position_pct"),
            "max_invested_pct": cfg.get("max_invested_pct", 40),
            "ema_period": cfg.get("ema_period"),
            "volume_mult": cfg.get("volume_mult"),
            "volume_reference": "same minute of the day, average of the prior 20 sessions, IEX on both sides",
            "max_spread_pct": cfg.get("max_spread_pct"),
            "stop_pct": cfg.get("stop_loss_pct"),
            "target_pct": cfg.get("take_profit_pct"),
            "entry_from": cfg.get("entry_window_start"),
            "entry_to": cfg.get("entry_window_end"),
            "flat_by": cfg.get("flat_by"),
            "daily_stop": round(stop_level, 2),
            "commission_per_share": cfg.get("commission_per_share"),
            "slippage_pct": cfg.get("slippage_pct"),
            "data_feed": cfg.get("data_feed", "iex"),
            "benchmark": bench,
        },
        "shadow": shadow_payload(st, equity),
        "changes": (st.get("changes") or []),
        "rejections": {k: v for k, v in sorted((st.get("rej_counts") or {}).items(), key=lambda x: -x[1])},
        "rejections_total": count_rejections_today(),
        "arithmetic": {
            "win_pct": round(float(cfg["position_pct"]) * float(cfg["take_profit_pct"]) / 100.0, 2),
            "loss_pct": round(float(cfg["position_pct"]) * float(cfg["stop_loss_pct"]) / 100.0, 2),
            "trades_to_target": int(round(10.0 / (float(cfg["position_pct"]) * float(cfg["take_profit_pct"]) / 100.0))),
            "round_trips_note": "two positions and a 15:50 flat time allow roughly 8-14 round trips in the session",
        },
        "curve": curve[-60:],
        "positions": [
            {
                "symbol": p["symbol"],
                "qty": int(float(p.get("qty") or 0)),
                "entry": round(float(p.get("avg_entry_price") or 0), 2),
                "last": round(float(p.get("current_price") or 0), 2),
                "pnl": round(float(p.get("unrealized_pl") or 0), 2),
                "pnl_pct": round(float(p.get("unrealized_plpc") or 0) * 100, 2),
                "stop": st.get("entries", {}).get(p["symbol"], {}).get("stop")
                        or round(float(p.get("avg_entry_price") or 0) * (1 - cfg["stop_loss_pct"] / 100), 2),
                "target": st.get("entries", {}).get(p["symbol"], {}).get("target")
                          or round(float(p.get("avg_entry_price") or 0) * (1 + cfg["take_profit_pct"] / 100), 2),
            }
            for p in positions
        ],
        "watch": [
            {
                "symbol": w["symbol"],
                "last": round(float(signals.get(w["symbol"], {}).get("quote")
                                     or signals.get(w["symbol"], {}).get("price") or 0), 2),
                "chg": day_change(snaps.get(w["symbol"], {})),
                "signal": signals.get(w["symbol"], {}).get("signal", "no data"),
                "score": signals.get(w["symbol"], {}).get("score", 0),
                "ready": signals.get(w["symbol"], {}).get("ready", False),
                "fail": signals.get(w["symbol"], {}).get("fail", []),
            }
            for w in watch
        ],
    }
    save_json(os.path.join(BASE, "portal_live.json"), payload)
    save_json(os.path.join(BASE, "portal_blotter.json"), {"rows": (st.get("blotter") or [])[-60:]})
    # one file per trade, so the portal can hold the full evidence for each one
    outdir = os.path.join(BASE, "out")
    os.makedirs(outdir, exist_ok=True)
    for b in (st.get("blotter") or []):
        tid = hashlib.sha1(f"{b.get('t')}|{b.get('sym')}|{b.get('side')}|{b.get('qty')}|{b.get('px')}".encode()).hexdigest()[:12]
        b["tid"] = tid
        save_json(os.path.join(outdir, f"trade_{tid}.json"), b)
    print(json.dumps({"ok": True, "cycle": st["cycles"], "equity": equity, "positions": len(positions),
                      "market": payload["market"], "halted": st.get("halted", False)}))


def mins_since(hhmm, now):
    try:
        h, m = [int(x) for x in hhmm.split(":")]
        return (now.hour * 60 + now.minute) - (h * 60 + m)
    except Exception:
        return 9999


def iso_t(ts):
    """A short New York clock time, isolated so it cannot be reordered inside Arabic text."""
    try:
        dt = parse_iso(ts).astimezone(ET)
        short = dt.strftime("%H:%M:%S")
    except Exception:
        t = str(ts or "")
        short = (t[11:19] + " UTC") if len(t) >= 19 else t
    return "\u2066" + short + "\u2069"


def ar_buy(sig, ask, sl, tp, cfg):
    """One line, Egyptian Arabic: which conditions fired, the decision price, the stop and the target."""
    return ("شراء: الشروط السبعة اتحققت — اختراق قناة الافتتاح بإغلاق شمعة فوقها، فوق متوسط الجلسة، "
            "فوق EMA9، شمعة خضراء، فوليوم أعلى من المعتاد، أقوى من QQQ، وسبريد ضيق — "
            f"سعر القرار (ask) {ask:.2f}، ستوب {sl:.2f}، هدف {tp:.2f}")


def entry_evidence(sig, ask, px, cfg, equity, cash, notional, qty, sl, tp):
    """Every condition with the value it actually had at that moment, in Arabic."""
    return [
        f"١. قناة الافتتاح (09:30-09:35): أعلى {sig.get('orh')} · إغلاق شمعة {sig.get('bar_t')} عند {sig.get('bar_c')} فوقه · والسعر وقت التنفيذ {ask:.2f}",
        f"٢. متوسط الجلسة (VWAP): {sig.get('vwap')} · السعر {ask:.2f} فوقه",
        f"٣. المتوسط القصير EMA{sig.get('ema_period', 9)} على الدقيقة: {sig.get('ema9')} · السعر فوقه",
        f"٤. الشمعة: افتتاح {sig.get('bar_o')} وإغلاق {sig.get('bar_c')} · خضراء",
        f"٥. الفوليوم: {sig.get('bar_v', 0):,.0f} مقابل متوسط نفس الدقيقة ({sig.get('vol_ref_minute')}) في آخر 20 جلسة {sig.get('vol_base') or 0:,.0f} · {sig.get('vol_ratio')}× (الحد {cfg.get('volume_mult')}×)",
        f"٦. القوة النسبية: السهم {sig.get('stock_gain'):+.2f}% من الفتح مقابل QQQ {sig.get('qqq_gain'):+.2f}%",
        f"٧. السبريد: {sig.get('spread_pct'):.3f}% (الحد {cfg.get('max_spread_pct')}%)",
        f"الاقتباس المستخدم: ask {ask:.2f} و bid {px['bid']:.2f} الساعة {iso_t(px['quote_ts'])} بتوقيت نيويورك",
        f"حجم المركز: {cfg['position_pct']}% من حقوق الملكية {equity:,.0f} = {notional:,.0f} ÷ {ask:.2f} = {qty} سهم، والنقد المتاح {cash:,.0f}",
        f"الستوب {sl:.2f} أي سعر القرار ناقص {cfg['stop_loss_pct']}%، والهدف {tp:.2f} أي سعر القرار زائد {cfg['take_profit_pct']}% (سعر التنفيذ الفعلي والفرق عنه في آخر سطر)",
        f"التكاليف: عمولة {cfg['commission_per_share']} دولار للسهم = {qty * cfg['commission_per_share']:.2f} دولار، وانزلاق {cfg['slippage_pct']}% لكل تنفيذ",
    ]


def ar_sell(code, mark, level=None, entry=None):
    """One line, Egyptian Arabic: why it sold."""
    diff = ""
    if entry:
        d = mark - entry
        diff = f"، {'ربح' if d >= 0 else 'خسارة'} {abs(d):.2f} للسهم"
    if code == "target":
        return f"بيع: ضرب الهدف {level:.2f} — خروج {mark:.2f}{diff}"
    if code == "stop":
        return f"بيع: ضرب الستوب {level:.2f} — خروج {mark:.2f}{diff}"
    if code == "vwap":
        return f"بيع: السعر نزل تحت متوسط الجلسة {level:.2f} — خروج {mark:.2f}{diff}"
    if code == "time":
        return f"بيع: تصفية قبل الإغلاق — خروج {mark:.2f}{diff}"
    if code == "daily_stop":
        return "بيع: وقف اليوم — الحساب نزل 2% — تصفية كل المراكز"
    return f"بيع — خروج {mark:.2f}{diff}"


def add_shadow(api, st, sym, sig, snaps, cfg, equity, now):
    """A signal that passed all seven conditions but found no free slot.

    Logged exactly as a real entry would have been, with the same notional at this equity,
    the same stop and target derivation, and tracked to its own exit. It never touches cash,
    positions or equity: it exists only to answer whether the two-slot cap helped or cost.
    """
    if any(r.get("symbol") == sym for r in (st.get("shadow") or [])):
        return None          # one open shadow per stock: a persisting signal is the same trade, not a new one
    last_exit = (st.get("blocked") or {}).get(sym)
    if last_exit and mins_since(last_exit, now) < 30:
        return None          # inside the cooldown the real account could not have taken it either
    px = quote_prices(snaps.get(sym, {}))
    ask = px["ask"]
    if not ask:
        return None
    notional = min(equity * cfg["position_pct"] / 100.0,
                   equity * float(cfg.get("max_invested_pct", 40)) / 100.0)
    qty = int(notional // ask)
    if qty < 1:
        return None
    stop = round(ask * (1 - cfg["stop_loss_pct"] / 100.0), 2)
    target = round(ask * (1 + cfg["take_profit_pct"] / 100.0), 2)
    rec = {"symbol": sym, "qty": qty, "entry": ask, "stop": stop, "target": target,
           "t_in": stamp(now), "signal_price": sig.get("bar_c"),
           "quote_ts": px["quote_ts"], "rel_strength": round((sig.get("stock_gain") or 0) - (sig.get("qqq_gain") or 0), 3),
           "conditions": sig.get("cond")}
    st.setdefault("shadow", []).append(rec)
    append_log("shadow.jsonl", dict(rec, kind="shadow_entry", notional=round(qty * ask, 2)))
    return rec


def close_shadow(st, rec, px, rule, now, mark=None, valid=None):
    """Close one shadow at the price the real book would have used: the bid when the quote is
    inside the spread cap, the last trade when it is not (the caller passes it as mark)."""
    bid = mark or px.get("bid") or px.get("last") or rec["entry"]
    qty = rec["qty"]
    pnl = (bid - rec["entry"]) * qty
    out = dict(rec, t_out=stamp(now), exit=bid, rule=rule, pnl=round(pnl, 2))
    if valid is not None:
        out["exit_validity"] = "valid" if valid else "invalid_quote"
    st.setdefault("shadow_closed", []).append(out)
    st["shadow"] = [x for x in (st.get("shadow") or [])
                    if not (x.get("symbol") == rec["symbol"] and x.get("t_in") == rec["t_in"])]
    append_log("shadow.jsonl", dict(out, kind="shadow_exit"))
    return out


def sell_all(api, st, sym, pos, reason, qty=None, bid=None, code="manual", ar="", ev=None, level=None,
             validity=None, spread=None, mark_source=None):
    rule_code = code          # keep the exit rule: the HTTP status below must not overwrite it
    q = float(qty if qty is not None else pos.get("qty") or 0)
    if q <= 0:
        return
    px = {"bid": bid} if bid else {}
    append_log("decisions.jsonl", {"kind": "exit", "symbol": sym, "side": "sell", "qty": int(q),
                                   "decision_price": bid, "rule": rule_code, "level": level,
                                   "signal_price": (st.get("entries", {}).get(sym, {}) or {}).get("signal_price"),
                                   "exit_validity": validity, "mark_source": mark_source,
                                   "spread_pct": spread, "reason": reason})
    code, resp, coid = submit_market(api, sym, "sell", q, "pt")
    if code in (200, 201):
        o = await_fill(api, resp.get("id"))
        fill = float(o.get("filled_avg_price") or 0)
        meta = st.get("entries", {}).get(sym, {})
        entry = float(meta.get("entry") or pos.get("avg_entry_price") or 0)
        pnl = (fill - entry) * q if fill and entry else 0.0
        append_log("fills.jsonl", {"order_id": resp.get("id"), "client_order_id": coid,
                                   "symbol": sym, "side": "sell", "qty": float(o.get("filled_qty") or 0),
                                   "planned_qty": int(q),
                                   "decision_price": bid, "fill": fill, "rule": rule_code, "level": level,
                                   "diff_vs_level": round(fill - level, 4) if (level and fill) else None,
                                   "slippage_bps": round((1 - fill / bid) * 10000, 2) if bid and fill else None,
                                   "status": o.get("status")})
        if o.get("status") == "filled":
            ev_final = list(ev or [])
            if fill:
                ev_final.append(
                    f"التنفيذ الفعلي: بيع {int(q)} سهم على {fill:.2f}"
                    + (f" — الفرق عن المستوى {level:.2f} هو {fill - level:+.2f} للسهم" if level else "")
                    + f"، والنتيجة المحققة {pnl:+,.2f} دولار")
            brec = {
                "t": stamp(), "sym": sym, "side": "SELL", "qty": int(q), "px": round(fill, 2),
                "level": level, "diff_vs_level": round(fill - level, 4) if (level and fill) else None,
                "sl": meta.get("stop"), "tp": meta.get("target"), "pnl": round(pnl, 2),
                "code": rule_code, "exit_validity": validity, "mark_source": mark_source,
                "spread_pct": spread, "ar": ar, "ev": ev_final, "reason": reason}
            # carry the classification at the source, so the CSV and the report never have to guess
            try:
                import exits as _exits
                brec["classification"], brec["classification_evidence"] = _exits.classify(brec)
            except Exception:
                pass
            st.setdefault("blotter", []).append(brec)
            st["realized"] = float(st.get("realized") or 0) + pnl
            st.setdefault("closed", []).append({"symbol": sym, "qty": int(q), "entry": entry,
                                                "exit": fill, "pnl": round(pnl, 2), "reason": reason,
                                                "ts_et": stamp()})
            st.get("entries", {}).pop(sym, None)
            start_cooldown(st, sym, o.get("filled_at"), now_et())
            if rule_code == "stop":
                mark_stopped(st, sym)
        else:
            st.setdefault("pending", []).append({"order_id": resp.get("id"), "symbol": sym,
                                                 "side": "sell", "qty": q, "client_order_id": coid,
                                                 "entry": entry, "ar": ar, "ev": ev or [], "reason": reason,
                                                 "code": rule_code, "level": level, "exit_validity": validity})
    else:
        append_log("fills.jsonl", {"symbol": sym, "side": "sell", "error": resp, "status": "rejected"})


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "verify":
        args = sys.argv[2:]
        log_dir = args[args.index("--log") + 1] if "--log" in args else None
        rep = verify_report(log_dir)
        if "--json" in args:
            print(json.dumps(rep, indent=1))
        else:
            print("chain %s" % ("VERIFIED" if rep["ok"] else "BROKEN"))
            print("  head           %s" % rep["head"])
            print("  head chain     %d records" % rep["records_in_head_chain"])
            print("  all log files  %d records" % rep["total_records"])
            for name, f in rep["files"].items():
                print("  %-18s %4d records  %s .. %s  tip %s"
                      % (name, f["records"], f["first"], f["last"], f["last_hash"]))
            for r in rep["chain_restarts"]:
                print("  boundary       %s line %s at %s (%s)"
                      % (r["file"], r["line"], r["ts_et"], r["event"]))
            if not rep["ok"]:
                print("  FIRST FAILURE  %s" % rep["error"])
        sys.exit(0 if rep["ok"] else 2)
    try:
        main()
    except Exception as e:
        import traceback
        append_log("system.jsonl", {"event": "cycle_error", "error": str(e), "trace": traceback.format_exc()[-800:]})
        print(json.dumps({"ok": False, "error": str(e)}))
        sys.exit(1)
