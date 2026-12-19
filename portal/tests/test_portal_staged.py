"""Tests for the portal. Standard library only: `python3 -m unittest discover -s tests`.

They cover the two rules that matter more than the look - a missing field is never a zero, and a
stopped engine is never shown as a live page - plus the plumbing that keeps the page offline.
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import portal_model  # noqa: E402
from datetime import datetime as dt  # noqa: E402

ET = portal_model.ET


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="portal-test-")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def snap(self, **kw):
        return portal_model.build(self.home, **kw)

    def widgets(self, snap, screen=None):
        out = {}
        for name, ws in snap["screens"].items():
            if screen and name != screen:
                continue
            for w in ws:
                out[w["id"]] = w
        return out


class TestMissingIsNeverZero(Base):
    def test_empty_payload_reports_missing_not_zero(self):
        snap = self.snap(replay=True)
        w = self.widgets(snap)
        self.assertEqual(w["acct.A"]["shape"], "missing")
        self.assertIn("accounts.A", [m["field"] for m in w["acct.A"]["missing"]])
        # nothing invented: no data at all rather than a dict of zeros
        self.assertEqual(w["acct.A"]["data"], {})
        self.assertEqual(w["books"]["shape"], "missing")
        self.assertEqual(w["stock.candles"]["shape"], "missing")

    def test_absent_costs_are_missing_not_zero(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED", "equity": 100263.11,
               "cash": 100263.11, "realized": 263.11, "positions": []})
        snap = self.snap(replay=True)
        a = self.widgets(snap)["acct.A"]
        self.assertIsNone(a["data"]["realized_net"])
        self.assertIsNone(a["data"]["costs_total"])
        self.assertIn("costs.net_realized", [m["field"] for m in a["missing"]])

    def test_flat_book_is_empty_not_missing(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0,
               "positions": []})
        w = self.widgets(self.snap(replay=True))["positions"]
        self.assertEqual(w["shape"], "empty")
        self.assertEqual(w["data"]["rows"], [])
        self.assertIn("Flat is a fact", w["note"])

    def test_partial_widget_names_the_field(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED",
               "accounts": {"A": {"equity": 100.0, "cash": 100.0, "realized": 0.0,
                                  "positions": [{"symbol": "MSFT", "qty": "45",
                                                 "avg_entry_price": "441.19",
                                                 "current_price": "441.86"}]}}})
        w = self.widgets(self.snap(replay=True))["positions"]
        self.assertEqual(w["shape"], "partial")
        fields = [m["field"] for m in w["missing"]]
        self.assertIn("positions[].stop", fields)
        self.assertEqual(w["data"]["rows"][0]["qty"], 45.0)  # a broker string, parsed


class TestUnrealizedIsNotZeroed(Base):
    def test_a_position_without_unrealized_marks_the_total_missing(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED",
               "accounts": {"A": {"equity": 100000.0, "cash": 50000.0, "realized": 0.0,
                                  "positions": [
                                      {"symbol": "MSFT", "qty": 10, "avg_entry_price": 400.0,
                                       "current_price": 410.0, "unrealized_pl": 100.0},
                                      {"symbol": "AVGO", "qty": 5, "avg_entry_price": 200.0,
                                       "current_price": 205.0}]}}})
        a = self.widgets(self.snap(replay=True))["acct.A"]
        self.assertIsNone(a["data"]["unrealized"])
        self.assertIn("accounts.A.positions[].unrealized_pl",
                      [m["field"] for m in a["missing"]])
        self.assertNotEqual(a["shape"], "fresh")

    def test_a_complete_set_of_marks_still_sums(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED",
               "accounts": {"A": {"equity": 100000.0, "cash": 50000.0, "realized": 0.0,
                                  "positions": [
                                      {"symbol": "MSFT", "qty": 10, "avg_entry_price": 400.0,
                                       "current_price": 410.0, "unrealized_pl": 100.0},
                                      {"symbol": "AVGO", "qty": 5, "avg_entry_price": 200.0,
                                       "current_price": 205.0, "unrealized_pl": 25.0}]}}})
        a = self.widgets(self.snap(replay=True))["acct.A"]
        self.assertAlmostEqual(a["data"]["unrealized"], 125.0)


class TestTheRangeControlExists(unittest.TestCase):
    """A control that only exists in the URL is not a control.

    The performance screen once returned before rendering the range bar, so forty-five lines of
    working code after the `return` were dead and the from/to inputs were never on the page. These
    are source checks because the suite has no DOM, and they fail if the wiring is removed or if
    the dead block comes back.
    """

    def read(self, name):
        with open(os.path.join(ROOT, "web", name)) as f:
            return f.read()

    def test_the_screen_is_given_the_range_bar(self):
        self.assertIn("rangeBar: rangeBar(p)", self.read("app.js"))

    def test_the_view_renders_it_above_the_scrubber(self):
        src = self.read("perf-view.js")
        self.assertIn("opts.rangeBar", src)
        self.assertLess(src.index("opts.rangeBar"), src.index('<div class="scrub">'))

    def test_the_inputs_match_what_the_wiring_binds(self):
        src = self.read("app.js")
        for token in ('id="perf-from"', 'id="perf-to"', "data-preset"):
            self.assertIn(token, src)
        self.assertIn('getElementById("perf-from")', src)

    def test_nothing_survives_after_the_screen_returns(self):
        src = self.read("app.js")
        self.assertNotIn('var out = head("Performance"', src)
        self.assertNotIn("out += rangeLine", src)


class TestBindingIsLocalByDefault(unittest.TestCase):
    def test_a_public_host_is_refused_without_allow_remote(self):
        import serve
        with self.assertRaises(SystemExit) as cm:
            serve.main(["--host", "0.0.0.0", "--check"])
        self.assertIn("refusing to bind", str(cm.exception.code))

    def test_the_default_host_is_loopback(self):
        import serve
        args = serve.parser().parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertFalse(args.allow_remote)
        self.assertIn(args.host, serve.LOOPBACK)

    def test_the_server_sheds_instead_of_queueing(self):
        import serve
        httpd = serve.PortalServer(("127.0.0.1", 0), serve.Handler, cap=1, max_conns=2)
        try:
            self.assertEqual(httpd.slots._value, 1)          # one response built at a time
            self.assertEqual(httpd.max_conns, 2)
            self.assertEqual(httpd.open_conns, 0)
        finally:
            httpd.server_close()

    def test_a_page_load_does_not_starve_itself(self):
        # a browser holds its keep-alive connections open for the life of the page; the build slot
        # is per response, so six open connections must not consume the four build slots
        import serve
        httpd = serve.PortalServer(("127.0.0.1", 0), serve.Handler, cap=4, max_conns=32)
        try:
            self.assertGreaterEqual(httpd.max_conns, 16)
            self.assertEqual(httpd.slots._value, 4)
        finally:
            httpd.server_close()


class TestStoppedEngine(Base):
    def payload(self, hb_at):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": hb_at, "market": "OPEN", "heartbeat": {"at": hb_at, "cycle": 3}})

    def test_old_heartbeat_stops_the_whole_page(self):
        now = datetime(2026, 12, 14, 11, 0, 0, tzinfo=ET)
        self.payload("2026-12-14 10:40:00 ET")
        snap = self.snap(now=now)
        self.assertEqual(snap["banner"]["level"], "stopped")
        self.assertIn("HAS NOT REPORTED", snap["banner"]["headline"])

    def test_fresh_heartbeat_is_live(self):
        now = datetime(2026, 12, 14, 11, 0, 0, tzinfo=ET)
        self.payload("2026-12-14 10:59:40 ET")
        snap = self.snap(now=now)
        self.assertEqual(snap["banner"]["level"], "ok")

    def test_no_heartbeat_at_all_says_so(self):
        snap = self.snap()
        self.assertEqual(snap["banner"]["level"], "stopped")
        self.assertEqual(snap["banner"]["headline"], "NO HEARTBEAT")

    def test_replay_pins_the_clock(self):
        self.payload("2026-12-11 16:02:41 ET")
        snap = self.snap(replay=True)
        self.assertEqual(snap["clock"]["mode"], "pinned")
        self.assertTrue(snap["clock"]["now"].startswith("2026-12-11T16:02:41"))
        self.assertEqual(snap["banner"]["level"], "replay")

    def test_every_widget_carries_mode_and_time(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        snap = self.snap(replay=True)
        for screen, ws in snap["screens"].items():
            for w in ws:
                self.assertIn(w["mode"], ("minute", "tick", "event"), w["id"])
                self.assertIn("asof", w, w["id"])
                self.assertIn("freshness", w, w["id"])
                if w["mode"] in ("minute", "tick") and w["shape"] in ("ok", "partial"):
                    self.assertIsNotNone(w["asof_label"], w["id"])
                    self.assertIsNotNone(w["age_sec"], w["id"])


class TestParsing(unittest.TestCase):
    def test_et_and_iso(self):
        a = portal_model.parse_when("2026-12-11 16:02:41 ET")
        self.assertEqual(a.hour, 16)
        self.assertEqual(a.utcoffset(), timedelta(hours=-5))
        b = portal_model.parse_when("2026-12-14T09:30:00-05:00")
        self.assertEqual(b.hour, 9)
        self.assertIsNone(portal_model.parse_when("not a time"))
        self.assertIsNone(portal_model.parse_when(None))

    def test_hhmm_lands_on_the_session_day(self):
        home = tempfile.mkdtemp()
        try:
            write(os.path.join(home, "portal_live.json"),
                  {"asof": "2026-12-14 10:15:03 ET", "session_date": "2026-12-14",
                   "market": "OPEN"})
            s = portal_model.Snapshot(home, replay=True)
            d = s._at_hhmm("09:43")
            self.assertEqual((d.hour, d.minute, d.day), (9, 43, 14))
        finally:
            shutil.rmtree(home, ignore_errors=True)


class TestNoNetwork(unittest.TestCase):
    def test_the_product_imports_no_client(self):
        banned = ("urllib.request", "urllib.error", "http.client", "requests", "socket.create_connection")
        for name in ("serve.py", "portal_model.py"):
            with open(os.path.join(ROOT, name)) as f:
                src = f.read()
            for token in banned:
                self.assertNotIn(token, src, "%s imports %s" % (name, token))

    def test_page_loads_nothing_external(self):
        # the SVG namespace is a string constant, not a fetch; anything else shaped like a URL
        # would be a load the page must not make
        svg_ns = "http://www.w3.org/2000/svg"
        for asset in ("index.html", "styles.css", "app.js", "charts.js"):
            with open(os.path.join(ROOT, "web", asset)) as f:
                src = f.read().replace(svg_ns, "")
            for token in ("http://", "https://", "@import", "fonts.googleapis"):
                self.assertFalse(token in src, "%s loads %s" % (asset, token))
            if "XMLHttpRequest" in src or "import(" in src:
                self.fail("%s reaches for something other than its own snapshot" % asset)
            if "fetch(" in src:
                self.assertIn('fetch("/api/snapshot"', src, "%s fetches something else" % asset)


class TestTheUnitDeploysBothPaths(unittest.TestCase):
    """A service that starts on a guessed path looks fine and shows one session."""

    def unit(self):
        with open(os.path.join(ROOT, "deploy", "portal.service")) as f:
            return f.read()

    def test_the_unit_sets_both_paths_and_passes_them(self):
        src = self.unit()
        for token in ("Environment=PORTAL_SESSIONS=", "Environment=PORTAL_REPLAY_DIR=",
                      "--strict-paths", "--sessions ${PORTAL_SESSIONS}",
                      "--replay-dir ${PORTAL_REPLAY_DIR}"):
            self.assertIn(token, src)

    def test_strict_paths_refuses_to_start_without_them(self):
        import serve
        with self.assertRaises(SystemExit) as cm:
            serve.main(["--strict-paths", "--check"])
        self.assertIn("refusing to start", str(cm.exception.code))
        self.assertIn("--sessions", str(cm.exception.code))
        self.assertIn("--replay-dir", str(cm.exception.code))

    def test_a_manual_run_is_not_forced_to_be_strict(self):
        import serve
        args = serve.parser().parse_args([])
        self.assertFalse(args.strict_paths)


class TestServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import serve
        cls.home = tempfile.mkdtemp()
        write(os.path.join(cls.home, "portal_live.json"),
              {"asof": "2026-12-11 16:02:41 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        cls.httpd = serve.PortalServer(("127.0.0.1", 0), serve.Handler)
        cls.httpd.portal = {"home": cls.home, "replay": True, "fixture": False,
                            "fixture_home": cls.home, "poll_ms": 5000}
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.home, ignore_errors=True)

    def get(self, path):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r.status, dict(r.getheaders()), body

    def test_snapshot_endpoint(self):
        code, headers, body = self.get("/api/snapshot")
        self.assertEqual(code, 200)
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        snap = json.loads(body)
        self.assertIn("dashboard", snap["screens"])

    def test_index_and_assets(self):
        for path, kind in (("/", "text/html"), ("/app.js", "text/javascript"),
                           ("/styles.css", "text/css"), ("/charts.js", "text/javascript")):
            code, headers, body = self.get(path)
            self.assertEqual(code, 200, path)
            self.assertIn(kind, headers.get("Content-Type", ""), path)
            self.assertTrue(body)

    def test_path_traversal_is_refused(self):
        for path in ("/../../etc/passwd", "/..%2f..%2fetc%2fpasswd", "/web/../serve.py"):
            code, _, _ = self.get(path)
            self.assertIn(code, (403, 404), path)

    def test_unknown_path_is_404(self):
        code, _, _ = self.get("/nope")
        self.assertEqual(code, 404)


class TestFixtureCoversTheRenderer(unittest.TestCase):
    def test_fixture_has_no_gaps(self):
        fixture = os.path.join(ROOT, "fixtures")
        if not os.path.exists(os.path.join(fixture, "portal_live.json")):
            self.skipTest("no fixture")
        snap = portal_model.build(fixture, fixture=True)
        self.assertEqual(snap["banner"]["level"], "fixture")
        gaps = [(g["screen"], g["id"], g["fields"]) for g in snap["gaps"]]
        self.assertEqual(gaps, [], "the fixture should exercise every field the page draws")

    def test_sample_payload_reports_its_own_gaps(self):
        sample = os.path.join(ROOT, "sample", "portal_live.json")
        if not os.path.exists(sample):
            self.skipTest("no sample payload")
        snap = portal_model.build(os.path.dirname(sample), replay=True)
        ids = {g["id"] for g in snap["gaps"]}
        # the fields the Friday payload builder does not publish, which the page must say
        for expected in ("acct.B", "books", "funnel", "stock.candles", "sys.timers",
                         "sys.latency", "sys.fingerprint"):
            self.assertIn(expected, ids)


if __name__ == "__main__":
    unittest.main()


class TestTheBooksCard(Base):
    """The live per-book number: what the engine publishes, and what it does not.

    `books[].realized` is closed-trade P&L, one snapshot per cycle. The card adds the total across
    the eight, names the books that published nothing, states the settle line when the market is
    closed, and keeps its own one-point-per-minute series because the payload has no history.
    """

    def payload(self, asof="2026-12-14 10:15:00 ET", market="OPEN", books=None, fixture=False):
        doc = {"asof": asof, "session_date": asof[:10], "market": market,
               "heartbeat": {"at": asof, "cycle": 3},
               "books": books if books is not None else
               {"V0": {"entries": 3, "exits": 3, "realized": 268.10},
                "V1": {"entries": 2, "exits": 2, "realized": -41.44}}}
        if fixture:
            doc["_fixture"] = True
        write(os.path.join(self.home, "portal_live.json"), doc)
        return doc

    def books(self, **kw):
        snap = self.snap(now=datetime(2026, 12, 14, 10, 16, 0, tzinfo=ET), **kw)
        return self.widgets(snap)["books"]

    def test_the_total_is_the_sum_of_what_was_published(self):
        self.payload()
        w = self.books()
        self.assertAlmostEqual(w["data"]["total"], 226.66, places=2)
        self.assertEqual(w["data"]["published"], 2)

    def test_a_book_that_published_nothing_is_absent_not_zero(self):
        self.payload()
        d = self.books()["data"]
        self.assertIn("V2", d["absent"])
        self.assertIn("V6b", d["absent"])
        self.assertNotIn("V2", [r["book"] for r in d["rows"]])
        self.assertIsNone(next((r["realized"] for r in d["rows"] if r["book"] == "V2"), None))

    def test_a_closed_market_states_the_settle_line(self):
        self.payload(asof="2026-12-14 16:00:00 ET", market="CLOSED")
        settled = self.books()["data"]["settled"]
        self.assertEqual(settled["day"], "2026-12-14")
        self.assertAlmostEqual(settled["total"], 226.66, places=2)
        self.assertEqual(settled["books"], 2)
        self.assertEqual(settled["absent"], 6)

    def test_an_open_market_has_no_settle_line(self):
        self.payload()
        self.assertIsNone(self.books()["data"]["settled"])

    def test_the_series_takes_one_point_per_minute_and_never_rewinds(self):
        self.payload(asof="2026-12-14 10:15:00 ET")
        self.books()
        self.books()                                   # the same minute again
        self.assertEqual(len(self.books()["data"]["series"]), 1)
        self.payload(asof="2026-12-14 10:16:00 ET")
        self.assertEqual(len(self.books()["data"]["series"]), 2)
        self.payload(asof="2026-12-14 10:14:00 ET")     # an older payload
        self.assertEqual(len(self.books()["data"]["series"]), 2)
        self.assertEqual(self.books()["data"]["series_from"], "10:15")

    def test_the_series_can_live_outside_a_read_only_home(self):
        # The shipped unit mounts the session home read-only, so the series needs somewhere else.
        elsewhere = os.path.join(self.tmp if hasattr(self, "tmp") else tempfile.mkdtemp(), "state")
        old = os.environ.get("PORTAL_SERIES_DIR")
        os.environ["PORTAL_SERIES_DIR"] = elsewhere
        try:
            self.payload(asof="2026-12-14 10:15:00 ET")
            self.assertEqual(len(self.books()["data"]["series"]), 1)
            self.assertTrue(os.path.exists(os.path.join(elsewhere, "2026-12-14.json")))
            self.assertFalse(os.path.exists(os.path.join(self.home, portal_model.BOOKS_SERIES_DIR)))
        finally:
            if old is None:
                os.environ.pop("PORTAL_SERIES_DIR", None)
            else:
                os.environ["PORTAL_SERIES_DIR"] = old

    def test_an_unwritable_series_is_said_out_loud(self):
        # A read-only home must not look like "nothing to draw yet".
        blocked = os.path.join(tempfile.mkdtemp(), "ro")
        write(blocked, "not a directory")
        old = os.environ.get("PORTAL_SERIES_DIR")
        os.environ["PORTAL_SERIES_DIR"] = os.path.join(blocked, "series")
        try:
            self.payload(asof="2026-12-14 10:15:00 ET")
            d = self.books()["data"]
            self.assertEqual(d["series"], [])
            self.assertTrue(d["series_error"], "a failed write reported no error")
        finally:
            if old is None:
                os.environ.pop("PORTAL_SERIES_DIR", None)
            else:
                os.environ["PORTAL_SERIES_DIR"] = old

    def test_a_fixture_payload_is_never_recorded(self):
        self.payload(fixture=True)
        self.books(fixture=True)
        self.assertEqual(self.books(fixture=True)["data"]["series"], [])
        self.assertFalse(os.path.exists(os.path.join(self.home, portal_model.BOOKS_SERIES_DIR)))


class TestStopAndTargetFromTheBroker(Base):
    """The levels rest at the broker, not in the payload.

    The engine publishes positions with no bracket level, so the page said "no level pair to draw"
    while four OCO pairs were resting. `broker_orders.py` writes them to a file; these tests pin what
    the portal does with that file, and what it says when the file or the leg is not there.
    """

    def write_payload(self, side="long", qty="146"):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-14 10:12:00 ET", "market": "OPEN", "session_date": "2026-12-14",
               "accounts": {"A": {"equity": 100000.0, "cash": 80000.0, "realized": 0.0,
                                  "positions": [{"symbol": "PEP", "qty": qty, "side": side,
                                                 "avg_entry_price": "136.99",
                                                 "current_price": "137.40"}]}}})

    def positions(self):
        return self.widgets(self.snap(replay=True))["positions"]

    def broker(self, levels):
        write(os.path.join(self.home, portal_model.BOOKS_SERIES_DIR, "broker_orders.json"),
              {"asof": "2026-12-14 10:12:04 ET", "source": "broker",
               "accounts": {"A": {"levels": levels, "open_orders": 2, "error": None}}})

    def test_the_levels_come_from_the_resting_legs(self):
        self.write_payload()
        self.broker({"PEP": {"stop": 135.10, "target": 138.80, "legs": 2,
                             "stop_side": "sell", "target_side": "sell"}})
        w = self.positions()
        row = w["data"]["rows"][0]
        self.assertEqual(row["stop"], 135.10)
        self.assertEqual(row["target"], 138.80)
        self.assertEqual(row["level_source"], "broker")
        self.assertEqual(w["shape"], "ok")
        self.assertEqual(w["data"]["levels_asof"], "2026-12-14 10:12:04 ET")

    def test_a_leg_on_the_wrong_side_is_not_this_positions_exit(self):
        # a short position is closed by a buy; a sell stop would open more of it
        self.write_payload(side="short", qty="-146")
        self.broker({"PEP": {"stop": 135.10, "target": 138.80, "legs": 2,
                             "stop_side": "sell", "target_side": "sell"}})
        w = self.positions()
        row = w["data"]["rows"][0]
        self.assertIsNone(row["stop"])
        self.assertIsNone(row["target"])
        self.assertEqual(w["shape"], "partial")

    def test_no_resting_order_says_which_symbol_and_why(self):
        self.write_payload()
        self.broker({})
        w = self.positions()
        self.assertEqual(w["shape"], "partial")
        why = " ".join(m["why"] or "" for m in w["missing"])
        self.assertIn("PEP", why)
        self.assertIn("no resting stop or target order at the broker", why)

    def test_no_snapshot_names_the_field_and_the_file(self):
        self.write_payload()
        w = self.positions()
        self.assertEqual(w["shape"], "partial")
        self.assertEqual([m["field"] for m in w["missing"]], ["positions[].stop"])
        self.assertIn("no broker snapshot has been written", w["missing"][0]["why"])

    def test_a_failed_account_is_reported_not_hidden(self):
        self.write_payload()
        write(os.path.join(self.home, portal_model.BOOKS_SERIES_DIR, "broker_orders.json"),
              {"asof": "2026-12-14 10:12:04 ET",
               "accounts": {"A": {"levels": {}, "open_orders": None,
                                  "error": "HTTPError: 401 Unauthorized"}}})
        w = self.positions()
        why = " ".join(m["why"] or "" for m in w["missing"])
        self.assertIn("401", why)


class TestTheBooksAreLabelledAsAModel(Base):
    """A realised figure that reads like money is the one thing that card must never be."""

    def test_the_card_carries_the_simulation_label(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-14 10:15:00 ET", "market": "OPEN", "session_date": "2026-12-14",
               "books": {"V0": {"entries": 3, "exits": 3, "realized": -2147.49}}})
        w = self.widgets(self.snap(replay=True))["books"]
        self.assertEqual(w["title"], "The books")
        self.assertIn("SIMULATION", w["sub"])
        self.assertIn("No orders are sent for these books", w["note"])

    def test_a_book_outside_the_eight_is_drawn_but_not_counted(self):
        # the live payload publishes an M book the replay has no counterpart for: nine rows
        eight = {"V0": {"entries": 3, "exits": 3, "realized": 10.0},
                 "V1": {"entries": 2, "exits": 2, "realized": -4.0}}
        eight["M"] = {"entries": 1, "exits": 1, "realized": 999.0}
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-14 10:15:00 ET", "market": "OPEN", "session_date": "2026-12-14",
               "books": eight})
        w = self.widgets(self.snap(replay=True))["books"]
        d = w["data"]
        self.assertEqual([r["book"] for r in d["others"]], ["M"])
        self.assertEqual(d["eight"], 8)
        self.assertEqual(len(d["rows"]) + len(d["absent"]) + len(d["others"]), d["rows_drawn"])
        self.assertEqual(d["rows_drawn"], 9)          # two published of the eight, six absent, M
        self.assertEqual(d["total"], 6.0)             # M is not in the total
        self.assertNotIn("eight", w["title"].lower())

    def test_no_count_is_hardcoded_in_the_page(self):
        # the defect: nine rows drawn under a title and a total that both said eight
        with open(os.path.join(ROOT, "web", "app.js")) as f:
            app = f.read()
        self.assertNotIn("of 8 books", app)
        self.assertNotIn("The eight books", app)


class TestAReadErrorNeverWipesTheSeries(Base):
    """The day's running line is the only history the portal keeps.

    On 2026-12-14 the file held 15 points at 18:02 EET and 2 at 18:34 through one process with no
    restarts: a read error fell back to an empty list and the next write replaced the day with the
    one point in hand. A read that fails must leave the file exactly as it was and say so.
    """

    def setUp(self):
        Base.setUp(self)
        self.dir = os.path.join(self.home, portal_model.BOOKS_SERIES_DIR)
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, "2026-12-14.json")

    def write_series(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def payload(self, at="10:15:00"):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-14 %s ET" % at, "market": "OPEN", "session_date": "2026-12-14",
               "books": {"V0": {"entries": 3, "exits": 3, "realized": 268.10}}})
        snap = self.snap(now=datetime(2026, 12, 14, 10, 16, 0, tzinfo=ET))
        return self.widgets(snap)["books"]

    def test_a_corrupt_file_is_left_byte_for_byte(self):
        corrupt = '{"day": "2026-12-14", "points": [{"t": "09:31", "total": 1.0}'
        self.write_series(corrupt)
        w = self.payload()
        with open(self.path) as f:
            self.assertEqual(f.read(), corrupt, "a read error rewrote the file")
        self.assertEqual(w["data"]["series"], [])
        self.assertIn("could not read", w["data"]["series_error"] or "")

    def test_a_file_without_a_points_list_is_left_alone(self):
        odd = '{"day": "2026-12-14", "points": "fifteen"}'
        self.write_series(odd)
        w = self.payload()
        with open(self.path) as f:
            self.assertEqual(f.read(), odd)
        self.assertIn("could not read", w["data"]["series_error"] or "")

    def test_the_read_error_is_logged(self):
        self.write_series("{not json")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.payload()
        self.assertIn("cannot read the books series", buf.getvalue())
        self.assertIn(self.path, buf.getvalue())

    def test_a_readable_file_still_gains_its_point(self):
        self.write_series(json.dumps({"day": "2026-12-14",
                                      "points": [{"t": "09:31", "books": {}, "total": 4.77}]}))
        w = self.payload()
        self.assertIsNone(w["data"]["series_error"])
        self.assertEqual([p["t"] for p in w["data"]["series"]], ["09:31", "10:15"])


class TestTheLineAndTheTotalCountTheSameBooks(Base):
    """A running line that added a book the total row leaves out would disagree with it, and the
    reader would have no way to tell which number was the mistake."""

    def test_a_book_outside_the_eight_is_not_added_to_the_line(self):
        write(os.path.join(self.home, "portal_live.json"),
              {"asof": "2026-12-14 10:15:00 ET", "market": "OPEN", "session_date": "2026-12-14",
               "books": {"V0": {"entries": 1, "exits": 1, "realized": 10.0},
                         "M": {"entries": 1, "exits": 1, "realized": 999.0}}})
        w = self.widgets(self.snap(now=datetime(2026, 12, 14, 10, 16, 0, tzinfo=ET)))["books"]
        self.assertEqual(w["data"]["total"], 10.0)
        self.assertEqual(w["data"]["series"][0]["total"], 10.0)
        with open(os.path.join(self.home, portal_model.BOOKS_SERIES_DIR, "2026-12-14.json")) as f:
            point = json.load(f)["points"][0]
        self.assertNotIn("M", point["books"])
        self.assertEqual(point["total"], 10.0)
