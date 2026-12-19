"""Read the engine's files and turn them into one snapshot for the portal.

Reads, and only reads:

    portal_live.json    the payload the engine publishes every cycle
    heartbeat.json      the engine's liveness file            (optional)
    state.json          the engine's session state            (optional)
    log/head.json       the chain manifest                    (optional)
    config.json         thresholds and the rule percentages    (optional)
    log/decisions.jsonl what the engine decided, and why     (optional)
    log/rejections.jsonl what it refused, by reason           (optional)
    log/bars.jsonl      the one-minute bars it traded on      (optional)

No network, no subprocess, no writes. Every number in the snapshot is copied from one of those
files, or counted from them. Counting is not computing: the funnel counts how many of the names the
engine scored failed each condition, and the rejection card counts the engine's own rejection rows.
The one piece of arithmetic beyond counting and geometry is a rule percentage applied to a published
price (a stop 0.65% under a published ask), and the card that shows it says so. The only arithmetic the portal does is geometry (where to draw a level) and a percentage
of one published number against another published number (a stop 0.57% below the mark). It never
computes an indicator: a VWAP or an EMA9 the page worked out itself could disagree with the number
the engine traded on, which is worse than showing that the number is missing.

When a field is absent the widget is marked `missing` and the field's exact path is reported, so
the page can say "not published" instead of drawing a zero.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - only on a box without tzdata
    ET = timezone(timedelta(hours=-5))

# A widget is one of two things. `minute` facts are about a completed minute and change when that
# minute closes. `tick` facts are about now and change on every cycle. `event` marks a list whose
# rows carry their own timestamps and which has no single figure of its own.
MODES = ("minute", "tick", "event", "range")

# How old a widget's own timestamp may be before the page calls it stale. The heartbeat rule is
# separate and stricter: two minutes, whole page, top of every screen.
STALE_AFTER_SEC = {"tick": 150, "minute": 180, "event": None, "range": None}
HEARTBEAT_LIMIT_SEC = 120

MODE_LABEL = {
    "minute": "minute-close",
    "tick": "tick",
    "event": "event log",
    "range": "date range",
}

# The seven conditions and the four gates, in the engine's own order and words (monday/signals.py).
# A gate is not a failed condition: it says the numbers could not be read, so a gated name is kept
# out of the ladder's denominator and counted on its own row.
SEVEN = ("c1", "c2", "c3", "c4", "c5", "c6", "c7")
GATES = ("data_stale", "no_quote", "crossed_quote", "quote_stale")
COND_SHORT = {
    "c1": "close above the opening-range high",
    "c2": "above the session VWAP",
    "c3": "above EMA9",
    "c4": "green candle",
    "c5": "volume at least 1.5x the 20-session average",
    "c6": "stronger than QQQ from its own open",
    "c7": "spread inside the cap",
}
GATE_SHORT = {
    "data_stale": "no fresh bar (older than the bar-age limit)",
    "no_quote": "no live quote: the quote was never subscribed for this name",
    "crossed_quote": "crossed quote (ask below bid)",
    "quote_stale": "the quote aged out",
}
# What an entry refusal was about, in the engine's own vocabulary (rejections.jsonl `failed`).
REJECT_SHORT = {
    "max_positions": "slots full (2 positions)",
    "cooldown_30m": "cooldown after an exit (30 min)",
    "no_reentry_after_stop": "no re-entry after a stop",
    "paper_check_missing": "the paper-account check had not passed",
    "decision_ask_below_opening_range": "the ask had already fallen below the opening range",
    "max_invested_pct": "the 40% deployment cap was reached",
    "daily_stop": "the account's daily stop had fired",
}


# ---------------------------------------------------------------------------- small helpers
def _load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def parse_when(value, default_tz=ET):
    """Parse the engine's timestamps. It writes '2026-12-11 16:02:41 ET' and ISO with offsets."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.endswith(" ET"):
        s = s[:-3].strip()
    elif s.endswith(" UTC"):
        s = s[:-4].strip() + "+00:00"
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=default_tz)
        except ValueError:
            pass
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=default_tz)
    except ValueError:
        return None


def clock_label(dt):
    if dt is None:
        return None
    return dt.astimezone(ET).strftime("%H:%M:%S ET")


def day_label(dt):
    if dt is None:
        return None
    return dt.astimezone(ET).strftime("%A %d %B %Y")


def _when_label(value):
    dt = parse_when(value)
    return dt.astimezone(ET).strftime("%a %d %b %H:%M ET") if dt else None


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)



def _costs_dict(costs):
    """The engine publishes costs as a number when it publishes no split.

    A number is the total and nothing else, so it becomes {"total": n} rather than being read as a
    mapping. A missing or zero figure stays an empty mapping: every field is then absent and the
    widget says which one it needs, instead of claiming zero.
    """
    if isinstance(costs, dict):
        return costs
    if isinstance(costs, (int, float)) and not isinstance(costs, bool) and costs:
        return {"total": costs}
    return {}


def _num(v):
    """Broker payloads carry numbers as strings ("45", "441.19"). Parse them, keep None as None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        return float(str(v).replace(",", "").strip())
    except Exception:
        return None


BOOKS_SERIES_DIR = "portal_series"
# The eight books the replay measures. The live payload carries whatever the engine published; a
# book it has not traded yet is absent from the dict, and absent is not zero.
BOOKS_EIGHT = ("V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b")


SERIES_WRITE_ERROR = None
SERIES_READ_ERROR = None


def series_home(home):
    """Where the portal keeps its own running-total series.

    The session home belongs to the engine and the shipped unit mounts it read-only, so the series
    can be pointed at a writable directory with PORTAL_SERIES_DIR. Default: `<home>/portal_series`.
    """
    env = os.environ.get("PORTAL_SERIES_DIR")
    return env or os.path.join(home, BOOKS_SERIES_DIR)


def _closing_side(side):
    """The side an exit order must be on to close this position."""
    s = str(side or "").lower()
    if s in ("long", "buy"):
        return "sell"
    if s in ("short", "sell"):
        return "buy"
    return None


def broker_file(home):
    """The broker snapshot the portal reads for stop and target levels.

    The engine's positions carry no bracket level, and the levels that exist are resting OCO legs at
    the broker. `broker_orders.py` writes them here; the portal only reads the file, so it still
    makes no network call and holds no credential.
    """
    env = os.environ.get("PORTAL_BROKER_FILE")
    return env or os.path.join(series_home(home), "broker_orders.json")


def read_broker(home):
    try:
        with open(broker_file(home)) as f:
            doc = json.load(f)
    except Exception:
        return None
    return doc if isinstance(doc, dict) else None


def record_books(home, day, asof, books, accounts=None):
    """Keep the running total the engine does not keep.

    `portal_live.json` is a snapshot: every cycle overwrites the last one, so the per-book number
    has no history in it. This writes one point per payload minute into the portal's own file and
    returns the series so far. It never rewrites a minute it already has and ignores an older
    payload, so a restart cannot rewind the line. Best effort by design: a read-only home leaves
    the series empty and the page says it has no line, which is true.
    """
    global SERIES_WRITE_ERROR, SERIES_READ_ERROR
    SERIES_WRITE_ERROR = None
    SERIES_READ_ERROR = None
    if not day or not isinstance(books, dict) or not books:
        return []
    path = os.path.join(series_home(home), "%s.json" % day)
    points = []
    if os.path.exists(path):
        # A read that fails must never be repaired by a write. Rewriting a file we could not read
        # replaces the day's line with a single point, and nothing in the log says it happened:
        # on 2026-12-14 that turned 15 points into 2 through one portal process with no restarts.
        try:
            with open(path) as f:
                doc = json.load(f)
            if not isinstance(doc, dict) or not isinstance(doc.get("points"), list):
                raise ValueError("no points list in %s" % path)
            points = doc["points"]
        except Exception as exc:
            SERIES_READ_ERROR = "%s: %s" % (type(exc).__name__, exc)
            sys.stderr.write(
                "portal: cannot read the books series %s (%s); leaving the file untouched and "
                "drawing no line this cycle\n" % (path, SERIES_READ_ERROR))
            return []
    when = parse_when(asof) if asof else None
    t = when.strftime("%H:%M") if when else ""
    # The line must sum the same books as the total row under it: the eight the replay measures.
    # A book the engine publishes outside them (M) is drawn on the card but not added here, or the
    # line and the total would disagree by a number nobody could explain.
    total, published = 0.0, 0
    for name in BOOKS_EIGHT:
        v = (books.get(name) or {}).get("realized")
        if isinstance(v, (int, float)):
            total += float(v)
            published += 1
    point = {"t": t,
             "books": {k: (books.get(k) or {}).get("realized") for k in BOOKS_EIGHT},
             "total": round(total, 2) if published else None}
    if accounts:
        point["accounts"] = {k: v for k, v in accounts.items() if isinstance(v, (int, float))}
    last = points[-1]["t"] if points else None
    if t and (last is None or t > last):
        points.append(point)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump({"day": day, "points": points}, f)
        except Exception as exc:
            # Swallowed so the page still renders, but remembered: a series that cannot be written
            # is the difference between a running total and no running total, and the card says so
            # rather than drawing nothing and looking like it has nothing to draw.
            SERIES_WRITE_ERROR = "%s: %s" % (type(exc).__name__, exc)
            sys.stderr.write("portal: cannot write the books series %s (%s)\n"
                             % (path, SERIES_WRITE_ERROR))
            # the point never reached disk, so it is not part of the series: a line built from
            # memory would vanish on the next restart and read as data loss
            points = points[:-1]
    return points


class Widget(object):
    """One card on one screen, with its own timestamp, its own mode and its own gaps."""

    def __init__(self, wid, title, mode, asof=None, asof_source=None, note=None, pinned=False):
        assert mode in MODES, mode
        # `pinned` marks a fact that is about one named past minute on purpose (the candle a
        # decision was made on). It still shows its age; it is not called stale for being old,
        # because it is not supposed to move.
        self.pinned = pinned
        self.id = wid
        self.title = title
        self.mode = mode
        self.asof = asof
        self.asof_source = asof_source or "payload.asof"
        self.note = note
        self.sub = None          # a short label beside the title, e.g. SIMULATION
        self.missing = []
        self.data = {}
        self.empty = False
        self.sub = None

    def need(self, present, field, why="not in this payload"):
        if not present:
            self.missing.append({"field": field, "why": why})
        return present

    def out(self, now, stale_after=None):
        limit = STALE_AFTER_SEC.get(self.mode) if stale_after is None else stale_after
        age = None
        if self.asof is not None and now is not None:
            age = int(round((now - self.asof).total_seconds()))
        if self.asof is None:
            state = "unknown-time"
        elif self.pinned:
            state = "pinned"
        elif limit is not None and age is not None and age > limit:
            state = "stale"
        else:
            state = "fresh"
        if not self.data and self.missing:
            shape = "missing"
        elif self.empty:
            shape = "empty"
        elif self.missing:
            shape = "partial"
        else:
            shape = "ok"
        return {
            "id": self.id,
            "title": self.title,
            "sub": self.sub,
            "mode": self.mode,
            "mode_label": MODE_LABEL[self.mode],
            "asof": self.asof.isoformat() if self.asof else None,
            "asof_label": clock_label(self.asof),
            "asof_source": self.asof_source,
            "age_sec": age,
            "stale": state == "stale",
            "pinned": bool(self.pinned),
            "freshness": state,
            "shape": shape,
            "missing": self.missing,
            "note": self.note,
            "sub": self.sub,
            "data": self.data,
        }


# ---------------------------------------------------------------------------- the snapshot
class Snapshot(object):
    def __init__(self, home, replay=False, fixture=False, now=None, poll_ms=5000):
        self.home = os.path.abspath(home)
        self.payload = _load_json(os.path.join(self.home, "portal_live.json")) or {}
        self.heartbeat = _load_json(os.path.join(self.home, "heartbeat.json"))
        self.state = _load_json(os.path.join(self.home, "state.json")) or {}
        self.head = _load_json(os.path.join(self.home, "log", "head.json")) or {}
        self.config = _load_json(os.path.join(self.home, "config.json")) or {}
        self.fixture = bool(fixture) or bool(self.payload.get("_fixture"))
        self.replay = bool(replay) or self.fixture
        self.poll_ms = poll_ms

        wall = now or datetime.now(timezone.utc).astimezone(ET)
        self.payload_at = parse_when(self.payload.get("asof")) or parse_when(
            (self.heartbeat or {}).get("at"))
        if self.replay and self.payload_at is not None:
            self.now = self.payload_at
            self.clock_mode = "pinned"
        else:
            self.now = wall
            self.clock_mode = "live"

        self.session_day = parse_when(self.payload.get("session_date"))
        if self.session_day is None and self.payload_at is not None:
            self.session_day = self.payload_at.replace(hour=0, minute=0, second=0, microsecond=0)

        self.thresholds = {"tick": STALE_AFTER_SEC["tick"], "minute": STALE_AFTER_SEC["minute"]}
        portal_cfg = (self.config.get("portal") or {}) if isinstance(self.config, dict) else {}
        if num(portal_cfg.get("stale_after_sec")):
            self.thresholds["tick"] = self.thresholds["minute"] = int(portal_cfg["stale_after_sec"])
        self.hb_limit = int(portal_cfg.get("heartbeat_stale_sec")
                            or (self.config.get("watchdog") or {}).get("heartbeat_stale_sec")
                            or HEARTBEAT_LIMIT_SEC)

    def _at_hhmm(self, value):
        """'10:14' on the session's own day, in ET. The engine logs bar times as HH:MM."""
        dt = parse_when(value)
        if dt is not None:
            return dt
        if not value or self.session_day is None:
            return None
        try:
            hh, mm = str(value).strip().split(":")[:2]
            return self.session_day.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        except Exception:
            return None

    # ------------------------------------------------------------------ the engine's own logs
    def _log(self, name, keep=None):
        return log_rows(os.path.join(self.home, "log", name), keep=keep)

    def _signals(self):
        """The engine's per-name verdicts for this cycle, as it published them."""
        return [s for s in (self.payload.get("signals") or []) if isinstance(s, dict)]

    def _bars(self):
        """Today's one-minute bars, grouped by symbol, from the log the engine wrote them to."""
        out = {}
        for r in bar_rows(os.path.join(self.home, "log", "bars.jsonl")):
            sym = r.get("symbol")
            if sym:
                out.setdefault(sym, []).append(r)
        return out

    def _last_confirmation(self, day):
        """The engine's latest word on whether the day's close was confirmed.

        2026-12-14: `state.json`'s `session_end` is the record the session's own process wrote on its
        way out at 15:52:01, and it says `close_confirmation_failed` with three order ids pending.
        Those three were closing sells that filled afterwards, and the scheduled confirm step ran
        again at 15:57:01 and 16:02:00 and wrote `close_confirmed` with nothing pending and nothing
        held. So `session_end` is the pre-reconciliation record, not the day's outcome, and a page
        that read it would print "close not confirmed" over a close that was confirmed twice. This
        reads the chain instead: the last close record for the day wins, whatever wrote it.
        """
        last = None
        for row in self._log("decisions.jsonl"):
            kind = row.get("kind")
            if kind not in ("close_confirmed", "close_confirmation_failed"):
                continue
            at = str(row.get("at") or row.get("ts") or "")
            if day and not at.startswith(str(day)):
                continue
            pending = row.get("pending") or {}
            unresolved = sum(int(v or 0) for v in pending.values()) if isinstance(pending, dict) else None
            last = {"kind": kind, "at": at, "confirmed": kind == "close_confirmed",
                    "unresolved": unresolved}
        return last

    def _cycle(self):
        """The cycle count. The payload does not carry it yet, so state.json's minute count does."""
        for value, source in ((self.payload.get("cycle"), "payload.cycle"),
                              ((self.payload.get("heartbeat") or {}).get("cycle"), "payload.heartbeat.cycle"),
                              ((self.heartbeat or {}).get("cycle"), "heartbeat.cycle"),
                              (self.state.get("minutes"), "state.json:minutes")):
            if isinstance(value, (int, float)) and value:
                return int(value), source
        return None, None

    def _rules(self):
        """The rule percentages the engine trades on, flattened the way the engine flattens them."""
        cfg = self.config if isinstance(self.config, dict) else {}
        flat = {}
        for part in ("rules", "execution", "session"):
            flat.update(cfg.get(part) or {})
        return flat

    def _near_miss_rows(self):
        rows = [r for r in self._log("decisions.jsonl") if r.get("kind") == "near_miss"]
        return rows

    def _near_miss_minutes(self):
        return [r for r in self._log("decisions.jsonl") if r.get("kind") == "near_miss_minute"]

    def _heartbeat_at(self):
        hb = self.heartbeat or {}
        return (parse_when(hb.get("at"))
                or parse_when((self.payload.get("heartbeat") or {}).get("at"))
                or parse_when(self.payload.get("asof")))

    def _banner(self, hb_at, hb_age):
        market = self.payload.get("market") or (self.payload.get("heartbeat") or {}).get("market")
        if self.fixture:
            return {
                "level": "fixture",
                "headline": "FIXTURE DATA - NOT ENGINE OUTPUT",
                "detail": ("Every figure on this page is synthetic and exists only to prove the "
                           "renderer draws candles, ladders and tables when the engine publishes "
                           "them. Nothing here is a trading result. Do not quote it."),
            }
        if hb_at is None:
            return {
                "level": "stopped",
                "headline": "NO HEARTBEAT",
                "detail": ("No heartbeat file and no heartbeat in the payload, so the page cannot "
                           "tell whether the engine is alive. Treat everything below as of unknown age."),
            }
        if hb_age is not None and hb_age > self.hb_limit:
            closed = str(market or "").upper() in ("CLOSED", "CLOSING")
            detail = ("The engine has not written a heartbeat for %s. Nothing on this page is "
                      "current; the last figures it did write are shown, each with its own time."
                      % _duration(hb_age))
            if closed:
                detail += (" The market is closed, so a quiet engine is expected - but this page is "
                           "not live and no number on it is today's.")
            return {"level": "stopped", "headline": "THE ENGINE HAS NOT REPORTED FOR %s"
                    % _duration(hb_age), "detail": detail}
        if self.clock_mode == "pinned":
            return {
                "level": "replay",
                "headline": "RECORDED SESSION - CLOCK PINNED TO %s" % clock_label(self.now),
                "detail": ("This page is replaying a session that has already ended. Ages and "
                           "staleness are measured against the recording's own clock, not against "
                           "now. It is not a live feed."),
            }
        return {"level": "ok", "headline": "LIVE", "detail": ""}

    def _record_series(self):
        """Write this payload's point to the portal's own series once, before any card reads it.

        The books card has always kept this file; the account cards read the same points for their
        own equity line, which the engine publishes as a snapshot and never as a history.
        """
        self._series = []
        if self.fixture:
            return
        payload = self.payload
        day = str(payload.get("session_date") or "")[:10] or None
        if not day:
            when = parse_when(payload.get("asof"))
            day = when.date().isoformat() if when else None
        accounts = {n: (a or {}).get("equity") for n, a in (payload.get("accounts") or {}).items()}
        if day:
            self._series = record_books(self.home, day, str(payload.get("asof") or ""),
                                        payload.get("books") or {}, accounts=accounts)

    def _account_curve(self, name):
        """This account's equity at every point the portal has recorded, oldest first."""
        out = []
        for pt in getattr(self, "_series", None) or []:
            v = (pt.get("accounts") or {}).get(name)
            if isinstance(v, (int, float)):
                out.append(round(float(v), 2))
        return out

    # ------------------------------------------------------------------ build
    def build(self):
        payload = self.payload
        hb_at = self._heartbeat_at()
        hb_age = int(round((self.now - hb_at).total_seconds())) if hb_at else None
        session_date = (parse_when(payload.get("session_date"))
                        or parse_when(payload.get("asof")))
        self._record_series()
        screens = {
            "dashboard": self._dashboard(),
            "stock": self._stock(),
            "system": self._system(hb_at, hb_age),
        }
        gaps = []
        for name, widgets in screens.items():
            for w in widgets:
                if w["missing"]:
                    gaps.append({"screen": name, "widget": w["title"], "id": w["id"],
                                 "fields": [m["field"] for m in w["missing"]]})
        return {
            "generated_at": datetime.now(timezone.utc).astimezone(ET).isoformat(),
            "clock": {
                "mode": self.clock_mode,
                "now": self.now.isoformat(),
                "label": clock_label(self.now),
                "fixture": self.fixture,
            },
            "poll_ms": self.poll_ms,
            "header": {
                "session_date": session_date.isoformat() if session_date else None,
                "session_label": day_label(session_date),
                "market": payload.get("market") or (payload.get("heartbeat") or {}).get("market"),
                # 2026-12-14: nothing writes CLOSED, so the payload's word freezes at CLOSING after the
                # close and the chip reads CLOSING all evening. The close_confirmed row in the decision
                # chain is the engine's own statement that the session ended; the chip prefers it and
                # names it, and the payload's word stands whenever there is no such row.
                "cycle": self._cycle()[0],
                "cycle_source": self._cycle()[1],
                "feed": payload.get("data_source")
                        or (payload.get("heartbeat") or {}).get("feed")
                        or payload.get("params", {}).get("data_feed"),
                "next_open": payload.get("clock_next_open"),
                "next_open_label": _when_label(payload.get("clock_next_open")),
                "asof_label": clock_label(self.payload_at),
                "halted": payload.get("halted"),
            },
            "banner": self._banner(hb_at, hb_age),
            "sources": self._sources(),
            "screens": screens,
            "gaps": gaps,
        }

    def _sources(self):
        rows = []
        for rel in ("portal_live.json", "heartbeat.json", "state.json",
                    os.path.join("log", "head.json"), "config.json"):
            path = os.path.join(self.home, rel)
            present = os.path.exists(path)
            rows.append({
                "path": rel.replace(os.sep, "/"),
                "present": present,
                "bytes": os.path.getsize(path) if present else None,
                "modified": (datetime.fromtimestamp(os.path.getmtime(path), ET).isoformat()
                             if present else None),
            })
        return rows

    # ------------------------------------------------------------------ dashboard
    def _dashboard(self):
        payload = self.payload
        out = []
        accounts = payload.get("accounts") or {}
        for name in ("A", "B"):
            out.append(self._account_widget(name, accounts.get(name)))
        out.append(self._positions_widget(accounts))
        out.append(self._books_widget())
        out.append(self._funnel_widget())
        out.append(self._rejections_widget())
        out.append(self._divergences_widget())
        out.append(self._refused_widget())
        out.append(self._changes_widget())
        return [w.out(self.now, self.thresholds.get(w.mode)) for w in out]

    def _account_widget(self, name, acct):
        payload = self.payload
        flat = ("equity" in payload or "cash" in payload) and not payload.get("accounts")
        costs = _costs_dict(payload.get("costs"))
        w = Widget("acct.%s" % name, "Account %s" % name, "tick",
                   asof=self.payload_at, asof_source="payload.asof")
        if acct is None and flat and name == "A":
            # One account in this payload. Say so; do not call it A.
            w.title = "Account"
            w.sub = "single account - this payload publishes no A/B split"
            w.data = {
                "label": "ACCOUNT",
                "equity": payload.get("equity"),
                "cash": payload.get("cash"),
                "realized_gross": costs.get("gross_realized", payload.get("realized")),
                "costs_total": costs.get("total"),
                "commission": costs.get("commission_paid"),
                "slippage": costs.get("slippage_modelled"),
                "realized_net": costs.get("net_realized"),
                "unrealized": payload.get("unrealized"),
                "deployed_pct": payload.get("deployed_pct"),
                "pct": payload.get("pct"),
                "positions_open": len(payload.get("positions") or []),
                "positions_max": (payload.get("params") or {}).get("positions_max"),
                "exits": (costs.get("executions") if num(costs.get("executions")) else None),
                "halted": payload.get("halted"),
                "curve": [c.get("v") for c in (payload.get("curve") or []) if num(c.get("v"))],
            }
            w.need("realized_net" in w.data and w.data["realized_net"] is not None, "costs.net_realized")
            w.need(w.data["positions_max"] is not None, "params.positions_max")
            return w
        if acct is None:
            w.data = {}
            w.need(False, "accounts.%s" % name)
            w.note = ("The payload builder publishes `accounts` only when the engine runs two "
                      "accounts; this payload has one or none.")
            return w
        positions = acct.get("positions") or []
        costs = _costs_dict(acct.get("costs"))
        # A position with no unrealized figure would be counted as zero here and the account total
        # would be short by an amount nobody can see. Sum only when every position publishes one;
        # otherwise the total is missing and the widget says which field it needs.
        marks = [_num(p.get("unrealized_pl")) for p in positions if isinstance(p, dict)]
        if not positions:
            unrealized = 0.0        # nothing held is nothing unrealised: a fact, not a gap
        elif any(v is None for v in marks):
            unrealized = None
        else:
            unrealized = round(sum(marks), 2)
        deployed = _num(acct.get("deployed_pct"))
        if deployed is None:
            if not positions:
                deployed = 0.0          # nothing is held, so nothing is deployed: a fact, not a guess
            else:
                vals = []
                for p in positions:
                    q, mark = _num(p.get("qty")), _num(p.get("current_price") or p.get("mark"))
                    if q is None or mark is None:
                        vals = None
                        break
                    vals.append(abs(q) * mark)
                eq = _num(acct.get("equity"))
                if vals is not None and eq:
                    deployed = round(sum(vals) / eq * 100.0, 2)
        w.data = {
            "label": "ACCOUNT %s" % name,
            "equity": acct.get("equity"),
            "cash": acct.get("cash"),
            "realized_gross": costs.get("gross_realized", acct.get("realized")),
            "costs_total": costs.get("total"),
            "commission": costs.get("commission_paid"),
            "slippage": costs.get("slippage_modelled"),
            "realized_net": costs.get("net_realized", _num(acct.get("realized_net"))),
            "unrealized": unrealized,
            "deployed_pct": deployed,
            "pct": _num(acct.get("pct")),
            "positions_open": len(positions),
            "positions_max": (payload.get("params") or {}).get("positions_max"),
            "exits": len(acct.get("trades") or []),
            "halted": acct.get("halted"),
            "curve": ([c.get("v") if isinstance(c, dict) else c for c in (acct.get("curve") or [])
                       if num(c.get("v") if isinstance(c, dict) else c)]
                      or self._account_curve(name)),
        }
        if not costs:
            w.need(False, "accounts.%s.costs" % name,
                   "the builder publishes no per-account cost split")
        if unrealized is None and positions:
            w.need(False, "accounts.%s.positions[].unrealized_pl" % name,
                   "a position carries no unrealized P&L, so this account total would be short by "
                   "an unknown amount")
        if not w.data["curve"]:
            w.need(False, "accounts.%s.curve" % name,
                   "the payload carries no per-account curve and the portal has recorded no point yet")
        if w.data["deployed_pct"] is None:
            w.need(False, "accounts.%s.deployed_pct" % name)
        return w

    def _positions_widget(self, accounts):
        payload = self.payload
        w = Widget("positions", "Open positions", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        groups = []
        if accounts:
            for name in sorted(accounts):
                groups.append((name, accounts[name].get("positions") or []))
        else:
            groups.append(("", payload.get("positions") or []))
        # Stop and target are not in the payload: the levels that exist are resting OCO legs at the
        # broker, written to a small file by broker_orders.py. Broker first, payload second, and a
        # position with neither says which of the two it is missing.
        snap = read_broker(self.home)
        levels = ((snap or {}).get("accounts") or {}) if snap else {}
        rows = []
        for group, positions in groups:
            for p in positions:
                if not isinstance(p, dict):
                    continue
                qty = _num(p.get("qty"))
                symbol = p.get("symbol")
                side = p.get("side") or ("long" if (qty or 0) >= 0 else "short")
                acct_levels = levels.get(group) or {}
                book = acct_levels.get("levels") if isinstance(acct_levels.get("levels"), dict) \
                    else acct_levels
                resting = (book or {}).get(symbol) or {}
                closes = _closing_side(side)
                stop = _num(resting.get("stop"))
                target = _num(resting.get("target"))
                # a leg on the wrong side would close a position of the other side: not this one's
                if closes and resting.get("stop_side") and resting["stop_side"] != closes:
                    stop = None
                if closes and resting.get("target_side") and resting["target_side"] != closes:
                    target = None
                source = "broker" if (stop is not None or target is not None) else None
                if stop is None:
                    stop = _num(_first(p, "stop", "stop_loss"))
                    source = source or ("payload" if stop is not None else None)
                if target is None:
                    target = _num(_first(p, "target", "take_profit"))
                    source = source or ("payload" if target is not None else None)
                rows.append({
                    "account": group,
                    "symbol": symbol,
                    "qty": qty,
                    "side": side,
                    "entry": _num(_first(p, "avg_entry_price", "entry")),
                    "mark": _num(_first(p, "current_price", "mark", "last")),
                    "stop": stop,
                    "target": target,
                    "level_source": source,
                    "resting_legs": _num(resting.get("legs")),
                    "runner": bool(resting.get("runner")),
                    "runner_qty": _num(resting.get("runner_qty")),
                    "target_qty": _num(resting.get("target_qty")),
                    "unrealized": _num(_first(p, "unrealized_pl", "unrealized")),
                })
        failed = {name: (row or {}).get("error") for name, row in levels.items()
                  if isinstance(row, dict) and row.get("error")}
        w.data = {"rows": rows,
                  "levels_asof": (snap or {}).get("asof"),
                  "levels_present": bool(snap),
                  "levels_failed": failed or None}
        if failed:
            w.need(False, "broker.open_orders",
                   "the broker snapshot could not read %s (%s)"
                   % (", ".join(sorted(failed)), "; ".join(sorted(set(failed.values())))))
        w.empty = not rows
        if not rows:
            w.note = ("No open positions at %s. Flat is a fact, not a gap: the payload carries an "
                      "empty positions list." % clock_label(self.payload_at))
        else:
            bare = [r for r in rows if r["stop"] is None and r["target"] is None]
            if bare and not snap:
                w.need(False, "positions[].stop",
                       "the payload carries no bracket level for %s and no broker snapshot has "
                       "been written at %s"
                       % (", ".join(sorted({r["symbol"] for r in bare})),
                          broker_file(self.home).replace(self.home, "<home>")))
            elif bare:
                w.need(False, "positions[].stop",
                       "%s has no resting stop or target order at the broker, and the payload "
                       "carries no bracket level" % ", ".join(sorted({r["symbol"] for r in bare})))
            elif snap and any(r["stop"] is None for r in rows):
                w.need(False, "positions[].stop",
                       "a resting limit is there but no stop leg; the position is not protected")
            elif snap and any(r["target"] is None for r in rows):
                w.need(False, "positions[].target",
                       "a resting stop is there but no limit leg; the position has no target")
        return w

    def _books_widget(self):
        payload = self.payload
        w = Widget("books", "The books", "minute", asof=self.payload_at,
                   asof_source="payload.asof")
        # These are model runs, not accounts. The label is part of the card, not a footnote, because
        # a realised figure that reads like money is the one thing this card must never be.
        w.sub = "MODEL · SIMULATION"
        books = payload.get("books")
        paired = payload.get("paired") or {}
        if not books:
            w.need(False, "books", "no virtual book summary in the payload")
            if paired:
                w.data = {"paired": paired}
            return w
        # The eight the replay measures first, then anything else the engine published. The live
        # payload carries an `M` book the replay has no counterpart for, and a card that drew nine
        # rows under the title "the eight books" was telling the reader the wrong count.
        rows, absent, others = [], [], []
        for name in BOOKS_EIGHT:
            b = books.get(name)
            if b is None:
                # a book with no row has not traded yet: absent, never a zero that reads as "flat"
                absent.append(name)
                continue
            b = b or {}
            rows.append({"book": name, "entries": b.get("entries"), "exits": b.get("exits"),
                         "realized": b.get("realized"), "measured": True})
        for name in sorted(n for n in books if n not in BOOKS_EIGHT):
            b = books[name] or {}
            others.append({"book": name, "entries": b.get("entries"), "exits": b.get("exits"),
                           "realized": b.get("realized"), "measured": False})
        published = [r for r in rows if isinstance(r["realized"], (int, float))]
        total = round(sum(r["realized"] for r in published), 2) if published else None
        day = str(payload.get("session_date") or "")[:10] or None
        if not day:
            # The engine payload carries no session_date; its asof is the payload minute,
            # and the day that minute belongs to is the day the point belongs to.
            _when = parse_when(payload.get("asof"))
            day = _when.date().isoformat() if _when else None
        asof = str(payload.get("asof") or "")
        series, series_error = [], None
        if not self.fixture and day:
            series = record_books(self.home, day, asof, books)
            # only this render's attempt counts: a stale error from an earlier payload would put a
            # filesystem complaint on a page that has nothing to do with it
            if SERIES_READ_ERROR:
                series_error = ("could not read the series file (%s) and left it untouched"
                                % SERIES_READ_ERROR)
            elif len(series) < 2 and SERIES_WRITE_ERROR:
                series_error = "could not write the series file (%s)" % SERIES_WRITE_ERROR
        # 2026-12-14: the engine's writer has two market states, not three. `write_heartbeat` sets
        # "OPEN" if not force_flat else "CLOSING" (monday/engine.py:900) and nothing in the tree ever
        # writes "CLOSED", so a gate on "CLOSED" alone could never open. Today's payload froze at
        # CLOSING when the 16:00 close one-shot wrote it and exited, and the card showed no settle
        # line at all. What the gate is really asking is whether the session has been flattened,
        # which is what CLOSING means here. The day's confirmation is then taken from the engine's
        # own session_end rather than assumed: a flatten whose confirmation failed is not a settled
        # day, and the card says so instead of printing the word over it.
        is_flat = str(payload.get("market") or "").upper() in ("CLOSED", "CLOSING")
        confirm = self._last_confirmation(day)
        # 2026-12-14: the card must not print "close not confirmed" beside a chip that says CLOSED.
        # Both read the same word now: the payload's when it has one, the decision log's while the
        # payload is still CLOSING. The wording follows that word, so the page cannot contradict
        # itself, and it names the payload as the source whenever the payload is the source.
        # 2026-12-15: the word is the payload's and only the payload's. The decision log's
        # close_confirmed is evidence that the accounts finished flat, not evidence about the market
        # word, so it supplies the confirmation sentence below and never the chip.
        word = str(payload.get("market") or "").upper()
        from_payload = isinstance(payload.get("close_confirmed"), bool)
        confirmed = payload.get("close_confirmed")
        if not isinstance(confirmed, bool):
            confirmed = confirm.get("confirmed") if confirm else None
        unresolved = confirm.get("unresolved") if confirm else None
        log_ref = ("log/decisions.jsonl: %s at %s" % (confirm.get("kind"), confirm.get("at"))
                   if confirm else None)
        reason = payload.get("market_reason")
        orders = ("%d order%s unresolved" % (unresolved, "" if unresolved == 1 else "s")
                  if isinstance(unresolved, int) else None)
        if word == "CLOSED":
            if confirmed is True:
                close_text = ("close confirmed by the payload's own record" if from_payload
                              else ("close confirmed (%s)" % log_ref if log_ref
                                    else "close confirmed"))
            elif confirmed is False:
                close_text = ("the payload says CLOSED; %s" % (
                    reason or ("the decision log's last record is a failed confirmation (%s)"
                               % (orders or "orders unresolved"))))
            else:
                close_text = ("the payload says CLOSED; neither the payload nor the decision log "
                              "records a confirmation for the day")
        elif confirmed is False:
            close_text = ("close not confirmed: %s" % reason if reason
                          else "close not confirmed (%s)" % (orders or "orders unresolved"))
        elif confirmed is True:
            close_text = ("close confirmed (%s)" % log_ref if log_ref else "close confirmed")
        else:
            close_text = "close not yet confirmed"
        settled = None
        if is_flat and total is not None:
            settled = {"day": day, "total": total, "books": len(published),
                       "absent": len(absent), "eight": len(BOOKS_EIGHT),
                       "confirmed": confirmed,
                       "confirmation": confirm.get("kind") if confirm else None,
                       "confirmed_at": confirm.get("at") if confirm else None,
                       "unresolved": unresolved,
                       "close_word": word, "close_text": close_text,
                       "source": ("the total is the payload's own book rows; the confirmation "
                                  "wording is the payload's close_confirmed and market_reason when "
                                  "it publishes them, and log/decisions.jsonl otherwise")}
        w.data = {"rows": rows, "others": others, "paired": paired or None, "absent": absent,
                  "total": total, "published": len(published),
                  # every count the card prints comes from the rows it drew, never from a literal
                  "rows_drawn": len(rows) + len(absent) + len(others),
                  "eight": len(BOOKS_EIGHT),
                  "published_all": len(published) + len([r for r in others
                                                         if isinstance(r["realized"], (int, float))]),
                  "settled": settled,
                  "series": [{"t": pt["t"], "total": pt["total"]} for pt in series
                             if pt.get("total") is not None],
                  "series_from": series[0]["t"] if series else None,
                  "series_error": series_error}
        w.note = ("No orders are sent for these books: their realised figure is what the model "
                  "would have made, not money in either account. Closed trades only, so a book "
                  "holding an open position shows nothing for it until it exits, and the payload "
                  "does not say which book a position belongs to, so there is no per-book mark to "
                  "draw.")
        if not paired:
            w.need(False, "paired", "no paired A/B ledger summary in the payload")
        return w

    def _carried(self, w):
        """Mark a per-name card whose rows are an older set than the payload's clock.

        2026-12-14: the writer publishes `signals_asof` (when the rows were produced),
        `signals_state` ("live", "live_empty", "carried" or "never_published"), `signals_carried_from`
        and its own `signals_note`. A card stamped with the payload clock would read a carried screen
        as this minute's. Only a carried or never-published set is marked; a live set is left exactly
        as it was, and a payload with none of these fields behaves as before.
        """
        p = self.payload or {}
        state = str(p.get("signals_state") or "").strip().lower()
        frm = p.get("signals_carried_from")
        if not (frm or state in ("carried", "never_published")):
            return w
        asof = parse_when(p.get("signals_asof")) or parse_when(frm)
        at = asof.isoformat() if asof is not None else None
        w.data["carried"] = {"asof": at, "label": _when_label(at) if at else None,
                             "from": frm, "state": state or None,
                             "note": p.get("signals_note")}
        if asof is not None:
            w.asof = asof
            w.asof_source = "payload.signals_asof"
        return w

    def _funnel_widget(self):
        """How far down the seven conditions the field got, counted from the engine's own verdicts.

        `signals[]` in the payload carries, for every name the engine scored this cycle, the list of
        conditions that failed. The card counts those lists; it never judges a name itself. A gate is
        kept out of the ladder: `no_quote` says the quote was never subscribed for that name, so the
        quote is a number nobody asked for, not a miss.
        """
        payload = self.payload
        w = Widget("funnel", "Signal funnel", "minute", asof=self.payload_at,
                   asof_source="payload.asof")
        native = payload.get("funnel")
        if native:
            w.data = dict(native)
            w.data.setdefault("basis", "published by the engine for this cycle")
            return self._carried(w)
        rows = self._signals()
        if not rows:
            w.need(False, "funnel",
                   "the payload carries neither a funnel block nor the per-name verdicts to count")
            return self._carried(w)
        scored, gate_count, hist = [], {}, {}
        for s in rows:
            fails = [f for f in (s.get("fail") or [])]
            gates = [f for f in fails if f in GATES]
            for g in gates:
                gate_count[g] = gate_count.get(g, 0) + 1
            score = s.get("score")
            if isinstance(score, int):
                hist[score] = hist.get(score, 0) + 1
            scored.append({"symbol": s.get("symbol"), "rank": s.get("rank"), "score": score,
                           "fail": [f for f in fails if f in SEVEN], "gates": gates})
        ladder, reached = [], list(scored)
        for cid in SEVEN:
            passed = [n for n in reached if cid not in n["fail"]]
            step = {"id": cid, "label": COND_SHORT[cid], "of": len(reached), "pass": len(passed),
                    # on its own, ignoring the conditions before it: the ladder's own denominators
                    # collapse to nothing on a day when c1 fails for every name, and the bar has to
                    # still show which condition is the binding one
                    "solo": len([n for n in scored if cid not in n["fail"]])}
            if cid == "c7":
                # the spread is the one condition that needs a quote, and a quote is subscribed only
                # for a name whose other six held: say how many of them had one to be judged on
                step["quote_missing"] = len([n for n in reached if n["gates"]])
            ladder.append(step)
            reached = passed
        ready = [n for n in reached if not n["gates"]]
        best = sorted([n for n in scored if isinstance(n["score"], int)],
                      key=lambda n: (-n["score"], n["rank"] if isinstance(n["rank"], int) else 999))[:6]
        misses = self._near_miss_rows()
        minutes = self._near_miss_minutes()
        by_cond = {}
        for m in minutes:
            for k, v in (m.get("by_condition") or {}).items():
                by_cond[k] = by_cond.get(k, 0) + int(v or 0)
        session_best, seen = [], set()
        for r in reversed(misses):
            sym = r.get("symbol")
            if sym in seen:
                continue
            seen.add(sym)
            session_best.append({"symbol": sym, "minute": r.get("minute"),
                                 "failed": r.get("failed"), "score": r.get("score"),
                                 "ask": r.get("ask"), "spread_pct": r.get("spread_pct"),
                                 "stock_gain": r.get("stock_gain"), "qqq_gain": r.get("qqq_gain")})
            if len(session_best) >= 6:
                break
        cycle, cycle_source = self._cycle()
        w.data = {
            "minute": payload.get("minute"),
            "cycle": cycle,
            "cycle_source": cycle_source,
            "scored": len(scored),
            "in_play": len([n for n in scored if not n["gates"]]),
            "ladder": ladder,
            "all_seven": len(ready),
            "score_hist": [{"score": k, "count": hist[k]} for k in sorted(hist)],
            "best": best,
            "gates": [{"id": g, "label": GATE_SHORT.get(g, g), "count": gate_count[g]}
                      for g in sorted(gate_count, key=lambda g: -gate_count[g])],
            "gaps_logged": self._gap_reasons(),
            "session": {"near_miss_names": len(misses), "near_miss_minutes": len(minutes),
                        "by_condition": [{"id": k, "count": by_cond[k]}
                                         for k in sorted(by_cond, key=lambda k: -by_cond[k])],
                        "best": session_best},
            "basis": ("counted from the per-name verdicts the engine published for this cycle "
                      "(signals[]). A gate is not a failed condition: it says the numbers could not "
                      "be read, so gated names are counted on their own row, never in the ladder."),
        }
        return self._carried(w)

    def _rejections_widget(self):
        """What stopped the names that did not fire, by condition and by entry rule.

        Two different facts, kept apart: the seven condition counts are this cycle's per-name
        verdicts, and the rules below them are the engine's own rejection rows for the session, one
        row per account and name at the minute it refused an entry it would otherwise have taken.
        """
        payload = self.payload
        w = Widget("rejections", "Rejected by condition", "minute", asof=self.payload_at,
                   asof_source="payload.asof")
        rows = self._signals()
        rej = payload.get("rejections") or {}
        conds = {}
        for cid in SEVEN:
            if isinstance(rej.get(cid), (int, float)):
                conds[cid] = int(rej[cid])
        if not conds and rows:
            for cid in SEVEN:
                conds[cid] = 0
            for s in rows:
                gated = [f for f in (s.get("fail") or []) if f in GATES]
                for f in (s.get("fail") or []):
                    # c7 is the spread, and a spread needs a quote: a name whose quote was never
                    # subscribed is not a wide spread, so it is not counted here
                    if f == "c7" and gated:
                        continue
                    if f in SEVEN:
                        conds[f] = conds.get(f, 0) + 1
        log = self._log("rejections.jsonl")
        reasons = {}
        for r in log:
            for f in (r.get("failed") or ["not stated"]):
                reasons[f] = reasons.get(f, 0) + 1
        for key, value in rej.items():
            if key in SEVEN or not isinstance(value, (int, float)):
                continue
            reasons.setdefault(key, int(value))
        if not conds and not reasons:
            w.need(False, "rejections",
                   "neither this cycle's per-name verdicts nor the engine's rejection rows are readable")
            return w
        order = [k for k in ("max_positions", "cooldown_30m", "no_reentry_after_stop",
                             "max_invested_pct", "daily_stop", "paper_check_missing",
                             "decision_ask_below_opening_range") if k in reasons]
        order += [k for k in sorted(reasons) if k not in order]
        w.data = {
            "conditions": [{"label": k, "count": conds.get(k)} for k in SEVEN],
            "gates": [{"label": REJECT_SHORT.get(k, k), "count": reasons[k]} for k in order],
            "total": len(log) or None,
            "session_total": len(log),
            "minute": payload.get("minute"),
            "basis": ("the seven condition counts are this cycle's per-name verdicts; the rules "
                      "below are the engine's own rejection rows for the session (rejections.jsonl), "
                      "one row per account and name at the minute it refused"),
        }
        if not log:
            w.note = ("The engine has written no rejection row this session: nothing it would have "
                      "taken was refused.")
        return w

    def _divergences_widget(self):
        payload = self.payload
        w = Widget("divergences", "Divergences", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        div = payload.get("divergences")
        if div is None:
            w.need(False, "divergences", "no reconciliation divergence list in the payload")
            return w
        w.data = {"rows": [_event_row(d) for d in div]}
        w.empty = not div
        return w

    def _refused_widget(self):
        payload = self.payload
        w = Widget("refused_quotes", "Refused quotes", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        rows = payload.get("refused_quotes")
        if rows is None:
            w.need(False, "refused_quotes", "refused quotes are logged, but not published")
            return w
        w.data = {"rows": rows}
        w.empty = not rows
        return w

    def _changes_widget(self):
        """What changed in the session, in the engine's own words, newest first.

        Read from decisions.jsonl, the rows the hash chain covers. A measurement is not a change, so
        the list carries the decisions that moved something - an entry, a fill, an exit, a level that
        could not be posted, a stop that fired - and says how many rows it left out.
        """
        payload = self.payload
        w = Widget("changes", "What changed in the session", "event",
                   asof=self.payload_at, asof_source="payload.asof")
        native = payload.get("changes")
        if native:
            w.data = {"rows": [{"at": c.get("at"), "what": c.get("what") or c.get("text"),
                                "why": c.get("why")} for c in native if isinstance(c, dict)]}
            w.empty = not w.data["rows"]
            return w
        rows = self._log("decisions.jsonl")
        if not rows:
            w.need(False, "changes", "decisions.jsonl is absent or empty")
            return w
        out, skipped, last_at = [], 0, None
        for r in reversed(rows):
            at = r.get("at") or r.get("ts_et") or _hhmm(r.get("ts"))
            if at:
                last_at = at
            text, why = change_text(r)
            if text is None:
                skipped += 1
                continue
            out.append({"at": at or last_at, "what": text, "why": why, "kind": r.get("kind")})
            if len(out) >= 10:
                break
        w.data = {"rows": out, "skipped_rows": skipped, "basis": "decisions.jsonl, newest first"}
        w.empty = not out
        return w

    def _stock(self):
        payload = self.payload
        stock = payload.get("stock") or self._stock_block()
        symbol = stock.get("symbol")
        out = []
        out.append(self._stock_header(stock, symbol))
        out.append(self._candles_widget(stock, symbol))
        out.append(self._conditions_widget(stock, symbol))
        out.append(self._volume_widget(stock, symbol))
        out.append(self._forming_widget(stock, symbol))
        out.append(self._feedmap_widget(stock))
        out.append(self._names_widget(payload, symbol))
        return [w.out(self.now, self.thresholds.get(w.mode)) for w in out]

    def _stock_block(self):
        """The name closest to firing, with everything the page can say about it from published data.

        The payload carries no stock block, so this picks the name with the highest score this cycle
        (ties broken by rank) and assembles the block from files the engine wrote: its bars, its
        per-name verdicts, its recorded near-miss values, and the rule percentages in config.json.
        The two numbers it cannot assemble are the session VWAP and EMA9 - indicators only the engine
        computes - and the block says so instead of guessing them.
        """
        rows = self._signals()
        if not rows:
            return {}
        scored = [s for s in rows if isinstance(s.get("score"), int)]
        if not scored:
            return {}
        def _gated(s):
            return bool([f for f in (s.get("fail") or []) if f in GATES])
        scored.sort(key=lambda s: (_gated(s), -int(s["score"]),
                                   s.get("rank") if isinstance(s.get("rank"), int) else 999))
        pick = scored[0]
        symbol = pick.get("symbol")
        bars = (self._bars().get(symbol) or [])
        rules = self._rules()
        mult = rules.get("volume_mult", 1.5)
        stop_pct = rules.get("stop_loss_pct")
        target_pct = rules.get("take_profit_pct")
        candles = [{"at": _hhmm(b.get("t")), "o": b.get("o"), "h": b.get("h"), "l": b.get("l"),
                    "c": b.get("c"), "v": b.get("v")} for b in bars if _hhmm(b.get("t"))]
        orh = orl = None
        for b in candles:
            if b["at"] and "09:30" <= b["at"] <= "09:34":
                orh = b["h"] if orh is None else max(orh, b["h"])
                orl = b["l"] if orl is None else min(orl, b["l"])
        last = candles[-1] if candles else {}
        first = candles[0] if candles else {}
        day_open = first.get("o")
        last_close = last.get("c")
        chg = ((float(last_close) / float(day_open) - 1) * 100.0
               if day_open and last_close is not None else None)
        miss = None
        for r in reversed(self._near_miss_rows()):
            if r.get("symbol") == symbol:
                miss = r
                break
        base = ((self.state.get("vol_base") or {}).get(symbol) or {})
        minute = last.get("at")
        base_v = base.get(minute) if minute else None
        ask = pick.get("ask")
        fails = [f for f in (pick.get("fail") or []) if f in SEVEN]
        gates = [f for f in (pick.get("fail") or []) if f in GATES]
        qqq_gain = None
        qb = self._bars().get(str(rules.get("benchmark") or "QQQ"))
        if qb:
            qc = [{"at": _hhmm(b.get("t")), "o": b.get("o"), "c": b.get("c")} for b in qb if _hhmm(b.get("t"))]
            if qc and qc[0].get("o"):
                qqq_gain = (float(qc[-1]["c"]) / float(qc[0]["o"]) - 1) * 100.0
        stock_gain = chg
        cond_rows = []
        for cid in SEVEN:
            row = {"id": cid, "label": COND_SHORT[cid], "pass": cid not in fails}
            if cid == "c1":
                row["value"] = ("close %s vs opening-range high %s" % (_px(last_close), _px(orh))
                                if orh else None)
                row["needs"] = ("a one-minute close above %s with the ask above it" % _px(orh)
                                if orh else None)
            elif cid == "c2":
                row["value"] = None
                row["needs"] = "a close above the session VWAP (the engine's VWAP is not in this payload)"
            elif cid == "c3":
                row["value"] = None
                row["needs"] = "a close above EMA9 (the engine's EMA9 is not in this payload)"
            elif cid == "c4":
                row["value"] = ("close %s vs open %s" % (_px(last_close), _px(last.get("o")))
                                if last else None)
                row["needs"] = ("a close above %s" % _px(last.get("o"))) if last else None
            elif cid == "c5":
                if base_v and last.get("v") is not None:
                    row["value"] = ("%s vs 1.5x %s = %s for %s"
                                    % (_fmt_int(last.get("v")), _fmt_int(base_v),
                                       _fmt_int(float(base_v) * float(mult)), minute))
                    row["needs"] = ("at least %s in the %s minute"
                                    % (_fmt_int(float(base_v) * float(mult)), minute))
                else:
                    row["value"] = None
                    row["needs"] = "a volume baseline for this minute (state.json vol_base)"
            elif cid == "c6":
                if stock_gain is not None and qqq_gain is not None:
                    row["value"] = ("stock %+.2f%% vs QQQ %+.2f%% from their own opens"
                                    % (stock_gain, qqq_gain))
                    row["needs"] = ("a gain above QQQ's %+.2f%%" % qqq_gain)
                else:
                    row["value"] = None
                    row["needs"] = None
            elif cid == "c7":
                spread = miss.get("spread_pct") if miss else None
                cap = rules.get("max_spread_pct", 0.3)
                row["value"] = ("%.3f%% against a %.2f%% cap" % (float(spread), float(cap))
                                if spread is not None else None)
                row["needs"] = "a spread at or under %.2f%%" % float(cap)
            cond_rows.append(row)
        entry = ask
        levels = {}
        if entry is not None:
            levels = {"entry": round(float(entry), 2),
                      "stop": rule_level(entry, -float(stop_pct)) if stop_pct is not None else None,
                      "target": rule_level(entry, float(target_pct)) if target_pct is not None else None,
                      "basis": ("the entry is the ask the engine published for this name; the stop "
                                "and target are the configured rules (%.2f%% under, %.2f%% over) "
                                "applied to it, which is what the engine sends when the name fires"
                                % (float(stop_pct or 0), float(target_pct or 0)))}
        return {
            "symbol": symbol,
            "last": last_close,
            "change_pct": round(chg, 2) if chg is not None else None,
            "rank": pick.get("rank"),
            "spread_pct": (miss or {}).get("spread_pct"),
            "score": pick.get("score"),
            "failed": fails + gates,
            "from_open_pct": round(chg, 2) if chg is not None else None,
            "candles": candles,
            "opening_range": ({"high": round(orh, 2), "low": round(orl, 2)}
                              if orh is not None and orl is not None else None),
            "orh": round(orh, 2) if orh is not None else None,
            "orl": round(orl, 2) if orl is not None else None,
            "vwap": None,
            "ema9": None,
            "conditions": cond_rows,
            "conditions_at": minute,
            "entry": levels.get("entry"),
            "stop": levels.get("stop"),
            "target": levels.get("target"),
            "levels": levels,
            "volume": {"bars": [{"at": b["at"], "v": b["v"], "o": b["o"], "c": b["c"]} for b in candles],
                       "mult": mult,
                       "base": {m: v for m, v in base.items() if isinstance(v, (int, float))}},
            "forming": self._forming(pick, last),
            "sources": [
                {"what": "price, candles, opening range", "source": "log/bars.jsonl (the engine's SIP bars)"},
                {"what": "which conditions passed", "source": "portal_live.json signals[] (the engine's verdicts)"},
                {"what": "spread, gains on a near miss", "source": "log/decisions.jsonl near_miss rows"},
                {"what": "volume baseline", "source": "state.json vol_base (20 sessions)"},
                {"what": "stop and target percentages", "source": "config.json rules"},
            ],
            "derived": True,
            "note": ("assembled by the portal from the engine's own files: the payload carries no "
                     "stock block yet, and the engine publishes no per-name VWAP or EMA9 value, so "
                     "those two rows show the verdict and not a number"),
        }

    def _forming(self, pick, last):
        """The minute in progress, from the heartbeat and the last closed bar."""
        hb = self.heartbeat or {}
        last_ts = parse_when(hb.get("last_bar_ts")) or parse_when(hb.get("at"))
        now = self.now
        if last_ts is None:
            return {}
        closes = 60 - now.second
        return {"at": now.strftime("%H:%M"),
                "last_closed": last.get("at"),
                "last_close": last.get("c"),
                "closes_in_sec": closes,
                "decision_at": (now + timedelta(seconds=closes + 1)).strftime("%H:%M:%S"),
                "quote_age_sec": hb.get("feed_age_sec")}

    def _gap_reasons(self):
        """What the engine itself logged as unevaluable, by reason, from log/data_gap.jsonl.

        A name the engine could not evaluate is a fact about the feed, not about the name, and it is
        the reason a condition can read zero for every name at once. The card says it in the engine's
        own words instead of leaving the reader to guess.
        """
        rows = self._log("data_gap.jsonl")
        by = {}
        for r in rows:
            why = r.get("reason") or "unstated"
            rec = by.setdefault(why, {"reason": why, "names": 0, "rows": 0,
                                      "first": None, "detail": r.get("detail")})
            rec["rows"] += 1
            if r.get("detail"):
                rec["detail"] = r.get("detail")
            at = r.get("at") or r.get("minute")
            if at and (rec["first"] is None or str(at) < str(rec["first"])):
                rec["first"] = at
        out = []
        for rec in sorted(by.values(), key=lambda x: -x["rows"])[:4]:
            rec["names"] = rec["rows"]
            out.append(rec)
        return out

    def _cooldowns(self):
        """Every name an account cannot buy right now, and why, from the session state."""
        rules = self._rules()
        minutes = int(rules.get("cooldown_minutes", 30) or 30)
        out = {}
        for name, acc in (self.state.get("accounts") or {}).items():
            for sym, ts in (acc.get("blocked") or {}).items():
                when = parse_when(ts)
                if when is not None and when.tzinfo is not None:
                    when = when.astimezone(ET)
                until = (when + timedelta(minutes=minutes)) if when else None
                out.setdefault(sym, []).append({
                    "account": name, "kind": "cooldown",
                    "from": when.strftime("%H:%M") if when else None,
                    "until": until.strftime("%H:%M") if until else None,
                    "minutes": minutes})
            for sym in (acc.get("stopped") or []):
                out.setdefault(sym, []).append({"account": name, "kind": "no_reentry"})
        return out

    def _stock_header(self, stock, symbol):
        payload = self.payload
        w = Widget("stock.header", "Single stock", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        row = None
        for s in (payload.get("signals") or []) + (payload.get("watch") or []):
            if s.get("symbol") == symbol:
                row = s
                break
        if symbol is None:
            w.need(False, "stock.symbol",
                   "the payload carries no stock block and does not name a symbol")
            return w
        w.sub = symbol
        w.data = {
            "symbol": symbol,
            "last": (stock.get("last") if num(stock.get("last")) else (row or {}).get("last")),
            "change_pct": (stock.get("change_pct") if num(stock.get("change_pct"))
                           else (row or {}).get("chg")),
            "rank": (stock.get("rank") if stock.get("rank") is not None else (row or {}).get("rank")),
            "spread_pct": stock.get("spread_pct"),
            "score": (row or {}).get("score"),
            "failed": (row or {}).get("fail") or [],
            "from_open_pct": stock.get("from_open_pct"),
        }
        for key in ("rank", "spread_pct", "from_open_pct"):
            if w.data.get(key) is None:
                w.need(False, "stock.%s" % key)
        return w

    def _candles_widget(self, stock, symbol):
        w = Widget("stock.candles", "One-minute candles", "minute",
                   asof=self._at_hhmm((stock.get("candles") or [{}])[-1].get("at"))
                   if stock.get("candles") else None,
                   asof_source="stock.candles[-1].at")
        bars = stock.get("candles")
        if not bars:
            w.need(False, "stock.candles", "no per-minute OHLC in the payload")
            w.need(False, "stock.opening_range")
            w.need(False, "stock.orh")
            w.need(False, "stock.vwap")
            w.need(False, "stock.ema9")
            return w
        w.data = {
            "bars": bars,
            "opening_range": stock.get("opening_range"),
            "orh": stock.get("orh"),
            "vwap": stock.get("vwap"),
            "ema9": stock.get("ema9"),
            "stop": stock.get("stop"),
            "target": stock.get("target"),
            "entry": stock.get("entry"),
            "volume": stock.get("volume"),
            "minute_log": bars[-6:],
        }
        for key in ("opening_range", "orh"):
            if w.data.get(key) is None:
                w.need(False, "stock.%s" % key, "no 09:30-09:34 bar for this name in the log")
        for key in ("vwap", "ema9"):
            if w.data.get(key) is None:
                if stock.get("derived"):
                    # the engine publishes the verdict for conditions 2 and 3 but not the indicator
                    # itself; the card says so once instead of listing two absent fields
                    w.note = ("No VWAP or EMA9 line: the engine publishes the pass/fail for those two "
                              "conditions and not the value behind them.")
                else:
                    w.need(False, "stock.%s" % key)
        return w

    def _conditions_widget(self, stock, symbol):
        w = Widget("stock.conditions", "The seven conditions", "minute",
                   asof=self._at_hhmm(stock.get("conditions_at")),
                   asof_source="stock.conditions_at", pinned=True)
        conds = stock.get("conditions")
        if not conds:
            w.need(False, "stock.conditions",
                   "the payload carries a pass/fail list per name, not each condition's value")
            w.need(False, "stock.conditions_at")
            return w
        w.data = {"rows": conds, "at": stock.get("conditions_at"),
                  "next": stock.get("what_happened_next")}
        return w

    def _volume_widget(self, stock, symbol):
        w = Widget("stock.volume", "Volume", "minute",
                   asof=self._at_hhmm((stock.get("candles") or [{}])[-1].get("at"))
                   if stock.get("candles") else None,
                   asof_source="stock.candles[-1].at")
        vol = stock.get("volume")
        if not vol:
            w.need(False, "stock.volume", "no volume series against the 20-session average")
            return w
        w.data = dict(vol)
        if not w.data.get("bars") and stock.get("candles"):
            # the same published candles carry the volume; reuse them rather than ask again
            w.data["bars"] = [{"at": b.get("at"), "v": b.get("v"), "o": b.get("o"), "c": b.get("c")}
                              for b in stock.get("candles") or []]
        return w

    def _forming_widget(self, stock, symbol):
        w = Widget("stock.forming", "The forming candle", "tick",
                   asof=self._at_hhmm((stock.get("forming") or {}).get("at")),
                   asof_source="stock.forming.at")
        f = stock.get("forming")
        if not f:
            w.need(False, "stock.forming", "no forming-candle record in the payload")
            return w
        w.data = dict(f)
        return w

    def _feedmap_widget(self, stock):
        w = Widget("stock.feedmap", "What feeds this screen", "event",
                   asof=self.payload_at, asof_source="payload.asof")
        rows = stock.get("sources")
        if not rows:
            w.need(False, "stock.sources", "the payload does not declare which feed feeds each element")
            return w
        w.data = {"rows": rows}
        return w

    def _names_widget(self, payload, selected):
        """Every name the engine scored, the nearest first, with the levels and what it waits on.

        The table is the answer to "which stock passed how many conditions, and where would we enter
        and leave": the score and the failing conditions are the engine's verdicts, the entry is the
        ask it published, and the stop and target are the configured rules applied to that ask.
        """
        w = Widget("stock.names", "Names on this payload", "minute", asof=self.payload_at,
                   asof_source="payload.asof")
        rows = payload.get("signals") or payload.get("watch")
        if not rows:
            w.need(False, "signals | watch", "no per-name list in the payload")
            return self._carried(w)
        rules = self._rules()
        stop_pct = rules.get("stop_loss_pct")
        target_pct = rules.get("take_profit_pct")
        cool = self._cooldowns()
        bars = self._bars()
        out = []
        for r in rows:
            fails = [f for f in (r.get("fail") or [])]
            conds = [f for f in fails if f in SEVEN]
            gates = [f for f in fails if f in GATES]
            sym_bars = bars.get(r.get("symbol")) or []
            last_px = sym_bars[-1].get("c") if sym_bars else None
            day_open = sym_bars[0].get("o") if sym_bars else None
            chg = None
            if last_px is not None and day_open:
                chg = round((float(last_px) / float(day_open) - 1) * 100.0, 2)
            # a gated name has no live quote: the ask in the payload is the fallback the engine
            # writes when it has none, and a level built on it would be a price nobody could trade
            ask = r.get("ask") if not gates else None
            levels = {}
            if ask is not None and stop_pct is not None and target_pct is not None:
                levels = {"entry": round(float(ask), 2),
                          "stop": rule_level(ask, -float(stop_pct)),
                          "target": rule_level(ask, float(target_pct))}
            waiting = None
            if conds:
                waiting = COND_SHORT.get(conds[0], conds[0])
                if len(conds) > 1:
                    waiting += " (+%d more)" % (len(conds) - 1)
            elif gates:
                waiting = GATE_SHORT.get(gates[0], gates[0])
            if gates and conds:
                waiting = (waiting or "") + " · no live quote yet"
            out.append({
                "symbol": r.get("symbol"), "last": r.get("last") or last_px,
                "chg": r.get("chg") if r.get("chg") is not None else chg,
                "ask": ask, "bid": r.get("bid"),
                "signal": r.get("signal"), "score": r.get("score"), "ready": r.get("ready"),
                "fail": conds, "gates": gates, "waiting": waiting,
                "entry": levels.get("entry"), "stop": levels.get("stop"),
                "target": levels.get("target"),
                "cooldown": cool.get(r.get("symbol")) or [],
                "selected": r.get("symbol") == selected,
            })
        out.sort(key=lambda n: (-(n["score"] if isinstance(n["score"], int) else -1),
                                n["symbol"] or ""))
        w.data = {"rows": out, "shown": len(out),
                  "basis": ("score and failing conditions are the engine's verdicts for this cycle; "
                            "entry is the ask it published; stop and target are the configured "
                            "%.2f%% / %.2f%% applied to that ask" % (float(stop_pct or 0),
                                                                     float(target_pct or 0)))}
        w.empty = not out
        return self._carried(w)

    def _system(self, hb_at, hb_age):
        out = [self._market_widget(), self._source_widget(), self._heartbeat_widget(hb_at, hb_age),
               self._fingerprint_widget(), self._chain_widget(), self._timers_widget(),
               self._latency_widget(), self._session_rejections_widget(), self._shadow_widget()]
        return [w.out(self.now, self.thresholds.get(w.mode)) for w in out]

    def _market_widget(self):
        payload = self.payload
        session = payload.get("session") or {}
        hours = self.state.get("session_hours") or {}
        accounts = self.state.get("accounts") or {}
        positions = sum(len(a.get("positions") or []) for a in accounts.values())
        orders = sum(len(a.get("pending") or []) for a in accounts.values())
        w = Widget("sys.market", "Market", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        when = self.payload_at or parse_when(payload.get("asof"))
        last = self._last_confirmation(when.date().isoformat()) if when is not None else None
        # 2026-12-14: the writer publishes its own close_confirmed beside the word. The page reads
        # that first and keeps the decision log as the fallback for a payload that does not carry it.
        own = payload.get("close_confirmed")
        w.data = {
            "status": payload.get("market") or (self.heartbeat or {}).get("market"),
            "market_reason": payload.get("market_reason"),
            "close_confirmed": own if isinstance(own, bool) else (last or {}).get("confirmed"),
            "close_record": (None if isinstance(own, bool) else
                             ("log/decisions.jsonl: %s at %s" % (last.get("kind"), last.get("at"))
                              if last else None)),
            "next_open": payload.get("clock_next_open"),
            "next_open_label": _when_label(payload.get("clock_next_open")),
            "session_date": payload.get("session_date") or self.state.get("session_date"),
            "opened": session.get("opened") or hours.get("open"),
            "closed": session.get("closed") or hours.get("close"),
            "flat_by": hours.get("flat_by") or (self._rules().get("flat_by")),
            "flat_confirmed": session.get("flat_confirmed"),
            "positions": session.get("positions") if session.get("positions") is not None else positions,
            "orders": session.get("orders") if session.get("orders") is not None else orders,
            "minutes_evaluated": (session.get("minutes_evaluated")
                                  if session.get("minutes_evaluated") is not None
                                  else self.state.get("minutes")),
            "hours_source": hours.get("source"),
            "halted": payload.get("halted"),
        }
        open_now = str(w.data.get("status") or "").upper() == "OPEN"
        for key in ("opened", "closed", "flat_confirmed", "positions", "orders", "minutes_evaluated"):
            if w.data.get(key) is not None:
                continue
            if open_now and key in ("closed", "flat_confirmed"):
                continue  # the session has not reached them yet; that is not a gap
            w.need(False, "session.%s" % key, "neither the payload nor state.json carries it")
        if w.data.get("hours_source"):
            w.note = "session hours read from %s" % w.data["hours_source"]
        return w

    def _source_widget(self):
        payload = self.payload
        data = self.config.get("data") or {}
        src = payload.get("data_source_info") or payload.get("source") or {}
        hb = self.heartbeat or {}
        state = self.state or {}
        symbols = None
        try:
            symbols = (len(state.get("tradeable") or []) + len(state.get("shadow_names") or [])
                       + (1 if (self._rules().get("benchmark")) else 0))
        except Exception:
            symbols = None
        bars_today = len(bar_rows(os.path.join(self.home, "log", "bars.jsonl")))
        w = Widget("sys.source", "Data source", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        w.data = {
            "feed": payload.get("data_source") or hb.get("feed") or data.get("feed"),
            "entitlement": src.get("entitlement") or data.get("entitlement") or data.get("feed"),
            "stream": src.get("stream") or data.get("stream_url"),
            "channels": ", ".join(data.get("channels") or []) or src.get("channels"),
            "symbols": src.get("symbols_subscribed") or symbols,
            "bars_today": src.get("bars_today") if src.get("bars_today") is not None else bars_today,
            "last_message": src.get("last_message") or hb.get("last_quote_ts"),
            "last_bar": hb.get("last_bar_ts"),
            "path": src.get("path") or "log/bars.jsonl",
            "feed_age_sec": hb.get("feed_age_sec"),
            "bar_age_limit_sec": data.get("max_bar_age_sec"),
            "quote_age_limit_sec": data.get("max_quote_age_sec"),
        }
        for key in ("entitlement", "stream", "symbols", "bars_today", "last_message", "path"):
            if w.data.get(key) is None:
                w.need(False, "data_source_info.%s" % key, "not in the payload, config.json or heartbeat")
        return w

    def _heartbeat_widget(self, hb_at, hb_age):
        payload = self.payload
        hb = self.heartbeat or {}
        phb = payload.get("heartbeat") or {}
        cycle, cycle_source = self._cycle()
        lock = None
        try:
            with open(os.path.join(self.home, "engine.lock")) as f:
                lock = "held by pid %s" % f.read().strip()
        except OSError:
            lock = "no lock file"
        alerts = log_rows(os.path.join(self.home, "watchdog_alerts.jsonl"))
        w = Widget("sys.heartbeat", "Heartbeat", "tick", asof=hb_at, asof_source="heartbeat.at")
        w.data = {
            "at": hb.get("at") or phb.get("at"),
            "age_sec": hb_age,
            "limit_sec": self.hb_limit,
            "cycle": cycle,
            "cycle_source": cycle_source,
            "minute": hb.get("minute") or payload.get("minute"),
            "pid": hb.get("pid"),
            "lock": lock,
            "alerts": len(alerts),
            "last_alert": (alerts[-1].get("ts_et") or alerts[-1].get("at")) if alerts else None,
            "feed_age_sec": hb.get("feed_age_sec"),
            "chain_ok": hb.get("chain_ok") if hb.get("chain_ok") is not None
                        else (payload.get("chain") or {}).get("verified"),
            "records": hb.get("records") or (payload.get("chain") or {}).get("records"),
        }
        for key in ("pid",):
            if w.data.get(key) is None:
                w.need(False, "heartbeat.json:%s" % key, "the heartbeat file is absent or carries no such field")
        return w

    def _fingerprint_widget(self):
        payload = self.payload
        sysd = payload.get("system") or {}
        fp = sysd.get("engine_fingerprint") or self.state.get("fingerprint")
        if isinstance(fp, dict):
            # the payload carries the fingerprint as an object; the page draws one string
            fp = fp.get("fingerprint") or fp.get("sha256") or fp.get("code_sha") or None
        rules = self._rules()
        w = Widget("sys.fingerprint", "Engine fingerprint", "tick", asof=self.payload_at,
                   asof_source="payload.asof")
        cfg_path = os.path.join(self.home, "config.json")
        cfg_sha = None
        try:
            import hashlib
            with open(cfg_path, "rb") as f:
                cfg_sha = hashlib.sha256(f.read()).hexdigest()[:16]
        except OSError:
            cfg_sha = None
        freeze = (self.config.get("session") or {}).get("code_freeze") or {}
        changes = [r for r in self._log("decisions.jsonl")
                   if str(r.get("kind") or "") in ("code_changed_in_session", "code_change")
                   or r.get("code_changed")]
        rules_txt = ("stop %.2f%% / target %.2f%% / spread cap %.2f%% / volume %.1fx / "
                     "max %s positions / cooldown %s min"
                     % (float(rules.get("stop_loss_pct") or 0), float(rules.get("take_profit_pct") or 0),
                        float(rules.get("max_spread_pct") or 0), float(rules.get("volume_mult") or 0),
                        rules.get("max_positions"), rules.get("cooldown_minutes")))
        if not fp:
            w.need(False, "system.engine_fingerprint",
                   "the payload publishes no fingerprint; state.json carries none in this session")
            return w
        w.data = {"fingerprint": fp, "config_sha": cfg_sha, "rules_version": rules_txt,
                  "code_freeze": ("%s to %s" % (freeze.get("start"), freeze.get("end"))
                                  if freeze else None),
                  "in_session_changes": len(changes)}
        for key in ("config_sha", "rules_version", "code_freeze"):
            if w.data.get(key) is None:
                w.need(False, "system.engine_fingerprint.%s" % key)
        w.note = ("config_sha is the first 16 hex of sha256 over config.json as it is on disk now; "
                  "the fingerprint is the engine's own hash of the code it loaded")
        return w

    def _chain_widget(self):
        payload = self.payload
        chain = payload.get("chain") or {}
        syschain = (payload.get("system") or {}).get("chain") or {}
        head = chain.get("head") or syschain.get("head") or self.head.get("head")
        records = chain.get("records") if chain.get("records") is not None else syschain.get("records")
        verified = chain.get("verified") if "verified" in chain else syschain.get("ok")
        w = Widget("sys.chain", "Hash chain", "tick",
                   asof=parse_when(self.head.get("at")) or self.payload_at,
                   asof_source="log/head.json:at")
        files = self.head.get("files") or {}
        rows = []
        for name, rec in sorted(files.items()):
            rec = rec or {}
            rows.append({"file": name, "records": rec.get("count"), "last": rec.get("last")})
        w.data = {
            "head": head,
            "records": records,
            "verified": verified,
            "covers": chain.get("covers"),
            "in_head_chain": syschain.get("in_head_chain"),
            "files": rows,
            "manifest": bool(files),
        }
        if head is None:
            w.need(False, "chain.head")
        if records is None:
            w.need(False, "chain.records")
        if verified is None:
            w.need(False, "chain.verified")
        if not files:
            w.need(False, "log/head.json:files",
                   "this head.json carries the head only, not the per-file counts")
        return w

    def _timers_widget(self):
        payload = self.payload
        sysd = payload.get("system") or {}
        native = sysd.get("timers")
        w = Widget("sys.timers", "Timers, watchdog, backup", "event",
                   asof=self.payload_at, asof_source="payload.asof")
        if native:
            w.data = {"rows": native}
            return w
        rules = self._rules()
        hours = self.state.get("session_hours") or {}
        alerts = log_rows(os.path.join(self.home, "watchdog_alerts.jsonl"))
        backup_dir = os.path.join(self.home, "backup")
        last_backup = None
        try:
            names = sorted(os.listdir(backup_dir))
            if names:
                p = os.path.join(backup_dir, names[-1])
                last_backup = {"name": names[-1],
                               "at": datetime.fromtimestamp(os.path.getmtime(p), ET).strftime("%H:%M:%S")}
        except OSError:
            last_backup = None
        series = os.path.join(series_home(self.home), "%s.json" % self.state.get("session_date"))
        series_at = None
        if os.path.exists(series):
            try:
                doc = _load_json(series) or {}
                pts = doc.get("points") or []
                series_at = pts[-1].get("t") if pts else None
            except Exception:
                series_at = None
        rows = [
            {"at": "session", "text": "pre-open %s · entries %s-%s · flat %s · confirm %s"
             % ((self.config.get("session") or {}).get("preopen_at", "09:25"),
                (self.config.get("session") or {}).get("entry_window_start", "09:39"),
                (self.config.get("session") or {}).get("entry_window_end", "15:30"),
                hours.get("flat_by") or rules.get("flat_by") or "15:50",
                hours.get("confirm_by") or rules.get("confirm_by") or "15:52"),
             "why": "config.json session block, with the day's own close from %s"
                    % (hours.get("source") or "the config")},
            {"at": "watchdog", "text": ("%d alert%s this session%s"
                                        % (len(alerts), "" if len(alerts) == 1 else "s",
                                           ("; last %s: %s" % (alerts[-1].get("ts_et"),
                                                               alerts[-1].get("kind")))
                                           if alerts else "")),
             "why": "watchdog_alerts.jsonl; the watchdog unit reads the heartbeat every minute "
                    "and a two-minute silence stops the engine"},
            {"at": "backup", "text": ("head snapshot %s at %s" % (last_backup["name"], last_backup["at"])
                                      if last_backup else "no head snapshot in the backup folder"),
             "why": "home/backup, written every fifteen minutes"},
            {"at": "portal series", "text": ("last point %s" % series_at) if series_at else "no point yet",
             "why": "the portal's own running-total file for the books card"},
        ]
        w.data = {"rows": rows}
        return w

    def _latency_widget(self):
        payload = self.payload
        sysd = payload.get("system") or {}
        lat = sysd.get("latency") or self.state.get("latency")
        lat_at = (lat or {}).get("at") if isinstance(lat, dict) else None
        if lat_at is None and isinstance(lat, dict) and lat.get("per_minute"):
            lat_at = max(lat["per_minute"])  # the last minute a sample was taken
        w = Widget("sys.latency", "Stream latency", "tick", asof=self._at_hhmm(lat_at),
                   asof_source="system.latency")
        if not lat:
            w.need(False, "system.latency",
                   "the engine records it in state.json and system.jsonl, but the payload omits it")
            return w
        w.data = dict(lat)
        return w

    def _session_rejections_widget(self):
        payload = self.payload
        rej = payload.get("rejections") or {}
        log = self._log("rejections.jsonl")
        w = Widget("sys.rejections", "Rejected signals, full session", "minute",
                   asof=self.payload_at, asof_source="payload.asof")
        reasons = {}
        for r in log:
            for f in (r.get("failed") or ["not stated"]):
                reasons[f] = reasons.get(f, 0) + 1
        by_cond = {cid: 0 for cid in SEVEN}
        for m in self._near_miss_minutes():
            for k, v in (m.get("by_condition") or {}).items():
                by_cond[k] = by_cond.get(k, 0) + int(v or 0)
        if not log and not by_cond:
            w.need(False, "rejections",
                   "no rejection row and no near-miss minute in the session's logs")
            return w
        order = [k for k in ("max_positions", "cooldown_30m", "no_reentry_after_stop",
                             "max_invested_pct", "daily_stop", "paper_check_missing",
                             "decision_ask_below_opening_range") if k in reasons]
        order += [k for k in sorted(reasons) if k not in order]
        w.data = {
            "conditions": [{"label": k, "count": by_cond.get(k)} for k in SEVEN],
            "gates": [{"label": REJECT_SHORT.get(k, k), "count": reasons[k]} for k in order],
            "total": len(log) or None,
            "basis": ("condition counts are the engine's near_miss_minute rows (names that reached "
                      "6 of 7); the rules are its rejection rows, one per account and name"),
        }
        return w

    def _shadow_widget(self):
        payload = self.payload
        shadow = payload.get("shadow") or {}
        w = Widget("sys.shadow", "Shadow book and costs", "minute", asof=self.payload_at,
                   asof_source="payload.asof")
        if not shadow:
            w.need(False, "shadow")
            return w
        # CANDIDATE (isolated, not for production): the shadow carries two virtual books, A and B,
        # and the page said "P&L before costs" once without saying which. Each book is now named,
        # before and after costs, with the count still open; a figure the payload does not carry is
        # shown as unavailable rather than dropped or drawn as a zero.
        def _row(label, key, money=False):
            v = shadow.get(key)
            if v is None:
                return {"k": label, "v": "unavailable", "money": False, "unavailable": True}
            return {"k": label, "v": v, "money": money}

        def _count(label, key):
            """A count the payload reports as a negative number is not a count.

            2026-12-14: the live payload carries `still_open: -906` against `trades_opened: 18` and
            `trades_closed: 924`. Drawing that as "-906 still open" states a falsehood on the page. It
            is shown as unavailable with the figure named, never as zero: a zero is a claim about the
            book, and this payload cannot support either claim.
            """
            row = _row(label, key)
            v = row.get("v")
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return row
            if v < 0:
                return {"k": label, "v": "unavailable", "money": False, "unavailable": True,
                        "why": "the payload reports %s as %s, which cannot be a count" % (key, v)}
            return row

        rows = [
            _count("Signals the shadow took", "signals"),
            _count("Trades opened", "trades_opened"),
            _count("Trades closed", "trades_closed"),
            _count("Still open", "still_open"),
            _count("Would have won", "would_have_won"),
            _count("Blocked by the cap", "blocked"),
            _count("Reconstructed at restart", "reconstructed"),
            _row("A: P&L before costs", "a_pnl_before_costs", money=True),
            _row("A: P&L after costs", "a_pnl_after_costs", money=True),
            _row("B: P&L before costs", "b_pnl_before_costs", money=True),
            _row("B: P&L after costs", "b_pnl_after_costs", money=True),
            _row("Costs the shadow carries", "costs", money=True),
        ]
        w.data = {"rows": rows}
        w.data["unavailable"] = [r["k"] for r in rows if r.get("unavailable")]
        bad = [{"k": r["k"], "why": r["why"]} for r in rows if r.get("why")]
        if bad:
            w.data["inconsistent"] = bad
        if len(w.data["unavailable"]) == len(rows):
            # a payload that carries a shadow block in a vocabulary the page does not read is a gap,
            # not a card full of the word "unavailable": say so once, at the top
            w.need(False, "shadow",
                   "the payload's shadow summary carries none of the figures this page draws")
        w.note = ("the shadow book trades every signal the accounts could not take, so it measures "
                  "the cap and the cost of the rules rather than money in an account")
        if not w.data["rows"]:
            w.need(False, "shadow")
        return w

# ---------------------------------------------------------------------------- module helpers
def _first(d, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d.get(k)
    return None


def _event_row(item):
    if isinstance(item, dict):
        return {"at": item.get("at") or item.get("ts_et"), "text": item.get("text") or item.get("detail")
                or item.get("note"), "kind": item.get("kind")}
    return {"at": None, "text": str(item), "kind": None}


def _px(v):
    """A price as the page writes it: two decimals, or nothing at all."""
    try:
        return "%.2f" % float(v)
    except (TypeError, ValueError):
        return None


def _fmt_int(v):
    try:
        return "{:,}".format(int(round(float(v))))
    except (TypeError, ValueError):
        return None


def change_text(r):
    """One decisions.jsonl row as a sentence, or (None, None) when the row is not a change.

    The engine writes what it decided and why in these rows, so the list is a reading of its own
    record: no row is summarised into a claim the row does not carry.
    """
    kind = r.get("kind")
    acc = str(r.get("account") or "").strip()
    sym = str(r.get("symbol") or "").strip()
    who = (acc + " ") if acc else ""
    if kind == "entry_decision":
        bits = []
        if r.get("qty"):
            bits.append("%s shares" % int(float(r["qty"])))
        if _px(r.get("limit_price")):
            bits.append("limit %s" % _px(r["limit_price"]))
        if _px(r.get("decision_ask")):
            bits.append("against a %s ask" % _px(r["decision_ask"]))
        if _px(r.get("stop")):
            bits.append("stop %s" % _px(r["stop"]))
        if _px(r.get("target")):
            bits.append("target %s" % _px(r["target"]))
        return ("%sdecided an entry in %s: %s" % (who, sym, ", ".join(bits)),
                r.get("reason") or None)
    if kind == "entry_sent":
        return ("%ssent the %s buy at a limit of %s" % (who, sym, _px(r.get("limit_price")) or "?"),
                ("accepted %s" % r.get("accepted_ts")) if r.get("accepted_ts") else None)
    if kind == "entry_filled":
        fill, ask = r.get("fill"), r.get("decision_ask")
        off = None
        try:
            off = (float(fill) - float(ask)) * 100.0
        except (TypeError, ValueError):
            off = None
        return ("%sfilled %s: %s shares at %s" % (who, sym, int(float(r.get("qty") or 0)), _px(fill)),
                ("%+.1f cents against the decision ask; %s" % (off, r.get("levels_from")))
                if off is not None else r.get("levels_from"))
    if kind == "exit":
        return ("%sexited %s: %s shares" % (who, sym, int(float(r.get("qty") or 0))),
                r.get("reason") or r.get("rule"))
    if kind == "b_runner_exit":
        return ("%srunner left %s: %s" % (who, sym, r.get("rule") or "exit rule"),
                ("trigger %s on %s%s" % (_px(r.get("trigger_price")), r.get("trigger_source") or "",
                                         (", EMA9 %s" % _px(r.get("ema9"))) if _px(r.get("ema9")) else "")))
    if kind in ("stop_rejected_422", "stop_rejected"):
        return ("Alpaca refused %s's %s stop at %s (HTTP %s)"
                % (acc or "an account", sym, _px(r.get("stop_price")) or "?", r.get("sell_http") or "422"),
                r.get("rule"))
    if kind in ("levels_adjustment_failed", "levels_adjustment_rejected"):
        http = r.get("http")
        http_txt = "HTTP %s" % ("/".join(str(h) for h in http) if isinstance(http, list) else http)
        return ("%scould not move the %s %s to %s (%s); it keeps %s"
                % (who, sym, r.get("leg") or "level", _px(r.get("wanted_level")) or "?",
                   http_txt, _px(r.get("kept_level")) or "its level"),
                r.get("rule"))
    if kind == "position_unprotected":
        return ("%sheld %s %s with no watched stop or target" % (who, r.get("qty") or "?", sym),
                r.get("rule"))
    if kind == "reprotect":
        return ("%sre-posted %s's legs: stop %s (HTTP %s), target %s (HTTP %s)"
                % (who, sym, _px(r.get("stop")), r.get("stop_http"), _px(r.get("target")),
                   r.get("target_http")),
                r.get("rule"))
    if kind == "leg_lost_unattributed":
        return ("%s%s's %s leg went terminal without the engine's cancel"
                % (who, sym, r.get("leg") or "an"),
                r.get("rule"))
    if kind == "exit_legs_cancelled":
        n = len(r.get("cancelled") or [])
        return ("%scancelled %s's exit legs (%d order%s)"
                % (who, sym, n, "" if n == 1 else "s"), None)
    if kind == "exit_legs_adopted":
        n = len(r.get("adopted") or r.get("legs") or [])
        return ("%sadopted %d resting exit leg%s on %s" % (who, n, "" if n == 1 else "s", sym), None)
    if kind == "entries_blocked":
        return ("no entries: %s" % (REJECT_SHORT.get(r.get("reason"), r.get("reason") or "blocked")),
                r.get("note"))
    if kind == "entries_unblocked":
        # SPEC v11 §7.15: the check passed on a retry, so the gate opened later in the day
        return ("entries allowed: the paper-account check passed", r.get("note"))
    if kind == "daily_stop_set":
        return ("%s's daily stop set at %s" % (acc or "account", _px(r.get("level")) or "?"),
                ("%s%% under the %s opening equity, %s" % (r.get("pct"), _px(r.get("opening_equity")),
                                                           r.get("source") or ""))
                if r.get("opening_equity") else r.get("source"))
    if kind == "cancel_all":
        # P1: the count is what the broker confirmed cancelled (`canceled`, A2B-23). `requested` is
        # None whenever every working order was cancelled - the daily stop and the flatten - and the
        # page read "cancelled None working orders". A record with no count says so in words.
        n = _fmt_int(r.get("canceled"))
        where = " at the cycle boundary" if r.get("why") == "cycle_boundary" else ""
        tail = ("; %s had filled" % _fmt_int(r.get("filled"))) if _fmt_int(r.get("filled")) is not None else ""
        return ("%scancelled %s working order%s%s%s"
                % (who, n if n is not None else "an unknown number of", "" if n == "1" else "s",
                   where, tail),
                r.get("why"))
    if kind == "b_second_half_stop_moved":
        return ("%smoved %s's second half to the entry price as its stop" % (who, sym),
                r.get("rule_text") or r.get("rule"))
    if kind == "b_runner_stop_engine_fallback":
        return ("%s%s's runner had no live broker stop leg; the engine watched the stop itself"
                % (who, sym), r.get("rule"))
    if kind == "reprotect_refused_shares_held":
        return ("%s%s could not be re-protected; the shares were sold instead" % (who, sym),
                r.get("rule"))
    return (None, None)


def _duration(sec):
    if sec is None:
        return "an unknown time"
    sec = int(sec)
    if sec < 90:
        return "%d seconds" % sec
    if sec < 5400:
        return "%d minutes" % round(sec / 60.0)
    if sec < 172800:
        return "%d hours" % round(sec / 3600.0)
    return "%d days" % round(sec / 86400.0)


# ---------------------------------------------------------------------------- the engine's logs
# Parsed rows are cached against (path, mtime, size), so a page that polls every five seconds reads
# each log once per engine write rather than once per request. Nothing here is written.
_LOG_CACHE = {}


def log_rows(path, keep=None):
    """The rows of one JSONL log, oldest first. `keep` trims to the last N rows of a long file."""
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = (path, st.st_mtime, st.st_size)
    hit = _LOG_CACHE.get(key)
    if hit is not None:
        return hit
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    if keep and len(rows) > keep:
        rows = rows[-keep:]
    # keep the cache small: only the file the page is reading right now
    for old in [k for k in _LOG_CACHE if k[0] == path and k != key]:
        _LOG_CACHE.pop(old, None)
    _LOG_CACHE[key] = rows
    return rows


_BAR_FIELDS = ("symbol", "t", "o", "h", "l", "c", "v")


def bar_rows(path):
    """bars.jsonl in the seven fields the page reads, one row per symbol-minute.

    2026-12-14: this log is read on every request, and the engine re-logs a session's bars on every
    restart, so parsing every field of every row was both large enough to OOM the unit at its memory
    cap and duplicated: the same minute appears once per process that wrote it, in two timestamp
    shapes. The page needs the symbol, the minute and the OHLCV. The minute is compared with its
    fraction stripped, so `...T14:30:00.000Z` and `...T14:30:00Z` are one minute, and the first row
    wins - the process that wrote it first is the one that traded it.
    """
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = (path, st.st_mtime, st.st_size, "bars")
    hit = _LOG_CACHE.get(key)
    if hit is not None:
        return hit
    seen = set()
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                sym, t = obj.get("symbol"), obj.get("t")
                if not sym or not isinstance(t, str):
                    continue
                mk = (sym, t[:19])
                if mk in seen:
                    continue
                seen.add(mk)
                rows.append({k: obj.get(k) for k in _BAR_FIELDS})
    except OSError:
        return []
    for old in [k for k in _LOG_CACHE if k[0] == path and k != key]:
        _LOG_CACHE.pop(old, None)
    _LOG_CACHE[key] = rows
    return rows


def rule_level(price, pct):
    """One configured rule percentage applied to one published price, rounded half up to the cent.

    This is the only arithmetic in the module that is not a count or a geometry: a stop is
    `stop_loss_pct` under the published ask, a target is `take_profit_pct` over it. The card says
    which rule and which price produced the number, and the engine's own sent levels replace it on
    the entry record when the name actually enters.
    """
    try:
        p = float(price)
        v = p * (1 + float(pct) / 100.0)
    except (TypeError, ValueError):
        return None
    return round(v, 2)


def _hhmm(value):
    """'12:14' from the engine's bar timestamp, in ET. The bars are stamped in UTC."""
    dt = parse_when(value)
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(ET)
    return dt.strftime("%H:%M")


def build(home, replay=False, fixture=False, now=None, poll_ms=5000):
    return Snapshot(home, replay=replay, fixture=fixture, now=now, poll_ms=poll_ms).build()
