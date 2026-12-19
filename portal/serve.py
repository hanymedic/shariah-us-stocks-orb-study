#!/usr/bin/env python3
"""The portal server: static files out, one JSON snapshot built from the engine's files.

    python3 serve.py --home /srv/paper/sessions/2026-12-14 --port 8787

What it does
  * serves ./web (index.html, app.js, charts.js, styles.css) - no build step, no CDN, no fonts
  * answers GET /api/snapshot with portal_model.build(), re-read on every request so a page left
    open picks up the next cycle on its own
  * binds one port and opens no outbound connection: nothing in this file imports a client

Flags
  --home DIR     the session directory the engine writes (portal_live.json, heartbeat.json, ...)
  --port N       default 8787
  --host ADDR    default 127.0.0.1. A non-loopback address publishes open positions, P&L and the
                 near-miss list with no authentication, on the box that holds the broker keys, so
                 it needs --allow-remote and belongs behind a proxy or a firewall
  --allow-remote permit a non-loopback --host (refused without it)
  --max-concurrent N how many calls may be served at once, default 4: the engine shares this box
                 and needs the CPU at the close
  --replay       pin the page's clock to the payload's own asof, for a session that has ended
  --fixture      serve fixtures/fixture-payload.json as the payload, banner-marked as synthetic
  --check        print one snapshot and exit (no server), for a smoke test on the VPS
  --check-index F validate a replay index.json against what the page reads, then exit
  --poll-ms N    how often the page re-reads the snapshot, default 5000
  --sessions DIR the session directories the performance view reads, one per trading day
                 (default: the parent of --home when --home names a dated session)
  --replay-dir D where the replay writes index.json (default: <sessions>/../replay)
  --strict-paths refuse to start when --sessions or --replay-dir is unset. The unit sets this: a
                 service that starts on a guessed path looks fine and shows one session

Python 3.8+ standard library only. Nothing else is installed on the VPS but Python.
"""
import argparse
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import performance
import portal_model

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
FIXTURE = os.path.join(HERE, "fixtures", "portal_live.json")

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}

# The page may load only what this server serves. If a future edit adds a CDN, a web font or an
# analytics call, the browser refuses it here rather than on his screen.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'none'; frame-ancestors 'none'; base-uri 'none'")

# The page's answer when the server cannot build one. The detail goes to the server's own stderr:
# an exception message can carry a path, a payload field or a value from the session directory, and
# this page is the one that must not disclose what it was not asked for.
GENERIC_ERROR = "the server could not build this response; the detail is in the server log"

LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")


class PortalServer(ThreadingHTTPServer):
    """A bounded threaded server: a burst is shed, never queued behind the engine.

    The engine runs on this box and flattens at the close, so two limits apply:

    * `slots` caps how many API responses are being built at once (default 4). That is the work
      that reads files and sums five years of sessions. A call that cannot get a slot is refused at
      once with 503 rather than queued behind the engine.
    * `max_conns` caps open connections (default 32). It exists so a burst cannot spawn threads
      without end; it is deliberately far above what one page needs, because a browser holds its
      keep-alive connections open for the life of the page.

    The slot is held per response, not per connection: a page keeps six connections open and would
    starve itself if a connection counted as work.
    """

    daemon_threads = True

    def __init__(self, addr, handler, cap=4, max_conns=32):
        self.slots = threading.BoundedSemaphore(max(1, int(cap)))
        self.max_conns = max(2, int(max_conns))
        self.open_conns = 0
        self.lock = threading.Lock()
        self.shed = 0
        ThreadingHTTPServer.__init__(self, addr, handler)

    def process_request(self, request, client_address):
        with self.lock:
            if self.open_conns >= self.max_conns:
                self.shed += 1
                too_many = True
            else:
                self.open_conns += 1
                too_many = False
        if too_many:
            body = b'{"error":"busy"}'
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                                b"Content-Type: application/json\r\n"
                                b"Content-Length: " + str(len(body)).encode() +
                                b"\r\nRetry-After: 2\r\nConnection: close\r\n\r\n" + body)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            ThreadingHTTPServer.process_request(self, request, client_address)
        except Exception:
            with self.lock:
                self.open_conns -= 1
            raise

    def process_request_thread(self, request, client_address):
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            with self.lock:
                self.open_conns -= 1


class Handler(BaseHTTPRequestHandler):
    server_version = "paperdesk-portal/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ plumbing
    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _snapshot(self):
        opts = self.server.portal
        home = opts["fixture_home"] if opts["fixture"] else opts["home"]
        return portal_model.build(home, replay=opts["replay"], fixture=opts["fixture"],
                                  poll_ms=opts["poll_ms"])

    def _performance(self, query):
        """The performance view for one source and one range. The range is the caller's."""
        opts = self.server.portal
        q = {}
        for part in (query or "").split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                q[k] = unquote(v)
        home = opts["home"]
        sessions = opts.get("sessions")
        replay_dir = opts.get("replay_dir")
        source = q.get("source") or "live"
        if opts["fixture"] and q.get("source") == "replay":
            # the fixture index lives beside the fixture payload, banner-marked as synthetic
            replay_dir = opts.get("fixture_home")
        return performance.build_performance(
            home, sessions=sessions, replay_dir=replay_dir, source=source,
            date_from=q.get("from") or None, date_to=q.get("to") or None,
            subject=q.get("subject") or None, fixture=opts["fixture"],
            upto=q.get("upto") or None)

    def _slot(self, what):
        """Take one build slot, or refuse the call rather than queue it behind the engine."""
        if self.server.slots.acquire(True, 5.0):
            return True
        self.server.shed += 1
        sys.stderr.write("portal: %s shed: every build slot is busy\n" % what)
        sys.stderr.flush()
        self._send(503, json.dumps({"error": "busy"}).encode(), CONTENT_TYPES[".json"],
                   {"Cache-Control": "no-store", "Retry-After": "2"})
        return False

    def _fail(self, what, exc):
        """Log the detail where only the operator sees it, and tell the page nothing more."""
        sys.stderr.write("portal: %s failed: %s: %s\n" % (what, type(exc).__name__, exc))
        sys.stderr.flush()
        self._send(500, json.dumps({"error": GENERIC_ERROR}).encode(), CONTENT_TYPES[".json"],
                   {"Cache-Control": "no-store"})

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/performance":
            if not self._slot("/api/performance"):
                return
            try:
                body = json.dumps(self._performance(self.path.split("?", 1)[1]
                                                    if "?" in self.path else "")).encode()
            except Exception as exc:
                self._fail("/api/performance", exc)
                return
            finally:
                self.server.slots.release()
            self._send(200, body, CONTENT_TYPES[".json"], {"Cache-Control": "no-store"})
            return
        if path == "/api/snapshot":
            if not self._slot("/api/snapshot"):
                return
            try:
                body = json.dumps(self._snapshot()).encode()
            except Exception as exc:  # the page must still say something went wrong
                self._fail("/api/snapshot", exc)
                return
            finally:
                self.server.slots.release()
            self._send(200, body, CONTENT_TYPES[".json"], {"Cache-Control": "no-store"})
            return
        if path == "/api/health":
            self._send(200, b'{"ok":true}', CONTENT_TYPES[".json"], {"Cache-Control": "no-store"})
            return
        self._static(path)

    do_HEAD = do_GET

    def _static(self, path):
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = os.path.realpath(os.path.join(WEB, rel))
        if not target.startswith(os.path.realpath(WEB) + os.sep) and target != os.path.realpath(WEB):
            self._send(403, b"forbidden", "text/plain; charset=utf-8")
            return
        if not os.path.isfile(target):
            # Unknown path: the page routes on the hash, so anything else is a real 404.
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = CONTENT_TYPES.get(os.path.splitext(target)[1].lower(), "application/octet-stream")
        with open(target, "rb") as f:
            body = f.read()
        cache = "no-store" if rel == "index.html" else "public, max-age=60"
        self._send(200, body, ctype, {"Cache-Control": cache})

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % args))
        sys.stdout.flush()


def parser():
    ap = argparse.ArgumentParser(description="Serve the paper-desk portal from the engine's files.")
    ap.add_argument("--home", required=False, default=os.environ.get("PORTAL_HOME", "."),
                    help="session directory holding portal_live.json")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORTAL_PORT", 8787)))
    ap.add_argument("--host", default=os.environ.get("PORTAL_HOST", "127.0.0.1"))
    ap.add_argument("--allow-remote", action="store_true",
                    help="permit a non-loopback --host; the page has no authentication")
    ap.add_argument("--max-concurrent", type=int, default=4,
                    help="calls served at once; the rest are refused rather than queued")
    ap.add_argument("--replay", action="store_true",
                    help="pin the clock to the payload's asof (a session that has ended)")
    ap.add_argument("--fixture", action="store_true",
                    help="serve the synthetic fixture payload, banner-marked as not engine output")
    ap.add_argument("--check", action="store_true", help="print one snapshot and exit")
    ap.add_argument("--check-index", default=None,
                    help="validate a replay index.json against what the page reads, then exit")
    ap.add_argument("--poll-ms", type=int, default=5000)
    ap.add_argument("--sessions", default=os.environ.get("PORTAL_SESSIONS"),
                    help="the directory holding one session directory per trading day")
    ap.add_argument("--replay-dir", default=os.environ.get("PORTAL_REPLAY_DIR"),
                    help="where the replay writes index.json")
    ap.add_argument("--strict-paths", action="store_true",
                    help="refuse to start when --sessions or --replay-dir is unset")
    return ap


def main(argv=None):
    args = parser().parse_args(argv)

    if args.check_index:
        with open(args.check_index) as f:
            doc = json.load(f)
        report = performance.validate_index(doc, os.path.dirname(os.path.abspath(args.check_index)))
        print(json.dumps(report, indent=1))
        return 0 if report["ok"] else 1

    if args.strict_paths and not args.fixture:
        missing = [name for name, value in (("--sessions / PORTAL_SESSIONS", args.sessions),
                                            ("--replay-dir / PORTAL_REPLAY_DIR", args.replay_dir))
                   if not value]
        if missing:
            sys.exit("refusing to start: %s unset. The page would fall back to a guessed path and "
                     "look fine while showing one session and looking for the holdout seal in the "
                     "wrong place. Set both, or run without --strict-paths for a manual look."
                     % " and ".join(missing))

    home = os.path.abspath(args.home)
    if args.host not in LOOPBACK and not args.allow_remote:
        sys.exit("refusing to bind %s: this page publishes open positions, P&L and the near-miss "
                 "list with no authentication, and this box holds the broker keys. Use the default "
                 "127.0.0.1 and reach it through a tunnel or a proxy, or pass --allow-remote if you "
                 "have put a proxy in front of it." % args.host)
    if args.fixture:
        if not os.path.exists(FIXTURE):
            sys.exit("fixture not found: %s" % FIXTURE)
        home = os.path.dirname(FIXTURE)
    if not os.path.exists(os.path.join(home, "portal_live.json")) and not args.fixture:
        sys.stderr.write("warning: %s has no portal_live.json yet; the page will say so\n" % home)

    if args.check:
        snap = portal_model.build(home, replay=args.replay, fixture=args.fixture,
                                  poll_ms=args.poll_ms)
        print(json.dumps(snap, indent=1))
        return 0


    httpd = PortalServer((args.host, args.port), Handler, cap=args.max_concurrent)
    httpd.portal = {"home": home, "replay": args.replay, "fixture": args.fixture,
                    "fixture_home": os.path.dirname(FIXTURE), "poll_ms": args.poll_ms,
                    "sessions": args.sessions, "replay_dir": args.replay_dir}
    print("portal on http://%s:%d  home=%s%s%s" % (args.host, args.port, home,
                                                   "  [replay]" if args.replay else "",
                                                   "  [fixture]" if args.fixture else ""))
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
