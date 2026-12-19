"""Market data for the Monday engine: one SIP websocket, one-minute candles, and the REST reads.

Three pieces:

  WsClient       a small RFC 6455 client (handshake, masked frames, ping/pong, fragmented text,
                 close) on the standard library, because the engine has no third-party imports and
                 the VPS install must stay one command. It is a transport only: it knows nothing
                 about Alpaca.

  LiveMarket     the session's market state. Trades build one-minute candles (so volume counts odd
                 lots, as the specification requires for pre-market volume); quotes keep the NBBO.
                 close_minute() seals a candle and is what the engine evaluates, so no forming bar
                 is ever read.

  ReplayMarket   the same interface, driven from a script. Every test and every replay uses it, so
                 the engine's decision code is exercised without a socket or a key.

REST helpers (bars with pagination, assets, daily bars for the liquidity ranking) take any client
with a `get(path, params, data=True)` method, so tests use a fake and production uses AlpacaClient.
"""
import math
import base64
import functools
import json
import os
import socket
import ssl
import struct
import threading
import time
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))


# ---------------------------------------------------------------- RFC 6455 transport
class WsError(RuntimeError):
    pass


class QuoteUnavailable(RuntimeError):
    """A quote was asked for through the strict door and could not be served inside the guard.

    The strict door is `LiveMarket.quote_for`. It raises rather than hand back a quote that is
    missing, crossed or older than `max_quote_age_sec` measured on the exchange timestamp, so no
    caller can accidentally trade on one.
    """

    def __init__(self, symbol, reason, detail=None):
        self.symbol, self.reason, self.detail = symbol, reason, detail
        super().__init__("%s: %s%s" % (symbol, reason, (" (%s)" % detail) if detail else ""))


class FeedRefused(RuntimeError):
    """Raised when SIP was requested and the socket is not delivering SIP. Never downgrade silently."""


# Alpaca's real-time feeds are separate endpoints, and the tape is visible in the exchange codes on
# the messages: an IEX-only feed carries IEX (venue code V) and nothing else. That inference is the
# whole basis of the tape check, so it is stated here rather than buried in the refusal.
FEED_URLS = {"sip": "wss://stream.data.alpaca.markets/v2/sip",
             "iex": "wss://stream.data.alpaca.markets/v2/iex",
             "delayed_sip": "wss://stream.data.alpaca.markets/v2/delayed_sip"}
IEX_VENUES = {"V"}


def feed_of_url(url):
    """Which feed an Alpaca stream URL selects: the last path segment."""
    tail = (url or "").rstrip("/").rsplit("/", 1)[-1]
    return tail if tail in FEED_URLS else "unknown"


def tape_of(exchanges):
    """The tape the observed messages came from, inferred from their exchange codes."""
    codes = {c for c in (exchanges or {}) if c}
    if not codes:
        return "unknown"
    if codes <= IEX_VENUES:
        return "iex"
    return "sip"


def check_feed(requested, url, tape, auth_refused=False):
    """The hard gate: a requested SIP session that is not on SIP raises, it does not fall back."""
    if (requested or "sip").lower() != "sip":
        return {"requested_feed": requested, "ok": True, "why": "not a sip session"}
    url_feed = feed_of_url(url)
    if auth_refused:
        raise FeedRefused("feed=sip was requested and the stream refused the credentials; the engine "
                          "does not fall back to a lesser feed, because a session on IEX while the "
                          "declarations say SIP would invalidate every number in the report")
    if url_feed != "sip":
        raise FeedRefused("feed=sip was requested but the stream URL selects %r (%s); refusing to run"
                          % (url_feed, url))
    if tape != "sip":
        raise FeedRefused("feed=sip was requested and the socket is up, but the first messages came from "
                          "the %r tape (exchange codes %s); refusing to run on a lesser feed"
                          % (tape, sorted(tape and exchanges_of_tape(tape) or [])))
    return {"requested_feed": requested, "ok": True, "why": "sip on the socket and on the tape"}


def exchanges_of_tape(tape):
    return ["V"] if tape == "iex" else []


def describe_feed(obs):
    """The one startup line: what was asked for, what came back, when, and whether auth was refused."""
    return ("STARTUP feed=%s tape=%s first_quote=%s auth_refused=%s quotes=%s exchanges=%s"
            % (obs.get("requested_feed"), obs.get("tape"), obs.get("first_quote_ts") or "none",
               bool(obs.get("auth_refused")), obs.get("quotes", 0),
               ",".join(sorted(obs.get("exchanges") or {})) or "none"))


class WsClient:
    """Minimal websocket client: text frames in, text frames out.

    Deliberately small. It handles the handshake, client masking, ping/pong, fragmented messages
    and close; it does not handle extensions, compression or binary payloads, none of which the
    Alpaca stream uses.
    """

    def __init__(self, url, headers=None, timeout=20, sock_factory=None):
        self.url = url
        self.headers = headers or {}
        self.timeout = timeout
        self._sock_factory = sock_factory
        self.sock = None
        self._buf = b""

    # -- handshake
    def connect(self):
        scheme, rest = self.url.split("://", 1)
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port = hostport.partition(":")
        port = int(port or (443 if scheme == "wss" else 80))
        raw = self._sock_factory(host, port) if self._sock_factory else socket.create_connection((host, port), self.timeout)
        if scheme == "wss":
            ctx = ssl.create_default_context()
            raw = ctx.wrap_socket(raw, server_hostname=host)
        self.sock = raw
        key = base64.b64encode(os.urandom(16)).decode()
        lines = ["GET %s HTTP/1.1" % path, "Host: %s" % hostport,
                 "Upgrade: websocket", "Connection: Upgrade",
                 "Sec-WebSocket-Key: %s" % key, "Sec-WebSocket-Version: 13"]
        for k, v in self.headers.items():
            lines.append("%s: %s" % (k, v))
        raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = raw.recv(4096)
            if not chunk:
                raise WsError("connection closed during the handshake")
            head += chunk
        head, _, self._buf = head.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            raise WsError("websocket upgrade refused: %s" % status.decode(errors="replace"))
        return self

    # -- frames
    def send_text(self, text):
        self._send_frame(0x1, text.encode())

    def _send_frame(self, opcode, payload):
        if self.sock is None:
            raise WsError("not connected")
        mask = os.urandom(4)
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def _read(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise WsError("connection closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv_text(self):
        """One complete text message. Ping is answered, close raises WsError, binary is skipped."""
        parts = []
        while True:
            b0, b1 = self._read(2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            masked, n = b1 & 0x80, b1 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            data = self._read(n) if n else b""
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x9:            # ping
                self._send_frame(0xA, data)
                continue
            if opcode == 0xA:            # pong
                continue
            if opcode == 0x8:            # close
                raise WsError("server closed the connection")
            parts.append(data)
            if fin:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass
        self.sock = None


# ---------------------------------------------------------------- the session's market state
# The trading-status codes Alpaca publishes on the `statuses` channel. Halts and pauses from both
# tapes, and the resumption codes that lift them.
HALT_CODES = frozenset({"H", "P", "2", "T1", "T2", "T5", "T6", "T8", "T12", "H4", "H9", "H10", "H11",
                        "01", "IPO1", "M1", "M2", "LUDP", "LUDS", "MWC1", "MWC2", "MWC3", "MWC0"})
RESUME_CODES = frozenset({"3", "Q", "T", "R4", "R9", "C3", "C4", "C9", "C11", "R1", "R", "IPOQ",
                          "IPOE", "MWCQ"})


def _bucket_closed(bucket_minute, now):
    """True when the bucket's minute ended at or before `now`'s minute. GR-4's one test.

    A naive clock and an aware bucket cannot be compared; that combination only occurs in a test
    that hands the market a naive now_fn, and there the bucket is treated as closed.
    """
    try:
        return bucket_minute < now.replace(second=0, microsecond=0)
    except TypeError:
        return True


def _iso(ts):
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso(s):
    """Parse an API timestamp on Python 3.10 as well as 3.11+.

    3.10's datetime.fromisoformat accepts only 3 or 6 fractional digits, and rejects a trailing Z;
    the API sends 9 digits and Z. Normalising here is what lets the engine run on Ubuntu 22.04's
    stock Python instead of requiring a newer interpreter.
    """
    import re
    t = str(s or "").strip().replace("Z", "+00:00")
    # EA-44: every record in this tree carries its own stamp as "%Y-%m-%d %H:%M:%S ET" and
    # `fromisoformat` refuses it, so the decision latency could never be measured from the records.
    # The suffix is a real timezone: read it as one instead of dropping the record.
    if t.endswith(" ET"):
        from zoneinfo import ZoneInfo
        return datetime.fromisoformat(t[:-3].strip()).replace(tzinfo=ZoneInfo("America/New_York"))
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", t)
    if m:
        frac = (m.group(2) or "")
        if frac:
            frac = (frac + "000000")[:7]
        t = m.group(1) + frac + (m.group(3) or "")
    return datetime.fromisoformat(t)


from . import signals as _signals   # session_open: the one shared reading


def decision_time(sig, latency_s, fallback=None):
    """SPEC v10 §4.4: the decision moment = the candle's close + the decision latency.

    `bar_ts` is the candle's OPEN, so its close is a minute later. One reading for the accounts
    (`engine._decision_quote`), the virtual books and the shadow book, the same instant the replay
    reads (`replay.engine.entry_window_start_s`). With no candle timestamp the caller's own moment
    (`fallback`, the cycle) is all there is, which is the accounts' fallback too.
    """
    t_open = parse_iso((sig or {}).get("bar_ts")) if (sig or {}).get("bar_ts") else None
    if t_open is None:
        return fallback
    return t_open + timedelta(seconds=60.0 + float(latency_s or 0.0))


def decision_view(q):
    """A quote from the series (`quote_at`) in the snapshot shape `signals.quote_check` reads."""
    if not q:
        return None
    ts = q.get("ts")
    return {"bid": float(q.get("bid") or 0), "ask": float(q.get("ask") or 0),
            "last": None,             # a quote carries no trade; the caller has the last print
            "quote_ts": ts.isoformat() if hasattr(ts, "isoformat") else (ts or "")}


# GR-13: the trade conditions that do NOT update a one-minute bar's open, close, high or low, from
# Alpaca's own updating table (docs.alpaca.markets, "How are bars aggregated?"). Volume is updated by
# every one of them, which is why this is a filter on the price and not on the print. `T` (extended
# hours) and `9` (corrected close) are daily-bar rules only and are not here. The strictest condition
# on a print wins, so one code from this set is enough to keep the print out of the price.
EXCLUDED_FROM_PRICE = frozenset("BCGHIMNPQRUVWZ47")


def _locked(fn):
    """One lock around every read and every write of the market object's own state. GR-14.

    `on_trade` and `on_quote` run on the stream thread; `seal_all`, `bars_for` and `snapshot` run on
    the engine thread. Without a lock a trade can update a bucket that `seal_all` has just removed -
    the trade is lost, or one minute ends up with two buckets - and a reader can see half of an
    update. One re-entrant lock for all of it: `seal` is called from `on_trade` and `seal_all`.
    """
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        with self._lock:
            return fn(self, *a, **kw)
    return wrapper


class LiveMarket:
    """Bars and quotes for the session. One instance, one websocket, 190 symbols.

    Trades build the candles. A trade is assigned to the minute of its own timestamp; when a trade
    for a later minute arrives, the earlier bucket is sealed. A minute with no trades produces no
    bar, which is correct: an absent bar is not a zero-volume candle, and the staleness gate in the
    signal code is what refuses to score a symbol whose last candle is old.
    """

    def __init__(self, symbols, now_fn=None, on_bar=None):
        self.symbols = list(symbols)
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.on_bar = on_bar            # called once per sealed candle, so the bar is persisted as it closes
        self._written = set()
        # A2B-15: the minutes whose candle is already in `bars`, so a print that arrives afterwards
        # cannot start a second bucket at the same timestamp.
        self._sealed = set()
        self.late_prints_after_seal = 0
        self.bars = {s: [] for s in self.symbols}
        self.bucket = {}            # symbol -> forming bar
        self.quote = {}             # symbol -> {"bid","ask","ts"}
        self.quote_hist = {}        # symbol -> [(ts, bid, ask)], so a past decision moment can be read
        # symbol -> number of virtual book orders whose resting window is read from the series at the
        # next cycle; while a name is pinned its series is not trimmed, so the window is still there
        self.quote_pins = {}
        self.last_trade = {}        # symbol -> (price, ts)
        self.prev_close = {}
        self.premarket = {}          # symbol -> shares traded before 09:30 ET (odd lots included)
        self.status = {}             # symbol -> {"code","message","ts","halted"} from the statuses channel
        self.tick_record = {}        # symbol -> {"until": epoch, "quotes": [], "trades": []}
        self.latency = {}            # minute -> [ms between the exchange timestamp and receipt]
        self.last_message_at = None
        self.trades_seen = 0
        self._lock = threading.RLock()   # GR-14: the stream thread and the engine thread share this object
        self.quotes_seen = 0
        self.first_quote_ts = None
        self.exchanges = {}
        self.missed_minutes = []
        # quote interest (SPEC v06 §10): the tradable pool is subscribed as a whole, at the universe
        # lock, because condition 1 needs the ask (2026-12-14, owner-authorised); a name outside the
        # pool is subscribed only while it is ready, held, or working an order. The market holds the
        # interest set and asks the stream to add or drop subscriptions. A subscribed name whose stream
        # quote has not arrived gets one REST snapshot from the engine, timed as a stage.
        self.quote_interest = set()
        self.quote_subscriber = None      # callable(add, drop) provided by the stream
        self.quote_max_age = 5.0
        self.quote_events = []            # every add/drop, for the log

    # -- quote interest
    def want_quotes(self, symbols, now=None):
        """Set the names whose quotes are wanted right now; returns (added, dropped).

        Idempotent: a name already wanted is not subscribed twice, and a name no longer wanted is
        dropped in the same call. The engine passes the whole tradable pool every cycle, so from the
        lock onward a pool name is normally already subscribed and comes back in neither list: the
        add list says who is new to the subscription, not who is new to the session's interest, which
        is why the first-quote snapshot is keyed on the name and not on this return value.
        """
        want = set(symbols or ())
        add = sorted(want - self.quote_interest)
        drop = sorted(self.quote_interest - want)
        self.quote_interest = want
        for sym in drop:
            # EA-11: a dropped name kept its last cached quote, `snapshot()` reads only that cache, and
            # `quote_check` calls it `quote_stale` once it passes max_quote_age_sec. `quote_stale` was
            # not in the interest test's re-request set, so the name could never be quoted again that
            # day: a permanent exclusion from a cache nobody cleared.
            self.quote.pop(sym, None)
        if add or drop:
            self.quote_events.append({"at": _iso(now) if now else None, "add": add, "drop": drop,
                                      "interested": len(want)})
            if self.quote_subscriber is not None:
                self.quote_subscriber(add, drop)
        return add, drop

    @_locked
    def set_quote(self, sym, bid, ask, ts, source="snapshot"):
        """Install a quote from a REST snapshot, with its exchange timestamp."""
        parsed = parse_iso(ts) if isinstance(ts, str) else ts
        self.quote[sym] = {"bid": float(bid or 0), "ask": float(ask or 0),
                           "ts": parsed if parsed is not None else ts, "source": source}
        self._remember_quote(sym, self.quote[sym])
        return self.quote[sym]

    def _remember_quote(self, sym, q):
        """Keep a short series of quotes so the last one at or before a past moment can be found.

        SPEC v06 §4 (CL-10): the decision quote is the last quote at or before the decision time,
        which is the candle's close plus the measured latency, not the quote at the moment the cycle
        happens to run.
        """
        ts = q.get("ts")
        if ts is None:
            return
        if isinstance(ts, str):
            ts = parse_iso(ts)
        if ts is None:
            return
        hist = self.quote_hist.setdefault(sym, [])
        hist.append((ts, float(q.get("bid") or 0), float(q.get("ask") or 0)))
        if len(hist) > 600 and not self.quote_pins.get(sym):
            del hist[:-600]

    @_locked
    def pin_quotes(self, sym):
        """Keep this name's whole quote series until `unpin_quotes`: a virtual order rests against it.

        The series is trimmed to its last 600 quotes, which on a busy name is a few seconds - less than
        the minute between the cycle that sends a virtual book's order and the one that reads its
        resting window (SPEC v09 §8.2). A pin lasts one cycle and covers only names with such an order.
        """
        self.quote_pins[sym] = self.quote_pins.get(sym, 0) + 1

    @_locked
    def unpin_quotes(self, sym):
        n = self.quote_pins.get(sym, 0) - 1
        if n > 0:
            self.quote_pins[sym] = n
        else:
            self.quote_pins.pop(sym, None)

    @_locked
    def quote_path(self, sym, start, end):
        """(standing, events) for a buy resting from `start` to `end`, from the recorded series.

        standing: the newest quote at or before `start` (`quote_at`), the one an order arriving at
        `start` meets; events: [(ts, bid, ask)] with start < ts <= end, in time order. None for
        standing when the series holds nothing that old, so a caller can tell a missing path from a
        quiet one.
        """
        standing = self.quote_at(sym, start)
        events = sorted((e for e in self.quote_hist.get(sym, []) if start < e[0] <= end),
                        key=lambda e: e[0])
        return standing, events

    @_locked
    def quote_at(self, sym, when):
        """The newest quote at or before `when` across BOTH sources, or None.

        The series carries the streamed quotes and the REST snapshots; the current quote is added as
        a candidate too, so a quote installed by a path that does not record a series entry is still
        readable and the answer does not depend on which path happened to write last.
        """
        best = None
        for ts, bid, ask in self.quote_hist.get(sym, []):
            if ts <= when:
                if best is None or ts >= best[0]:
                    best = (ts, bid, ask)
        cur = self.quote.get(sym) or {}
        cts = cur.get("ts")
        if isinstance(cts, str):
            cts = parse_iso(cts)
        if cts is not None and cts <= when and (best is None or cts >= best[0]):
            best = (cts, float(cur.get("bid") or 0), float(cur.get("ask") or 0))
        if best is None:
            return None
        return {"symbol": sym, "bid": best[1], "ask": best[2], "ts": best[0], "source": "series"}

    @_locked
    def quote_for(self, sym, now=None, max_age=None):
        """The strict door: the quote for `sym`, or QuoteUnavailable.

        Used by anything that is about to decide on the price. `now` is the decision moment and the
        age is measured from the quote's exchange timestamp, not from when it reached us.
        """
        q = self.quote.get(sym)
        if not q or not q.get("bid") or not q.get("ask"):
            raise QuoteUnavailable(sym, "no_quote")
        if float(q["ask"]) < float(q["bid"]):
            raise QuoteUnavailable(sym, "crossed_quote", "%s < %s" % (q["ask"], q["bid"]))
        if now is not None:
            # the same hole as signals.quote_check: `if ... and q.get("ts")` let a quote with no
            # timestamp through as live. A missing timestamp is `quote_stale`, not a fresh quote.
            ts = q.get("ts")
            limit = float(self.quote_max_age if max_age is None else max_age)
            if not ts:
                raise QuoteUnavailable(sym, "quote_stale", "no quote timestamp")
            age = quote_age(ts, now)
            if age is None:
                raise QuoteUnavailable(sym, "quote_unreadable_ts", str(ts))
            if age > limit:
                raise QuoteUnavailable(sym, "quote_stale", "%.1fs > %.0fs" % (age, limit))
        return {"symbol": sym, "bid": float(q["bid"]), "ask": float(q["ask"]), "ts": q.get("ts"),
                "source": q.get("source", "stream")}

    # -- stream input
    def start_tick_record(self, sym, until_epoch):
        """Persist every quote and trade for this symbol until `until_epoch`.

        Bounded to symbols with a resting order or a recent cancellation: a normal session must not
        write 190 symbols of full quotes. The engine flushes the buffers to window.jsonl.
        """
        rec = self.tick_record.setdefault(sym, {"until": 0, "quotes": [], "trades": []})
        rec["until"] = max(rec["until"], float(until_epoch))

    def _tick(self, sym, kind, row):
        rec = self.tick_record.get(sym)
        if not rec:
            return
        if self.now_fn().timestamp() > rec["until"]:
            return
        rec[kind].append(row)

    @_locked
    def drain_ticks(self):
        out = {}
        for sym, rec in list(self.tick_record.items()):
            if rec["quotes"] or rec["trades"]:
                out[sym] = {"quotes": rec["quotes"], "trades": rec["trades"]}
                rec["quotes"], rec["trades"] = [], []
            if self.now_fn().timestamp() > rec["until"] and not rec["quotes"] and not rec["trades"]:
                self.tick_record.pop(sym, None)
        return out

    def _latency(self, ts):
        try:
            local = ts.astimezone(ET) if ts.tzinfo else ts
            ms = (self.now_fn() - ts).total_seconds() * 1000.0
            self.latency.setdefault(local.strftime("%H:%M"), []).append(round(ms, 1))
        except Exception:
            pass

    @_locked
    def on_trade(self, sym, price, size, ts, exchange=None, conditions=None):
        if exchange:
            self.exchanges[exchange] = self.exchanges.get(exchange, 0) + 1
        self.last_message_at = self.now_fn()
        self.trades_seen += 1
        self._latency(ts)
        self._tick(sym, "trades", {"t": _iso(ts), "p": price, "s": size})
        local = ts.astimezone(ET) if ts.tzinfo else ts
        if (local.hour, local.minute) < (9, 30):
            # GR-12: a print before 09:30 is a pre-market measure and never a session candle. It used
            # to build a bar like any other, so `session_vwap` and EMA9 counted the pre-market: one
            # 08:00 print pulled the session VWAP from 100.68 to 99.12, and conditions 2 and 3
            # differed from the replay - which has no pre-market bars - until about 10:10.
            self.premarket[sym] = self.premarket.get(sym, 0.0) + float(size or 0)
            self.last_trade[sym] = (price, local)
            return
        minute = ts.replace(second=0, microsecond=0)
        # A2B-15: the minute's candle is already written. A late print belongs to a minute that is over
        # and cannot change that candle; it used to fall through to the `bucket is None` branch and start
        # a NEW bucket at the sealed minute, so the next seal appended a second candle with the same
        # timestamp - the live series counted both prints and the recording callback only the first.
        if (sym, _iso(minute)) in self._sealed:
            self.late_prints_after_seal += 1
            return
        # GR-13: a print whose condition is excluded from the price still counts in the volume, and
        # never sets the open, high, low or close. The replay reads Alpaca's own bars, which apply
        # these rules; without them a single odd lot or out-of-sequence print could set the opening
        # range live that the replay never sees, or reach a stop level the replay never reaches.
        priced = not (set(conditions or ()) & EXCLUDED_FROM_PRICE)
        b = self.bucket.get(sym)
        if b is None or minute > b["t"]:
            if b is not None:
                # the previous bucket's minute is over by construction: this trade is in a later one
                self.seal(sym, now=minute)
            self.bucket[sym] = {"t": minute,
                                "o": price if priced else None, "h": price if priced else None,
                                "l": price if priced else None, "c": price if priced else None,
                                "v": size, "vw": price * size, "n": 1}
            return
        if minute < b["t"]:
            return                      # a late trade for a sealed minute: it cannot change a decision
        if priced:
            b["o"] = price if b["o"] is None else b["o"]
            b["h"] = price if b["h"] is None else max(b["h"], price)
            b["l"] = price if b["l"] is None else min(b["l"], price)
            b["c"] = price
        b["v"] += size
        b["vw"] += price * size
        b["n"] += 1

    @_locked
    def on_status(self, sym, code, message, ts=None):
        """A trading-status message: halt, pause, resumption. This is the halt source, not /v2/assets."""
        state = "halted" if str(code).upper() in HALT_CODES else (
            "resumed" if str(code).upper() in RESUME_CODES else "unknown")
        self.last_message_at = self.now_fn()
        self.status[sym] = {"code": code, "message": message, "ts": ts, "state": state,
                            "halted": state == "halted"}
        return state

    def is_halted(self, sym):
        return bool((self.status.get(sym) or {}).get("halted"))

    @_locked
    def on_quote(self, sym, bid, ask, ts, bx=None, ax=None):
        self.last_message_at = self.now_fn()
        self.quotes_seen += 1
        if self.first_quote_ts is None:
            self.first_quote_ts = ts
        for code in (bx, ax):
            if code:
                self.exchanges[code] = self.exchanges.get(code, 0) + 1
        self._latency(ts)
        self._tick(sym, "quotes", {"t": _iso(ts), "bid": bid, "ask": ask, "bx": bx, "ax": ax})
        self.quote[sym] = {"bid": bid, "ask": ask, "ts": ts}
        # L13: the stream is the live source, so it must feed the series the decision quote reads.
        # Without this the series held one REST snapshot per qualifying spell and every later minute
        # of the same spell was refused as quote_stale while a fresh quote sat in self.quote.
        self._remember_quote(sym, self.quote[sym])

    @_locked
    def seal(self, sym, now=None):
        """Seal one bucket, but only once its minute has ended. GR-4.

        A bucket belongs to the minute of its trades, and it is a candle only when that minute is
        over. The decision cycle runs at the minute plus one second, so at 09:41:01 the 09:41 bucket
        holds one second of prints: sealing it turned that fragment into a complete candle, made
        `bars[-1]` a one-second bar, judged conditions 1, 3 and 4 on it, compared a second of volume
        with a whole minute's baseline in condition 5, and then sealed the same minute again when it
        really closed, so the minute appeared twice. A bar whose close is after `now` is not a bar.
        """
        b = self.bucket.get(sym)
        if not b:
            return None
        if not _bucket_closed(b["t"], now if now is not None else self.now_fn()):
            return None                  # the minute is still forming: it is not a candle yet
        if b.get("o") is None:
            # every print in this minute was excluded from the price, so there is no candle to write:
            # a bar with no price is not a bar, and its volume is still counted below
            self.bucket.pop(sym, None)
            self._latency(b["t"])
            return None
        self.bucket.pop(sym, None)
        self._sealed.add((sym, _iso(b["t"])))
        bar = {"t": _iso(b["t"]), "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "v": b["v"],
               "vw": (b["vw"] / b["v"]) if b["v"] else b["c"], "n": b.get("n", 0)}
        self.bars.setdefault(sym, []).append(bar)
        self.last_trade[sym] = (b["c"], b["t"])
        self._emit(sym, bar)
        return bar

    def _emit(self, sym, bar):
        """Persist a sealed candle exactly once, whatever path produced it."""
        key = (sym, bar["t"])
        if key in self._written or self.on_bar is None:
            return
        self._written.add(key)
        self.on_bar(sym, bar)

    def minute_key(self, bar):
        """The instant a bar belongs to, whatever shape its timestamp string arrived in.

        2026-12-14: two writers stamp the same minute differently - the tape writes
        `2026-12-14T14:30:00.000Z` and the REST backfill writes `2026-12-14T14:30:00Z` - and `load`
        deduplicated on the raw string. A minute both sources covered therefore landed twice, and
        VWAP (condition 3) and EMA9 (condition 4) counted that minute's volume and its close twice.
        A minute is the instant, not the spelling.
        """
        t = bar.get("t") if isinstance(bar, dict) else bar
        try:
            return parse_iso(t) if isinstance(t, str) else t
        except Exception:                                  # noqa: BLE001 - an unreadable stamp keys itself
            return t

    def bar_sort_key(self, bar):
        """Order by instant, so a mixed-shape bar list is still in time order."""
        m = self.minute_key(bar)
        if isinstance(m, datetime):
            if m.tzinfo is None:
                m = m.replace(tzinfo=timezone.utc)
            return (0, m.timestamp())
        return (1, 0.0)

    @_locked
    def load(self, day_bars, quotes=None, minute=None):
        """A2B-02: install completed bars from the REST source - a restart's backfill.

        `ReplayMarket` has always had a `load`; `LiveMarket` did not, and `backfill_session_bars`
        guarded its call with `hasattr(self.market, "load")`, so on the live class the guard was False
        and a successful backfill of 7,620 bars left the market holding none. A bar the tape already
        built wins over the REST copy of the same minute: the tape is what traded. The minute is
        compared as an instant (see `minute_key`), because the two writers stamp it differently.
        Returns
        {symbol: bars installed}, so the caller can record what actually landed.
        """
        added = {}
        for sym, rows in (day_bars or {}).items():
            have = {self.minute_key(b) for b in (self.bars.get(sym) or [])}
            fresh = []
            for r in (rows or []):
                if not r:
                    continue
                k = self.minute_key(r)
                if k in have:
                    continue                    # the tape's copy of this minute is held: it is what traded
                have.add(k)
                fresh.append(dict(r))
            if not fresh:
                continue
            series = list(self.bars.get(sym) or []) + fresh
            series.sort(key=self.bar_sort_key)
            self.bars[sym] = series
            last = series[-1]
            # session 2026-12-14, commit 62f2beb (SPEC v09 §2.3): the same key the dedup above uses,
            # so one unreadable stamp cannot raise out of load and abort a restart's recovery after
            # this symbol's bars are already installed.
            # `minute_key` returns the stamp unchanged when it cannot parse it, and `last_trade`
            # holds an instant, so a stamp that is not one leaves the time unset rather than a string.
            key = self.minute_key(last)
            self.last_trade[sym] = (last.get("c"), key if isinstance(key, datetime) else None)
            for r in fresh:
                self._emit(sym, r)
            added[sym] = len(fresh)
        for sym, q in (quotes or {}).items():
            if len(q) == 2:
                self.set_quote(sym, q[0], q[1], minute or self.now_fn(), source="rest")
        if minute is not None:
            self.last_message_at = minute
        return added

    @_locked
    def seal_all(self, before=None):
        """Seal every bucket whose minute ended before `before`, the decision minute.

        GR-4: the cycle seals the minute that just closed and never the one it is running inside.
        """
        before = before if before is not None else self.now_fn()
        out = []
        for sym in list(self.bucket):
            bar = self.seal(sym, now=before)
            if bar is not None:
                out.append(bar)
        return out

    # -- the interface the engine reads
    @_locked
    def bars_for(self, sym):
        return list(self.bars.get(sym) or [])

    @_locked
    def snapshot(self, sym):
        q = self.quote.get(sym) or {}
        bars = self.bars.get(sym) or []
        last = self.last_trade.get(sym)
        # a missing price is None, never zero: a zero that reads as a price can fire a stop, pass a
        # condition or divide a return, and it is indistinguishable from a real 0.00 in the log.
        px = (last[0] if last else (bars[-1]["c"] if bars else None))
        last_bar = next((b for b in reversed(bars) if b), None)
        vw = None
        if bars:
            vol = sum(b["v"] for b in bars)
            vw = sum(b["vw"] * b["v"] for b in bars) / vol if vol else bars[-1]["c"]
        return {"bid": q.get("bid") or 0, "ask": q.get("ask") or 0, "last": px,
                "quote_ts": _iso(q["ts"]) if q.get("ts") else "",
                # the session open by its own timestamp: a name with no 09:30 candle must not have
                # the 09:31 open passed off as the open (CL-5: a missing minute is a gap)
                "open": _signals.session_open(bars)[0],
                # A2B-31: the last COMPLETED minute, as a bar. A stop triggers on a trade at or below
                # the level and a gap fills at the triggering bar's open, so a caller that only has
                # `last` (one print, at the moment of evaluation) and `open` (the session's) cannot
                # run either rule. None when no minute has closed yet, and a bar list can hold None
                # for a minute-indexed script, so the last non-empty bar is the one meant.
                "last_bar": dict(last_bar) if last_bar else None,
                "vwap": vw, "prev_close": self.prev_close.get(sym),
                "bars": len(bars)}


def quote_age(ts, now):
    """Seconds between a quote's exchange timestamp and the decision moment, or None if unreadable."""
    try:
        t = parse_iso(ts) if not isinstance(ts, datetime) else ts
    except Exception:
        return None
    if t is None:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    n = now if isinstance(now, datetime) else parse_iso(now)
    if n is None:
        return None
    if n.tzinfo is None:
        n = n.replace(tzinfo=timezone.utc)
    return (n - t).total_seconds()


def fetch_quote_snapshot(client, symbol, feed="sip"):
    """One REST snapshot for one name, used the first time it qualifies (SPEC v06 §10).

    Returns {"bid","ask","ts"} with the quote's exchange timestamp, or None when the response has no
    usable quote. The caller times the call and records it as a stage; nothing here decides.
    """
    code, body = client.get("/v2/stocks/%s/snapshot" % symbol, {"feed": feed}, data=True)
    if code != 200 or not isinstance(body, dict):
        return None
    q = body.get("latestQuote") or {}
    bid, ask = float(q.get("bp") or 0), float(q.get("ap") or 0)
    if bid <= 0 or ask <= 0:
        return None
    return {"bid": bid, "ask": ask, "ts": q.get("t")}


def percentiles(values):
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    vals = sorted(values)
    def p(q):
        return round(vals[min(len(vals) - 1, int(len(vals) * q))], 1)
    return {"n": len(vals), "p50": p(0.50), "p95": p(0.95), "max": round(vals[-1], 1)}


def latency_report(latency, warn_ms=None):
    """p50, p95 and max per minute, plus the worst minute, and which minutes are untrustworthy."""
    per = {m: percentiles(v) for m, v in sorted(latency.items())}
    worst = None
    for m, st in per.items():
        if st["p95"] is not None and (worst is None or st["p95"] > per[worst]["p95"]):
            worst = m
    over = [m for m, st in per.items() if warn_ms and st["p95"] is not None and st["p95"] > warn_ms]
    return {"per_minute": per, "worst_minute": worst,
            "overall": percentiles([x for v in latency.values() for x in v]),
            "warn_ms": warn_ms, "minutes_over_warn": over,
            "trustworthy": not over}


class ReplayMarket(LiveMarket):
    """A market fed from a script: bars per symbol, quotes per symbol, minute by minute.

    set_minute(dt, quotes, bars) replaces the session state up to that minute. It is the only data
    source the tests and the replay harness use, so the decision path is the same code as live.
    """

    def __init__(self, symbols, now_fn=None):
        LiveMarket.__init__(self, symbols, now_fn=now_fn)
        self.scripted = {}

    def load(self, day_bars, quotes, minute=None):
        """day_bars: {sym: [bar, ...]} already completed; quotes: {sym: (bid, ask, ts)}.

        A2B-02: returns {symbol: bars installed}, the same shape `LiveMarket.load` returns, so the
        backfill's record says what landed whichever market it ran on.
        """
        added = {}
        for sym, rows in day_bars.items():
            self.bars[sym] = [dict(r) for r in rows]
            if rows:
                self.last_trade[sym] = (rows[-1]["c"], parse_iso(rows[-1]["t"]).astimezone(ET))
            for r in rows:
                self._emit(sym, r)
            added[sym] = len(rows)
        for sym, q in (quotes or {}).items():
            if len(q) == 2:
                bid, ask = q
                ts = minute or self.now_fn()
            else:
                bid, ask, ts = q
            self.quote[sym] = {"bid": bid, "ask": ask, "ts": ts if isinstance(ts, datetime) else parse_iso(ts)}
            self._remember_quote(sym, self.quote[sym])
            if bid:
                # in replay data the only price series is the quote: the last trade follows the bid
                self.last_trade[sym] = (bid, ts if isinstance(ts, datetime) else parse_iso(ts))
        if minute is not None:
            self.last_message_at = minute
        return added


# ---------------------------------------------------------------- REST: bars, assets, daily bars
class BarsTruncated(RuntimeError):
    """A bars read did not finish: its page cap was reached with a token still present.

    GR-5. Alpaca applies `limit` across all the symbols in the request and sorts by symbol, so a
    capped read does not shorten every name a little - every name after the cut has NO bars, and the
    name at the cut has a partial window. For the volume baseline that means condition 5 can never
    pass for the names past the cut, and passes against the wrong number for the name at the cut.
    A partial baseline is not a baseline, so a read that ends on the cap is a failure.
    """

    def __init__(self, symbols, pages, collected):
        self.symbols, self.pages, self.collected = list(symbols), pages, collected
        super().__init__("bars read stopped on its page cap after %d pages with a token still "
                         "present: %d of %d names collected" % (pages, len(collected), len(symbols)))


# One-minute bars per symbol per calendar day can never exceed a day's minutes. A strict read sized
# from its own window (PAGECAP, 16 Dec 2026) cannot end on its cap while the provider still has rows:
# the fixed 50 pages x 10,000 bars held 25 names x 26 sessions of extended-hours minutes only while
# the 37-day window held 25 sessions, and the morning it held 26 the engine refused every start.
MINUTES_PER_DAY = 1440


def pages_for_window(n_symbols, calendar_days, page_limit=10000, slack=5):
    """The page cap for a one-minute bars read of `n_symbols` over `calendar_days`.

    The bound counts every minute of every calendar day (weekends included) plus one day for the
    session in progress, so a read that reaches it is a runaway token, never a window that grew.
    """
    bars = int(n_symbols) * (int(calendar_days) + 1) * MINUTES_PER_DAY
    return int(math.ceil(bars / float(page_limit))) + int(slack)


def fetch_bars(client, symbols, start_iso, end_iso=None, feed="sip", timeframe="1Min",
               page_limit=10000, max_pages=50, log=None, adjustment="raw", strict=False):
    """1-minute bars for many symbols, following next_page_token to the last page.

    `adjustment` is "raw" by default because the replay must see the prices that traded on the day.
    The live volume baseline asks for "split" instead: a 10:1 split multiplies the share count by ten,
    so a raw baseline makes condition 5 pass on the split itself, and every split that matters to
    today's baseline happened before today, so there is no lookahead in adjusting it.

    Alpaca applies `limit` to the whole response across symbols, sorts by symbol and hands back a
    token for the rest. Reading one page is what blinded half of Friday's ten-name watchlist from
    11:22 ET; at 190 names the first page would end before 09:36. Every page is followed here, and a
    failed page is reported through `log(event, payload)` and ends the read with what was collected.

    `strict=True` (the volume baseline, GR-5) turns an unfinished read into `BarsTruncated` instead
    of a partial result: the caller must refuse rather than build a baseline over half the pool.
    """
    out, token, pages, failed = {}, None, 0, None
    params = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start_iso,
              "limit": page_limit, "adjustment": adjustment, "feed": feed, "sort": "asc"}
    if end_iso:
        params["end"] = end_iso
    while pages < max_pages:
        q = dict(params, page_token=token) if token else params
        code, body = client.get("/v2/stocks/bars", q, data=True)
        pages += 1
        if code != 200 or not isinstance(body, dict):
            failed = {"page": pages, "code": code, "detail": str(body)[:200]}
            if log:
                log("system.jsonl", {"event": "bars_page_failed", "page": pages, "code": code,
                                     "symbols": len(symbols), "symbols_with_bars": len(out),
                                     "detail": str(body)[:200]})
            token = None
            break
        for sym, rows in (body.get("bars") or {}).items():
            out.setdefault(sym, []).extend(rows or [])
        token = body.get("next_page_token")
        if not token:
            break
    else:
        # the loop ran out of pages with a token still in hand: the read is not finished
        if log:
            log("system.jsonl", {"event": "bars_page_failed", "page": pages, "code": "max_pages",
                                 "symbols": len(symbols)})
    if strict and (token or failed):
        raise BarsTruncated(symbols, pages, out)
    return out


def fetch_assets(client, symbols):
    """The asset record for each symbol from /v2/assets, one request.

    /v2/assets is authoritative for whether a symbol is tradable at all and whether the asset is
    active. It does not carry the exchange's halt state: a halt is published on the trading-status
    stream, so `asset_ok` treats a `halted`/`trading_status` field as a veto when a caller has
    merged one in, and otherwise checks tradable and status only.
    """
    code, body = client.get("/v2/assets", {"symbols": ",".join(symbols), "status": "active"})
    if code != 200 or not isinstance(body, list):
        return {}, code
    return {str(a.get("symbol")).upper(): a for a in body if a.get("symbol")}, code


def asset_ok(asset):
    """(ok, reason). A missing record is not an asset: unknown is refused, never assumed tradable."""
    if not asset:
        return False, "asset_unknown"
    if asset.get("tradable") is False:
        return False, "not_tradable"
    status = str(asset.get("status") or "").lower()
    if status and status != "active":
        return False, "asset_" + status
    if asset.get("halted") is True:
        return False, "halted"
    ts = str(asset.get("trading_status") or "").lower()
    if ts and ts not in ("trading", "active"):
        return False, "trading_status_" + ts
    return True, "ok"


class SessionHoursUnavailable(RuntimeError):
    """The exchange calendar could not be read, so the session's close is unknown."""


class BaselineUnavailable(RuntimeError):
    """The volume baseline could not be built in full, so the session cannot be judged on condition 5.

    GR-5: a baseline over part of the pool is not a baseline. The session is refused rather than run
    on a volume reference that most of the names do not have.
    """


CLOSE_MARGIN_MIN = 10          # flat by close minus ten: 15:50 on a 16:00 close, 12:50 on a 13:00 close
CONFIRM_MARGIN_MIN = 8         # confirm by close minus eight


def session_hours(client, day, log=None):
    """That date's exchange close, from /v2/calendar, and the flat and confirm times derived from it.

    A half day closes at 13:00, and a flatten fixed at 15:50 would then post a market sell into a
    closed market and leave the position overnight, which SPEC v06 §7 forbids. The calendar is read
    once before the open so the day's timing is decided and logged then, not discovered at 13:00.

    A failed read raises. Guessing 15:50 is exactly wrong on the day it matters: a failed calendar
    is the case where the day might be a half day and nobody knows, and a missed session is
    recoverable while a position held overnight is not.
    """
    code, rows = client.get("/v2/calendar", {"start": day, "end": day})
    if code != 200 or not rows:
        raise SessionHoursUnavailable("calendar read failed for %s: http %s %s" % (day, code, str(rows)[:200]))
    row = rows[0] if isinstance(rows, list) else rows
    try:
        close = str(row["close"])[:5]
        hh, mm = [int(x) for x in close.split(":")]
    except (KeyError, TypeError, ValueError):
        raise SessionHoursUnavailable("calendar row has no readable close: %r" % (row,))
    close_min = hh * 60 + mm
    flat_min = close_min - CLOSE_MARGIN_MIN
    confirm_min = close_min - CONFIRM_MARGIN_MIN
    fmt = lambda m: "%02d:%02d" % (m // 60, m % 60)
    out = {"day": day, "open": str(row.get("open", ""))[:5], "close": close,
           "flat_by": fmt(flat_min), "confirm_by": fmt(confirm_min),
           "close_margin_min": CLOSE_MARGIN_MIN, "confirm_margin_min": CONFIRM_MARGIN_MIN,
           "calendar_date": row.get("date"), "source": "/v2/calendar",
           "rule": "the flatten is the exchange close minus ten minutes and the confirmation close "
                   "minus eight; on a half day that is 12:50 and 12:52, not 15:50 and 15:52"}
    if log:
        log("system.jsonl", dict(out, event="session_hours", at=day,
                                 rule_text="SPEC v06 §7: no position may stay overnight, so the "
                                           "flatten follows the exchange calendar, not a fixed 15:50"))
    return out


def session_closes(client, start_day, end_day):
    """{date: "HH:MM" close} for every session from `start_day` to `end_day`, from /v2/calendar.

    B4 (§2.7): a prior session's minutes after its own close are not session minutes. On a half day
    the tape runs on past 13:00 on post-close prints, and the baseline, the ATR calibration and the
    prior ATR bars must not read them. A read that fails raises: the caller decides what a window
    with an unknown calendar means for it, and none of them may assume every day closed at 16:00.
    """
    code, rows = client.get("/v2/calendar", {"start": start_day, "end": end_day})
    if code != 200 or not isinstance(rows, list):
        raise SessionHoursUnavailable("calendar read failed for %s..%s: http %s %s"
                                      % (start_day, end_day, code, str(rows)[:200]))
    out = {}
    for row in rows:
        try:
            out[str(row["date"])[:10]] = str(row["close"])[:5]
        except (KeyError, TypeError):
            continue
    return out


def daily_dollar_volume(client, symbols, sessions=20, feed="sip", log=None, before=None):
    """Average daily traded value over the last `sessions` sessions, per symbol, on SIP.

    Not the ranking: since RK the pre-open ranks from the prior sessions' regular-hours minutes with
    `signals.ranking_traded_value`, the replay's own sum, because daily bars may carry extended-hours
    prints. Kept for tools that want the daily figure; the universe cut does not read it. Daily bars are fetched with pagination like any other bars
    read; a symbol with no rows gets 0.0 and sinks in the ranking rather than being dropped
    silently, so the pool stays 190 names and the cut stays at 100.
    """
    start = (datetime.now(timezone.utc) - timedelta(days=sessions * 3 + 20)).strftime("%Y-%m-%dT00:00:00Z")
    rows = fetch_bars(client, symbols, start, feed=feed, timeframe="1Day", log=log)
    out = {}
    for sym in symbols:
        got = rows.get(sym) or []
        if before:
            # RK (SPEC v10 §3.1, §11.1): the 20 sessions BEFORE the session, as the replay ranks. At
            # the 09:20 pre-open the read has no end, and today's bar - the pre-market prints - came
            # back as the newest row and took one of the 20 places.
            got = [b for b in got if (_bar_day_et(b) or "") < str(before)]
        days = sorted(got, key=lambda b: b.get("t") or "")[-sessions:]
        # v06 §13 item 5: a name with 19 prior sessions is NOT qualified. A baseline averaged over
        # whatever history happens to exist is a different rule from the one that was approved, and
        # it would let a name into the pool on a window nobody chose.
        if len([b for b in days if float(b.get("v") or 0) > 0]) < sessions:
            continue
        values = []
        for b in days:
            vw = b.get("vw") or b.get("c") or 0
            v = float(b.get("v") or 0)
            if vw and v:
                values.append(float(vw) * v)
        out[sym] = round(sum(values) / len(values), 2) if values else 0.0
    return out, len(rows)


def _bar_day_et(b):
    """The ET session date a bar belongs to; None when its stamp cannot be read."""
    try:
        return parse_iso(b["t"]).astimezone(ET).strftime("%Y-%m-%d")
    except Exception:                               # noqa: BLE001 - an unreadable stamp is no day
        return None


# ---------------------------------------------------------------- the Alpaca stream client
class SipStream:
    """One connection to the SIP stream for 190 symbols, reconnecting without losing the session.

    The Alpaca stream speaks JSON arrays: an auth handshake, then `{"T":"t"}` trades and
    `{"T":"q"}` quotes. This class only translates frames into LiveMarket calls and keeps
    `last_message_at` current, which is what the watchdog reads. It never decides anything.
    """

    def __init__(self, key_id, secret, market, url, channels=("trades", "quotes"),
                 ws_factory=WsClient, sleep=time.sleep, on_event=None, max_backoff=30, feed="sip"):
        self.key_id = key_id
        self.secret = secret
        self.market = market
        self.url = url
        self.channels = list(channels)
        self.ws_factory = ws_factory
        self.sleep = sleep
        self.on_event = on_event or (lambda event, payload: None)
        self.max_backoff = max_backoff
        self.stop_flag = False
        self.reconnects = 0
        self.ws = None
        self.feed = (feed or "sip").lower()
        self.auth_refused = False
        self.auth_message = None

    def _send(self, obj):
        self.ws.send_text(json.dumps(obj))

    def connect(self):
        if self.feed == "sip" and feed_of_url(self.url) != "sip":
            # never silently run the declared session on a lesser feed
            raise FeedRefused("feed=sip was requested but the stream URL selects %r (%s)"
                              % (feed_of_url(self.url), self.url))
        self.ws = self.ws_factory(self.url).connect()
        self._send({"action": "auth", "key": self.key_id, "secret": self.secret})
        first = json.loads(self.ws.recv_text())
        if not (isinstance(first, list) and first and first[0].get("T") == "success" and first[0].get("msg") == "connected"):
            self.auth_refused = True
            self.auth_message = str(first)[:300]
            self.on_event("stream_auth_refused", {"feed": self.feed, "url": self.url, "resp": self.auth_message})
            raise FeedRefused("feed=%s was requested and the stream refused the credentials: %s"
                              % (self.feed, self.auth_message))
        # trades and statuses for the whole pool; quotes on demand only (SPEC v06 §10)
        self._send({"action": "subscribe", "trades": self.market.symbols,
                    "statuses": self.market.symbols})
        ack = json.loads(self.ws.recv_text())
        # A2B-03: the subscribe ack was read and never examined. An error frame here - an auth
        # rejection that arrives after the greeting, a refused subscription - left the caller with a
        # connected stream, `auth_refused` False, and a socket that would never deliver a quote.
        self._require_no_error(ack)
        if self.market.quote_interest:
            self._send({"action": "subscribe", "quotes": sorted(self.market.quote_interest)})
            ack = json.loads(self.ws.recv_text())
            self._require_no_error(ack)
        self.on_event("stream_subscribed", {"ack": ack, "symbols": len(self.market.symbols),
                                            "quotes": len(self.market.quote_interest)})
        if getattr(self.market, "quote_subscriber", None) is None:
            self.market.quote_subscriber = self.apply_interest
        return self

    def _require_no_error(self, frame):
        """A frame the stream answers with an error is a refusal, wherever it arrives.

        A2B-03: only the greeting was checked. The protocol's error frame is the server saying it will
        not do what was asked, and a session that treats it as an ack runs on a silent socket.
        """
        frames = frame if isinstance(frame, list) else [frame]
        for f in frames:
            if isinstance(f, dict) and str(f.get("T") or "").lower() == "error":
                self.auth_refused = True
                self.auth_message = str(f.get("msg") or f)[:300]
                self.on_event("stream_auth_refused", {"feed": self.feed, "url": self.url,
                                                      "resp": self.auth_message})
                raise FeedRefused("feed=%s: the stream refused the subscription: %s"
                                  % (self.feed, self.auth_message))
        return None

    def apply_interest(self, add, drop):
        """Apply one change of quote interest to the live socket, if it is up."""
        if self.ws is None:
            return False
        try:
            if add:
                self._send({"action": "subscribe", "quotes": sorted(add)})
            if drop:
                self._send({"action": "unsubscribe", "quotes": sorted(drop)})
            self.on_event("stream_quote_interest", {"add": sorted(add), "drop": sorted(drop)})
            return True
        except Exception as e:
            self.on_event("stream_quote_interest_failed", {"error": str(e), "add": sorted(add),
                                                           "drop": sorted(drop)})
            return False

    def handle(self, msg):
        if isinstance(msg, dict):
            msg = [msg]
        for m in msg:
            t = m.get("T")
            try:
                if t == "t":
                    # GR-13: the frame's own conditions (`c`), so the bar builder can apply the same
                    # rules Alpaca applies to the bars the replay reads
                    self.market.on_trade(m["S"], float(m["p"]), float(m.get("s") or 0), parse_iso(m["t"]),
                                         exchange=m.get("x"), conditions=m.get("c"))
                elif t == "q":
                    self.market.on_quote(m["S"], float(m.get("bp") or 0), float(m.get("ap") or 0),
                                         parse_iso(m["t"]), bx=m.get("bx"), ax=m.get("ax"))
                elif t == "s":
                    self.market.on_status(m["S"], m.get("sc"), m.get("sm"),
                                          parse_iso(m["t"]) if m.get("t") else None)
                elif t in ("error", "subscription"):
                    self.on_event("stream_" + t, m)
            except Exception as e:
                self.on_event("stream_message_error", {"msg": m, "error": str(e)})

    def run(self, should_stop=None):
        """Read frames until stopped. A dropped connection reconnects with exponential backoff.

        Reconnection is deliberately outside the decision path: the market object keeps every bar
        already sealed, and the engine's staleness gate decides what to do about the gap.
        """
        backoff = 1
        while not self.stop_flag and not (should_stop and should_stop()):
            try:
                if self.ws is None:
                    self.connect()
                    backoff = 1
                self.handle(json.loads(self.ws.recv_text()))
            except FeedRefused:
                # a refused feed is fatal, not a dropped connection: retrying would silently
                # downgrade the session the declarations describe
                raise
            except Exception as e:
                self.reconnects += 1
                self.on_event("stream_disconnected", {"error": str(e), "reconnects": self.reconnects})
                try:
                    if self.ws:
                        self.ws.close()
                except Exception:
                    pass
                self.ws = None
                self.sleep(backoff)
                backoff = min(self.max_backoff, backoff * 2)

    def close(self):
        self.stop_flag = True
        if self.ws:
            self.ws.close()


def probe_feed(key_id, secret, url, feed="sip", symbol="SPY", timeout=20.0,
               ws_factory=WsClient, clock=time.time, sleep=time.sleep):
    """Connect once, subscribe one symbol's quotes, read the first quote, and report what came back.

    This is the only place the SIP entitlement is observable: the key page shows a key, not a
    subscription, and no REST call states it. The observation is returned, not decided on; the
    caller refuses to run when the answer is not SIP.
    """
    feed = (feed or "sip").lower()
    obs = {"requested_feed": feed, "url": url, "url_feed": feed_of_url(url), "tape": "none",
           "first_quote_ts": None, "quotes": 0, "exchanges": {}, "auth_refused": False,
           "auth_message": None, "error": None}
    ws = None
    try:
        ws = ws_factory(url).connect()
        ws.send_text(json.dumps({"action": "auth", "key": key_id, "secret": secret}))
        first = json.loads(ws.recv_text())
        ok = isinstance(first, list) and first and first[0].get("T") == "success" \
            and first[0].get("msg") == "connected"
        if not ok:
            obs["auth_refused"] = True
            obs["auth_message"] = str(first)[:300]
            return obs
        ws.send_text(json.dumps({"action": "subscribe", "quotes": [symbol]}))
        deadline = clock() + float(timeout)
        while clock() < deadline:
            msg = json.loads(ws.recv_text())
            for m in (msg if isinstance(msg, list) else [msg]):
                if m.get("T") == "error":
                    obs["auth_refused"] = True
                    obs["auth_message"] = str(m)[:300]
                    return obs
                if m.get("T") == "q":
                    obs["quotes"] += 1
                    for code in (m.get("bx"), m.get("ax")):
                        if code:
                            obs["exchanges"][code] = obs["exchanges"].get(code, 0) + 1
                    if obs["first_quote_ts"] is None:
                        obs["first_quote_ts"] = m.get("t")
                    obs["tape"] = tape_of(obs["exchanges"])
                    return obs
        obs["error"] = "no quote within %.0fs" % float(timeout)
        return obs
    except FeedRefused:
        raise
    except Exception as e:
        obs["error"] = "%s: %s" % (type(e).__name__, e)
        return obs
    finally:
        try:
            if ws is not None:
                ws.close()
        except Exception:
            pass


def start_stream_thread(stream):
    th = threading.Thread(target=stream.run, name="sip-stream", daemon=True)
    th.start()
    return th
