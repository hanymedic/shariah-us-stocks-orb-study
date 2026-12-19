"""Tests for the performance view. Standard library only.

The rules they defend are the ones that make the numbers trustworthy: a missing day is not a zero,
a missing book is named, a synthetic run is marked, a range is the same range for every row, and a
ranking never claims an order the band does not support.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import performance  # noqa: E402

SCHEMA = performance.INDEX_SCHEMA


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


DEFAULT_HOLDOUT = {"start": "2099-01-01", "rules_final": False,
                   "sealed_at": "2026-12-12T02:00:00Z", "rules_sha256": "aaaa1111bbbb2222"}


def index(days, books=None, start=100000.0, data_source="sip", synthetic=False,
          holdout=None, seal="auto"):
    """A valid real index, with both copies of the holdout seal agreeing.

    The boundary sits far in the future by default so a test about totals is not a test about the
    guard; a test about the guard passes its own. `holdout={}` writes no boundary at all;
    `seal={...}` or `seal=None` lets a test break one of the two copies on purpose.
    """
    h = dict(DEFAULT_HOLDOUT if holdout is None else holdout)
    doc = {
        "schema": SCHEMA,
        "generated_at": "2026-12-12T02:00:00-05:00",
        "data_source": data_source,
        "synthetic": synthetic,
        "start_equity": start,
        "books": books or [{"id": "V0", "label": "V0", "kind": "book"},
                           {"id": "V1", "label": "V1", "kind": "book"}],
        "days": days,
    }
    if h:
        doc["holdout"] = h
    if seal == "auto":
        if h:
            doc["meta"] = {"seal": {"holdout_start": h.get("start"),
                                    "holdout_end": h.get("end"),
                                    "rules_sha256": h.get("rules_sha256"),
                                    "recorded_at": h.get("sealed_at")}}
    elif seal is not None:
        doc["meta"] = {"seal": seal}
    return doc


def widgets(payload):
    return {w["id"]: w for w in payload["screens"]["performance"]}


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="perf-test-")
        self.sessions = os.path.join(self.home, "sessions")
        self.replay = os.path.join(self.home, "replay")
        os.makedirs(self.sessions)
        os.makedirs(self.replay)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def build(self, source="replay", **kw):
        return performance.build_performance(self.home, sessions=self.sessions,
                                             replay_dir=self.replay, source=source, **kw)


class TestEmpty(Base):
    def test_no_source_says_so_in_words(self):
        p = self.build("live")
        w = widgets(p)
        self.assertEqual(p["range"]["sessions"], 0)
        self.assertFalse(p["source"]["present"])
        self.assertIn("portal_live.json", p["source"]["error"])
        self.assertEqual(w["perf.compare"]["shape"], "missing")
        self.assertIn("No sessions in this range", w["perf.compare"]["note"])
        self.assertEqual(w["perf.compare"]["data"], {})

    def test_missing_index_names_the_file_and_the_schema(self):
        p = self.build("replay")
        self.assertFalse(p["source"]["present"])
        self.assertIn("index.json", p["source"]["error"])
        self.assertIn("index.json", p["source"]["path"])
        self.assertEqual(widgets(p)["perf.compare"]["shape"], "missing")

    def test_wrong_schema_is_refused_not_half_read(self):
        write(os.path.join(self.replay, "index.json"),
              {"schema": "something-else/2", "days": [{"day": "2025-01-02", "books": {}}]})
        p = self.build("replay")
        self.assertFalse(p["source"]["present"])
        self.assertIn("something-else/2", p["source"]["error"])
        self.assertEqual(p["range"]["sessions"], 0)

    def test_a_day_with_no_book_row_is_not_a_zero(self):
        write(os.path.join(self.replay, "index.json"),
              index([{"day": "2025-01-02", "books": {"V0": {"pnl": 10.0, "trades": 1}}}]))
        p = self.build("replay")
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertEqual(rows["V0"]["pnl"], 10.0)
        self.assertIsNone(rows["V1"]["pnl"])       # declared, never run: missing, not 0
        self.assertEqual(rows["V1"]["days_present"], 0)


class TestRangeAndTotals(Base):
    def payload(self):
        days = []
        for day, v0, v1 in (("2025-01-02", 100.0, 50.0), ("2025-01-03", -300.0, -20.0),
                            ("2025-01-06", 50.0, 30.0)):
            days.append({"day": day, "books": {
                "V0": {"pnl": v0, "trades": 2, "wins": 1, "r": 0.5, "risk_sum": 500.0},
                "V1": {"pnl": v1, "trades": 1, "wins": 1, "r": 0.2, "risk_sum": 250.0}}})
        return index(days)

    def test_totals_percent_and_curve(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay")
        row = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}["V0"]
        self.assertAlmostEqual(row["pnl"], -150.0)
        self.assertAlmostEqual(row["pct"], -0.15, places=3)
        self.assertEqual(row["trades"], 6)
        self.assertAlmostEqual(row["win_rate_pct"], 50.0, places=1)
        self.assertAlmostEqual(row["r_total"], 1.5)
        self.assertAlmostEqual(row["risk_mean"], 250.0)

    def test_worst_drawdown_is_peak_to_trough(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay")
        row = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}["V0"]
        self.assertAlmostEqual(row["worst_dd"], -300.0)   # 100 up, then 300 down from that peak
        self.assertEqual(row["dd_peak"], "2025-01-02")
        self.assertEqual(row["dd_trough"], "2025-01-03")

    def test_a_range_is_the_same_range_for_every_row(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay", date_from="2025-01-03", date_to="2025-01-06")
        self.assertEqual(p["range"]["sessions"], 2)
        for row in widgets(p)["perf.compare"]["data"]["rows"]:
            self.assertEqual(row["days_in_range"], 2)
            self.assertEqual(row["days_present"], 2)

    def test_a_book_missing_a_session_is_marked_not_zeroed(self):
        """The only test behind the "not run, not zero" disclosure on the page.

        The shipped fixture carries every book on every session now (the replay seeds an idle row),
        so this case no longer occurs there. Keep this test: a live source can still lack a book on
        a day, and the page must count the session rather than fill it with zero.
        """
        doc = self.payload()
        del doc["days"][1]["books"]["V1"]
        write(os.path.join(self.replay, "index.json"), doc)
        p = self.build("replay", subject="V1")
        w = widgets(p)
        row = {r["id"]: r for r in w["perf.compare"]["data"]["rows"]}["V1"]
        self.assertEqual(row["days_present"], 2)
        self.assertEqual(row["days_in_range"], 3)
        self.assertAlmostEqual(row["pnl"], 80.0)          # only the two it ran
        days = w["perf.days"]["data"]["rows"]
        missing = [d for d in days if d["day"] == "2025-01-03"]
        self.assertFalse(missing[0]["present"])

    def test_per_day_rows_carry_the_running_total(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay", subject="V0")
        rows = widgets(p)["perf.days"]["data"]["rows"]
        self.assertEqual([r["cum"] for r in rows], [100.0, -200.0, -150.0])


class TestOneSessionHasNoDrawdown(Base):
    """A drawdown needs two points. One session has none, whether it made or lost money.

    The guard used to be `if worst else (0.0 if len(curve) > 1 else None)`, so a single losing
    session printed its loss as a drawdown while a single winning session printed a dash: one rule
    applied to one population and not the other.
    """

    def payload(self):
        return index([{"day": "2026-12-14", "books": {
            "V0": {"pnl": -120.0, "trades": 1},
            "V1": {"pnl": 240.0, "trades": 1}}}])

    def test_a_loss_and_a_gain_on_one_session_both_report_no_drawdown(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay")
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertIsNone(rows["V0"]["worst_dd"], "a one-session loss was reported as a drawdown")
        self.assertIsNone(rows["V1"]["worst_dd"])
        self.assertIsNone(rows["V0"]["dd_peak"])
        self.assertIsNone(rows["V0"]["dd_trough"])

    def test_two_sessions_do_report_one(self):
        doc = index([{"day": "2026-12-14", "books": {"V0": {"pnl": 60.0, "trades": 1}}},
                     {"day": "2026-12-15", "books": {"V0": {"pnl": -120.0, "trades": 1}}}],
                    books=[{"id": "V0", "label": "V0", "kind": "book"}])
        write(os.path.join(self.replay, "index.json"), doc)
        rows = {r["id"]: r for r in widgets(self.build("replay"))["perf.compare"]["data"]["rows"]}
        self.assertAlmostEqual(rows["V0"]["worst_dd"], -120.0)
        self.assertEqual(rows["V0"]["dd_peak"], "2026-12-14")
        self.assertEqual(rows["V0"]["dd_trough"], "2026-12-15")

    def test_the_scrubbed_prefix_of_one_session_has_none_either(self):
        doc = self.payload()
        doc["days"].append({"day": "2026-12-15", "books": {
            "V0": {"pnl": 60.0, "trades": 1}, "V1": {"pnl": 10.0, "trades": 1}}})
        write(os.path.join(self.replay, "index.json"), doc)
        a = self.build("replay", upto="2026-12-14")["asof"]
        for row in a["rows"]:
            self.assertIsNone(row["dd"], row["id"])


class TestTheLedeNeverPrintsAPlaceholder(unittest.TestCase):
    """The page's first sentence, run for real under node, because a total without a percentage
    used to render "(null)"."""

    def test_the_sentence_omits_a_missing_percentage(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed here")
        script = os.path.join(HERE, "lede_check.js")
        r = subprocess.run([node, script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))


class TestTheRunningTotalSparkline(unittest.TestCase):
    """The books card's running total, run for real under node: the x axis follows the clock so a
    four-hour close does not draw as one more equal step with a vertical spike at the edge."""

    def test_the_sparkline_follows_the_clock_and_labels_the_last_value(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed here")
        script = os.path.join(HERE, "spark_check.js")
        r = subprocess.run([node, script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, (r.stdout or "") + (r.stderr or ""))


class TestBandAndRanking(Base):
    def test_band_and_t_are_computed_from_the_daily_spread(self):
        days = [{"day": "2025-01-0%d" % (i + 2), "books": {"V0": {"pnl": p, "trades": 1}}}
                for i, p in enumerate([100.0, 100.0, 100.0, 100.0])]
        write(os.path.join(self.replay, "index.json"), index(days))
        p = self.build("replay")
        row = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}["V0"]
        self.assertEqual(row["se_day"], 0.0)
        self.assertIsNone(row["t_stat"])       # no spread, no t: not a zero and not infinity
        self.assertEqual(row["band"], 0.0)

    def test_rows_whose_bands_overlap_are_tied(self):
        # V0 and V1 differ by $10 with $200 of noise: the band cannot separate them
        days = [{"day": "2025-01-0%d" % (i + 2),
                 "books": {"V0": {"pnl": 100.0 + (50.0 if i % 2 else -50.0), "trades": 1},
                           "V1": {"pnl": 110.0 + (50.0 if i % 2 else -50.0), "trades": 1}}}
                for i in range(4)]
        write(os.path.join(self.replay, "index.json"), index(days))
        p = self.build("replay")
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertTrue(rows["V0"]["tied"])
        self.assertTrue(rows["V1"]["tied"])
        self.assertEqual(rows["V0"]["rank"], rows["V1"]["rank"])

    def test_a_clear_difference_is_ranked(self):
        days = [{"day": "2025-01-0%d" % (i + 2),
                 "books": {"V0": {"pnl": 100.0 + (5.0 if i % 2 else -5.0), "trades": 1},
                           "V1": {"pnl": 10.0 + (5.0 if i % 2 else -5.0), "trades": 1}}}
                for i in range(6)]
        write(os.path.join(self.replay, "index.json"), index(days))
        p = self.build("replay")
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertFalse(rows["V0"]["tied"])
        self.assertEqual(rows["V0"]["rank"], 1)
        self.assertLess(rows["V0"]["rank"], rows["V1"]["rank"])
        self.assertEqual(rows["V1"]["rank"], 2)


class TestSynthetic(Base):
    def test_a_non_sip_source_is_marked_synthetic(self):
        write(os.path.join(self.replay, "index.json"),
              index([{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1}}}],
                    data_source="synthetic"))
        p = self.build("replay")
        self.assertTrue(p["source"]["synthetic"])
        self.assertEqual(p["source"]["data_source"], "synthetic")

    def test_a_sip_source_is_not_marked_synthetic(self):
        write(os.path.join(self.replay, "index.json"),
              index([{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1}}}]))
        p = self.build("replay")
        self.assertFalse(p["source"]["synthetic"])


class TestLiveSessions(Base):
    def session(self, day, payload):
        write(os.path.join(self.sessions, day, "portal_live.json"), payload)

    def test_two_sessions_add_up_and_percent_uses_the_prior_close(self):
        self.session("2026-12-14", {"asof": "2026-12-14 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100500.0, "cash": 100500.0, "positions": [],
                                    "costs": {"net_realized": 500.0}, "trades": 2,
                                    "books": {"V0": {"entries": 2, "exits": 2, "realized": 480.0}}})
        self.session("2026-12-15", {"asof": "2026-12-15 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100900.0, "cash": 100900.0, "positions": [],
                                    "costs": {"net_realized": 400.0}, "trades": 3,
                                    "books": {"V0": {"entries": 3, "exits": 3, "realized": 410.0}}})
        p = self.build("live", date_from="2026-12-15", date_to="2026-12-15")
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertAlmostEqual(rows["ACCOUNT"]["pnl"], 400.0)
        # the base is the equity at the close of the session before the range: published, not assumed
        self.assertAlmostEqual(rows["ACCOUNT"]["pct"], 400.0 / 100500.0 * 100.0, places=3)
        self.assertAlmostEqual(rows["V0"]["pnl"], 410.0)

    def test_the_first_session_has_no_percent_without_a_published_start(self):
        self.session("2026-12-14", {"asof": "2026-12-14 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100500.0, "cash": 100500.0, "positions": [],
                                    "costs": {"net_realized": 500.0}, "trades": 2})
        p = self.build("live")
        row = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}["ACCOUNT"]
        self.assertIsNone(row["pct"])
        self.assertIn("start_equity", [m["field"] for m in widgets(p)["perf.compare"]["missing"]])

    def test_a_start_equity_in_the_payload_is_used(self):
        self.session("2026-12-14", {"asof": "2026-12-14 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100500.0, "cash": 100500.0, "positions": [],
                                    "start_equity": 100000.0,
                                    "costs": {"net_realized": 500.0}, "trades": 2})
        p = self.build("live")
        row = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}["ACCOUNT"]
        self.assertAlmostEqual(row["pct"], 0.5, places=3)

    def test_the_gap_needs_both_sides(self):
        self.session("2026-12-14", {"asof": "2026-12-14 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100500.0, "positions": [],
                                    "costs": {"net_realized": 500.0},
                                    "books": {"V0": {"realized": 460.0, "entries": 2, "exits": 2}}})
        p = self.build("live")
        gap = widgets(p)["perf.gap"]
        self.assertEqual(gap["shape"], "ok")
        self.assertAlmostEqual(gap["data"]["gap_total"], 40.0)

    def test_a_missing_v0_says_the_gap_is_missing(self):
        self.session("2026-12-14", {"asof": "2026-12-14 16:00:00 ET", "market": "CLOSED",
                                    "equity": 100500.0, "positions": [],
                                    "costs": {"net_realized": 500.0}})
        p = self.build("live")
        gap = widgets(p)["perf.gap"]
        self.assertEqual(gap["shape"], "missing")
        self.assertIn("books.V0", [m["field"] for m in gap["missing"]])


class TestNearMissAndQuality(Base):
    def test_near_misses_are_summed_over_the_range(self):
        days = [{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1}},
                 "near_miss": {"six_of_seven": 3, "by_condition": {"c4": 2},
                               "top": [{"symbol": "AAPL", "rank": 4, "failed": ["c4"]}]}},
                {"day": "2025-01-03", "books": {"V0": {"pnl": 1.0, "trades": 1}},
                 "near_miss": {"six_of_seven": 2, "by_condition": {"c4": 1, "c6": 1},
                               "top": [{"symbol": "MSFT", "rank": 2, "failed": ["c6"]}]}}]
        write(os.path.join(self.replay, "index.json"), index(days))
        p = self.build("replay")
        nm = widgets(p)["perf.nearmiss"]["data"]
        self.assertEqual(nm["six_of_seven"], 5)
        self.assertEqual(nm["by_condition"]["c4"], 3)
        self.assertEqual(nm["top"][0]["symbol"], "MSFT")   # biggest by rank
        self.assertEqual(nm["days_with"], 2)

    def test_no_near_miss_records_is_missing_not_zero(self):
        write(os.path.join(self.replay, "index.json"),
              index([{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1}}}]))
        p = self.build("replay")
        nm = widgets(p)["perf.nearmiss"]
        self.assertEqual(nm["shape"], "missing")
        self.assertIn("near_miss", nm["missing"][0]["field"])

    def test_a_bad_data_session_is_marked_and_a_silent_one_is_unknown(self):
        days = [{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1}},
                 "quality": {"p95_ms": 400.0, "warn_ms": 250.0, "minutes_untrusted": 3,
                             "feed": "sip", "chain_ok": True}},
                {"day": "2025-01-03", "books": {"V0": {"pnl": 1.0, "trades": 1}}}]
        write(os.path.join(self.replay, "index.json"), index(days))
        p = self.build("replay")
        q = widgets(p)["perf.quality"]["data"]
        self.assertEqual(q["rows"][0]["state"], "bad")
        self.assertEqual(q["rows"][1]["state"], "unknown")
        self.assertEqual(q["bad"], 1)
        self.assertEqual(q["unknown"], 1)
        days_rows = widgets(p)["perf.days"]["data"]["rows"]
        self.assertEqual(days_rows[0]["quality"], "bad")


class TestAsOfIsTheSameArithmetic(Base):
    """The scrub asks the server; the server must answer with the range's own numbers.

    The page keeps no second copy of the total, the band or the rank. This pins the prefix answer
    to a range that ends on the same day, so "as of 2025-01-03" and "the range to 2025-01-03" can
    never say two different things.
    """

    def payload(self):
        days = []
        vals = (("2025-01-02", 100.0, 50.0), ("2025-01-03", -300.0, -20.0),
                ("2025-01-06", 50.0, 30.0), ("2025-01-07", 220.0, 140.0))
        for day, v0, v1 in vals:
            days.append({"day": day, "books": {
                "V0": {"pnl": v0, "trades": 2, "wins": 1, "r": 0.5, "risk_sum": 500.0},
                "V1": {"pnl": v1, "trades": 1, "wins": 1, "r": 0.2, "risk_sum": 250.0}}})
        return index(days)

    def test_the_prefix_answer_equals_a_range_ending_there(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        for day in ("2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"):
            asof = self.build("replay", upto=day)["asof"]
            ranged = self.build("replay", date_to=day)
            rows = {r["id"]: r for r in widgets(ranged)["perf.compare"]["data"]["rows"]}
            self.assertEqual(asof["day"], day)
            for row in asof["rows"]:
                ref = rows[row["id"]]
                for mine, theirs in (("pnl", "pnl"), ("band", "band"), ("pct", "pct"),
                                     ("t", "t_stat"), ("trades", "trades"),
                                     ("r", "r_total"), ("dd", "worst_dd"),
                                     ("rank", "rank"), ("sessions", "days_present")):
                    self.assertEqual(row[mine], ref[theirs],
                                     "%s %s on %s" % (row["id"], mine, day))

    def test_a_scrub_past_the_end_is_the_whole_range(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay", upto="2030-01-01")
        self.assertTrue(p["asof"]["whole_range"])
        self.assertEqual(p["asof"]["day"], "2025-01-07")
        self.assertEqual(p["asof"]["sessions"], p["range"]["sessions"])

    def test_without_upto_the_asof_block_is_the_range(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay")
        self.assertIsNotNone(p["asof"])
        self.assertTrue(p["asof"]["whole_range"])
        rows = {r["id"]: r for r in p["asof"]["rows"]}
        self.assertAlmostEqual(rows["V0"]["pnl"], 70.0)

    def test_a_scrub_before_the_first_session_has_no_rows(self):
        write(os.path.join(self.replay, "index.json"), self.payload())
        p = self.build("replay", upto="2024-01-01")
        self.assertEqual(p["asof"]["rows"], [])
        self.assertIsNone(p["asof"]["day"])


class TestTheHoldoutBoundary(Base):
    """A holdout that has been looked at is not a holdout.

    The boundary comes from the seal inside the index and from nowhere else: there is no flag on
    the server that can move it, and no argument the page can pass that widens it.
    """

    DAYS = ("2025-11-26", "2025-11-27", "2025-11-28", "2025-12-01", "2025-12-02")

    def payload(self, rules_final=False, start="2025-12-01", holdout=None, seal="auto"):
        days = [{"day": d, "books": {"V0": {"pnl": 10.0, "trades": 1, "r": 0.1,
                                            "risk_sum": 100.0, "wins": 1},
                                     "V1": {"pnl": 5.0, "trades": 1, "r": 0.05,
                                            "risk_sum": 100.0, "wins": 1}}}
                for d in self.DAYS]
        return index(days, holdout=holdout if holdout is not None
                     else {"start": start, "rules_final": rules_final,
                           "sealed_at": "2026-12-12T02:00:00Z",
                           "rules_sha256": "abcdef0123456789"}, seal=seal)

    def write(self, **kw):
        write(os.path.join(self.replay, "index.json"), self.payload(**kw))

    def test_an_unsealed_boundary_caps_the_range_and_the_available_end(self):
        self.write(rules_final=False)
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-11-28")
        self.assertEqual(p["range"]["available_to"], "2025-11-28")
        self.assertEqual(p["all_days"][-1], "2025-11-28")
        self.assertNotIn("2025-12-01", p["all_days"])

    def test_a_range_that_reaches_past_the_boundary_is_refused_with_a_reason(self):
        self.write(rules_final=False)
        p = self.build("replay", date_to="2025-12-02")
        self.assertIn("refused", p)
        why = p["refused"]["why"]
        self.assertIn("2025-12-01", why)          # the boundary
        self.assertIn("2025-11-28", why)          # the last session it will draw
        self.assertIn("2026-12-12", why)          # when the seal was recorded
        self.assertIn("abcdef012345", why)        # which rules the seal covers
        self.assertEqual(p["screens"]["performance"], [])   # nothing drawn at all
        self.assertEqual(p["asof"]["rows"], [])

    def test_a_scrub_past_the_boundary_is_refused_too(self):
        self.write(rules_final=False)
        p = self.build("replay", upto="2025-12-01")
        self.assertIn("refused", p)

    def test_a_range_ending_before_the_boundary_renders_normally(self):
        self.write(rules_final=False)
        p = self.build("replay", date_from="2025-11-26", date_to="2025-11-27")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["sessions"], 2)
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertAlmostEqual(rows["V0"]["pnl"], 20.0)

    def test_a_final_seal_draws_the_holdout_and_says_so(self):
        self.write(rules_final=True)
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-12-02")
        self.assertTrue(p["source"]["holdout"]["rules_final"])

    def test_the_live_source_honours_the_same_seal(self):
        # today can be inside the holdout window, so the live page reads the boundary from the
        # replay's index and stops at it
        self.write(rules_final=False)
        for day in self.DAYS:
            d = os.path.join(self.sessions, day)
            os.makedirs(d)
            write(os.path.join(d, "portal_live.json"),
                  {"asof": "%s 16:00:00 ET" % day, "market": "CLOSED",
                   "equity": 100000.0, "cash": 100000.0,
                   "books": {"V0": {"realized": 10.0, "entries": 1, "exits": 1}}})
        p = self.build("live")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-11-28")
        refused = self.build("live", date_to="2025-12-02")
        self.assertIn("refused", refused)
        self.assertIn("2025-12-01", refused["refused"]["why"])

    # ---------------------------------------------------------------- the window
    # The holdout is a window, not everything after a date. Live sessions after it are the
    # forward test, and a page that refused them would go dark on the live book's first day.

    WINDOW_DAYS = ("2025-11-26", "2025-11-27", "2025-11-28", "2025-12-01", "2025-12-02",
                   "2025-12-05")

    def window_payload(self, end="2025-12-01", rules_final=False, seal="auto"):
        days = [{"day": d, "books": {"V0": {"pnl": 10.0, "trades": 1, "r": 0.1,
                                            "risk_sum": 100.0, "wins": 1}}}
                for d in self.WINDOW_DAYS]
        return index(days, holdout={"start": "2025-11-28", "end": end,
                                    "rules_final": rules_final,
                                    "sealed_at": "2026-12-12T02:00:00Z",
                                    "rules_sha256": "abcdef0123456789"}, seal=seal)

    def live_sessions(self, days):
        for day in days:
            d = os.path.join(self.sessions, day)
            os.makedirs(d, exist_ok=True)
            write(os.path.join(d, "portal_live.json"),
                  {"asof": "%s 16:00:00 ET" % day, "market": "CLOSED",
                   "equity": 100000.0, "cash": 100000.0,
                   "books": {"V0": {"realized": 10.0, "entries": 1, "exits": 1}}})

    def test_a_session_after_the_window_draws(self):
        # 14 December is after a December holdout, and the live page has to draw it
        self.write_window = write(os.path.join(self.replay, "index.json"), self.window_payload())
        self.live_sessions(self.WINDOW_DAYS)
        p = self.build("live")
        self.assertNotIn("refused", p)
        self.assertIn("2025-12-05", p["all_days"])
        self.assertNotIn("2025-11-28", p["all_days"])     # inside the window: withheld
        self.assertNotIn("2025-12-01", p["all_days"])
        self.assertEqual(p["range"]["to"], "2025-12-05")
        self.assertEqual(p["source"]["holdout"]["end"], "2025-12-01")
        # a range wholly after the window is the forward test and draws
        after = self.build("live", date_from="2025-12-02", date_to="2025-12-05")
        self.assertNotIn("refused", after)
        self.assertEqual(after["range"]["sessions"], 2)      # 12-02 and 12-05, not the window

    def test_a_range_that_spans_the_window_is_refused(self):
        write(os.path.join(self.replay, "index.json"), self.window_payload())
        p = self.build("replay", date_from="2025-11-26", date_to="2025-11-28")
        self.assertIn("refused", p)
        why = p["refused"]["why"]
        self.assertIn("2025-11-28", why)
        self.assertIn("2025-12-01", why)          # where the window ends
        self.assertIn("2025-11-27", why)          # the last session it will draw
        self.assertEqual(p["screens"]["performance"], [])

    def test_a_range_wholly_inside_the_window_is_refused(self):
        write(os.path.join(self.replay, "index.json"), self.window_payload())
        p = self.build("replay", date_from="2025-11-28", date_to="2025-12-01")
        self.assertIn("refused", p)
        self.assertEqual(p["refused"]["code"], "inside")
        self.assertIn("sits entirely inside", p["refused"]["why"])

    def test_a_range_wholly_before_the_window_draws(self):
        write(os.path.join(self.replay, "index.json"), self.window_payload())
        p = self.build("replay", date_from="2025-11-26", date_to="2025-11-27")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["sessions"], 2)
        rows = {r["id"]: r for r in widgets(p)["perf.compare"]["data"]["rows"]}
        self.assertAlmostEqual(rows["V0"]["pnl"], 20.0)

    def test_a_seal_with_no_end_withholds_everything_after_the_start(self):
        write(os.path.join(self.replay, "index.json"), self.window_payload(end=None))
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-11-27")
        self.assertNotIn("2025-12-05", p["all_days"])
        self.assertIsNone(p["source"]["holdout"]["end"])
        self.assertTrue(p["source"]["holdout"]["open_ended"])
        self.assertIn("no end recorded", self.build("replay", date_to="2025-12-05")["refused"]["why"])

    def test_the_copies_must_agree_on_where_the_window_ends(self):
        doc = self.window_payload()
        doc["meta"]["seal"]["holdout_end"] = "2025-12-02"
        write(os.path.join(self.replay, "index.json"), doc)
        p = self.build("replay")
        self.assertIn("refused", p)
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("where it ends", p["refused"]["why"])

    def test_a_live_source_with_no_index_has_no_seal_to_honour(self):
        d = os.path.join(self.sessions, "2025-12-01")
        os.makedirs(d)
        write(os.path.join(d, "portal_live.json"),
              {"asof": "2025-12-01 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        p = self.build("live")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-12-01")

    def test_a_real_index_with_no_boundary_draws_nothing(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}], holdout={}))
        p = self.build("replay")
        self.assertIn("refused", p)
        self.assertIn("holdout.start", p["refused"]["why"])

    def test_a_synthetic_index_is_not_gated(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}],
            data_source="synthetic", synthetic=True, holdout={}))
        p = self.build("replay")
        self.assertNotIn("refused", p)

    def test_every_session_inside_the_holdout_says_so(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-12-01", "books": {"V0": {"pnl": 1.0, "trades": 1}}},
             {"day": "2025-12-02", "books": {"V0": {"pnl": 2.0, "trades": 1}}}],
            holdout={"start": "2025-11-01", "rules_final": False}))
        p = self.build("replay")
        self.assertIn("refused", p)
        self.assertEqual(p["refused"]["code"], "all-inside")
        self.assertIn("on or after the holdout boundary", p["refused"]["why"])

    def test_the_top_level_holdout_alone_is_the_index_holdout(self):
        """Audit 2ba8799 row 1, 16 December 2026: one schema. `index.py` writes `holdout` at the
        top level, as docs/RULE-holdout.md says; an index written before it also wrote `meta.seal`
        carries that one copy only, and the page reads it rather than refusing a file the replay
        wrote exactly as documented."""
        write(os.path.join(self.replay, "index.json"), self.payload(seal=None))
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["source"]["holdout"]["start"], "2025-12-01")
        self.assertEqual(p["range"]["to"], "2025-11-28")      # the boundary still caps the range
        self.assertNotIn("2025-12-01", p["all_days"])

    def test_the_top_level_holdout_alone_is_still_checked_against_the_seal_file(self):
        write(os.path.join(self.replay, "index.json"), self.payload(seal=None))
        self.seal(start="2025-12-15")
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("2025-12-15", p["refused"]["why"])

    def test_a_seal_without_the_top_level_copy_is_refused(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}],
            holdout={}, seal={"holdout_start": "2025-12-01", "rules_sha256": "ffff"}))
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("holdout", p["refused"]["why"])

    def test_two_copies_that_disagree_on_the_boundary_are_refused(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}],
            holdout={"start": "2025-12-01", "rules_final": False},
            seal={"holdout_start": "2025-12-15", "rules_sha256": "aaaa1111bbbb2222"}))
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("2025-12-15", p["refused"]["why"])
        self.assertIn("2025-12-01", p["refused"]["why"])

    def test_two_copies_that_disagree_on_the_rules_are_refused(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}],
            holdout={"start": "2025-12-01", "rules_final": False, "rules_sha256": "aaaa"},
            seal={"holdout_start": "2025-12-01", "rules_sha256": "bbbb"}))
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("rules_sha256", p["refused"]["why"])

    def test_a_conflict_refuses_the_live_source_too(self):
        write(os.path.join(self.replay, "index.json"), self.payload(
            seal={"holdout_start": "2025-12-15", "rules_sha256": "abcdef0123456789"}))
        d = os.path.join(self.sessions, "2025-11-26")
        os.makedirs(d)
        write(os.path.join(d, "portal_live.json"),
              {"asof": "2025-11-26 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        p = self.build("live")
        self.assertEqual(p["refused"]["code"], "conflict")

    def seal(self, start="2025-12-01", sha="abcdef0123456789", unsealed=False, unseals=None):
        write(os.path.join(self.replay, "HOLDOUT-SEAL.json"),
              {"rules_path": "/srv/paper/rules-frozen.json", "rules_sha256": sha,
               "holdout_start": start, "recorded_at": "2026-12-12T02:00:00Z",
               "development_days": 1020, "unsealed": unsealed, "unseals": unseals or []})

    # ---------------------------------------------------------------- what was compared
    # "The rules are unchanged" is a claim about a comparison. The page may only make it when the
    # index published the hash of the rules the run used and it matched the sealed one.

    def test_compared_is_true_only_when_the_run_published_its_own_hash(self):
        self.write(rules_final=False)
        self.seal()
        p = self.build("replay")
        self.assertTrue(p["source"]["holdout"]["compared"])

    def test_an_index_without_its_own_hash_compares_nothing(self):
        doc = self.payload(rules_final=False)
        doc["holdout"].pop("rules_sha256", None)
        doc["meta"]["seal"].pop("rules_sha256", None)
        write(os.path.join(self.replay, "index.json"), doc)
        self.seal(sha="abcdef0123456789")
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertFalse(p["source"]["holdout"]["compared"])

    def test_the_live_source_with_only_a_seal_file_compares_nothing(self):
        self.seal(unsealed=True,
                  unseals=[{"at": "2026-12-12T03:00:00Z", "reason": "rules frozen"}])
        d = os.path.join(self.sessions, "2025-12-01")
        os.makedirs(d)
        write(os.path.join(d, "portal_live.json"),
              {"asof": "2025-12-01 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        p = self.build("live")
        ho = p["source"]["holdout"]
        self.assertTrue(ho["unsealed"])
        self.assertFalse(ho["compared"])          # the seal's hash against nothing
        self.assertEqual(len(ho["unseals"]), 1)

    def test_the_three_copies_agreeing_draws_normally(self):
        self.write(rules_final=False)
        self.seal()
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-11-28")
        self.assertTrue(p["source"]["seal_file"])

    def test_a_resealed_boundary_that_the_index_did_not_get_is_refused(self):
        # the exact hole: the index's two copies agree with each other and are both stale
        self.write(rules_final=False)
        self.seal(start="2025-11-27")
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("HOLDOUT-SEAL.json", p["refused"]["why"])
        self.assertIn("2025-11-27", p["refused"]["why"])
        self.assertIn("2025-12-01", p["refused"]["why"])

    def test_a_corrected_rules_hash_that_the_index_did_not_get_is_refused(self):
        self.write(rules_final=False)
        self.seal(sha="9999999999999999")
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("9999999999999999", p["refused"]["why"])

    def test_a_seal_file_with_no_copy_in_the_index_is_refused(self):
        write(os.path.join(self.replay, "index.json"), index(
            [{"day": "2025-11-26", "books": {"V0": {"pnl": 1.0, "trades": 1}}}], holdout={}))
        self.seal()
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("no copy", p["refused"]["why"])

    def test_an_opened_holdout_against_an_unsealed_index_is_refused(self):
        self.write(rules_final=False)
        self.seal(unsealed=True, unseals=[{"at": "2026-12-12T03:00:00Z", "token_sha256": "x"}])
        p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("opened", p["refused"]["why"])

    def test_no_seal_file_is_not_itself_a_conflict(self):
        self.write(rules_final=False)
        p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertFalse(p["source"]["seal_file"])

    def test_the_live_page_uses_a_seal_file_it_can_see_with_no_index(self):
        self.seal()
        d = os.path.join(self.sessions, "2025-12-01")
        os.makedirs(d)
        write(os.path.join(d, "portal_live.json"),
              {"asof": "2025-12-01 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        d2 = os.path.join(self.sessions, "2025-11-28")
        os.makedirs(d2)
        write(os.path.join(d2, "portal_live.json"),
              {"asof": "2025-11-28 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        p = self.build("live")
        self.assertNotIn("refused", p)
        self.assertEqual(p["range"]["to"], "2025-11-28")   # the file's boundary, honoured
        self.assertIn("refused", self.build("live", date_to="2025-12-01"))

    def test_an_opened_holdout_travels_with_the_boundary(self):
        """The seal permits looking once the rules are final. The page must say it was looked at.

        Without this the page reads `unsealed: true` as "rules final", draws the holdout and says
        nothing about it having been opened, which is the one fact that decides whether the number
        is a test of the rules or a backtest of a decision already made with the answer in view.
        """
        self.write(rules_final=True)
        self.seal(unsealed=True,
                  unseals=[{"at": "2026-12-12T03:00:00Z", "token_sha256": "abc",
                            "reason": "rules frozen"}])
        p = self.build("replay")
        self.assertNotIn("refused", p)
        ho = p["source"]["holdout"]
        self.assertTrue(ho["unsealed"])
        self.assertTrue(ho["rules_final"])
        self.assertEqual(len(ho["unseals"]), 1)
        self.assertEqual(ho["unseals"][0]["at"], "2026-12-12T03:00:00Z")
        self.assertEqual(ho["unseals"][0]["reason"], "rules frozen")

    def test_the_live_page_carries_the_unseal_record_too(self):
        self.seal(unsealed=True, unseals=[{"at": "2026-12-12T03:00:00Z", "reason": "rules frozen"}])
        d = os.path.join(self.sessions, "2025-12-01")
        os.makedirs(d)
        write(os.path.join(d, "portal_live.json"),
              {"asof": "2025-12-01 16:00:00 ET", "market": "CLOSED", "equity": 1.0, "cash": 1.0})
        p = self.build("live")
        self.assertNotIn("refused", p)
        self.assertTrue(p["source"]["holdout"]["unsealed"])
        self.assertEqual(p["source"]["holdout"]["unseals"][0]["reason"], "rules frozen")

    def test_an_intact_holdout_carries_no_unseal_record(self):
        self.write(rules_final=True)
        self.seal()
        p = self.build("replay")
        self.assertFalse(p["source"]["holdout"]["unsealed"])
        self.assertEqual(p["source"]["holdout"]["unseals"], [])

    def test_the_boundary_cannot_be_moved_by_a_flag(self):
        import serve
        args = serve.parser().parse_args([])
        for name in vars(args):
            self.assertNotIn("holdout", name.lower(),
                             "a flag named %r could move the boundary" % name)


class TestTheIndexIsParsedOnce(Base):
    """A scrub asks for the index on every settled position; parsing it each time would shed."""

    def payload(self):
        return index([{"day": "2025-01-0%d" % (i + 2),
                       "books": {"V0": {"pnl": 1.0 * i, "trades": 1},
                                 "V1": {"pnl": 0.5 * i, "trades": 1}}} for i in range(3)])

    def test_the_same_file_returns_the_same_document(self):
        path = os.path.join(self.replay, "index.json")
        write(path, self.payload())
        first, _p, err = performance.replay_index(self.replay)
        self.assertIsNone(err)
        second, _p, _e = performance.replay_index(self.replay)
        self.assertIs(first, second)

    def test_a_changed_file_is_read_again(self):
        path = os.path.join(self.replay, "index.json")
        write(path, self.payload())
        first, _p, _e = performance.replay_index(self.replay)
        doc = self.payload()
        doc["days"].append({"day": "2025-01-09", "books": {"V0": {"pnl": 9.0, "trades": 1}}})
        write(path, doc)
        os.utime(path, (first and 1700000000, 1700000000))
        second, _p, _e = performance.replay_index(self.replay)
        self.assertIsNot(first, second)
        self.assertEqual(len(second["days"]), 4)

    def test_a_schema_mismatch_is_cached_as_an_error_not_a_document(self):
        doc = self.payload()
        doc["schema"] = "something.else/2"
        write(os.path.join(self.replay, "index.json"), doc)
        got, _p, err = performance.replay_index(self.replay)
        self.assertIsNone(got)
        self.assertIn("schema", err)
        again, _p, err2 = performance.replay_index(self.replay)
        self.assertIsNone(again)
        self.assertEqual(err, err2)


class TestIndexContract(Base):
    def doc(self):
        return index([{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1},
                                                     "V1": {"pnl": 0.0, "trades": 0}}},
                      {"day": "2025-01-03", "books": {"V0": {"pnl": 2.0, "trades": 1},
                                                     "V1": {"pnl": 0.0, "trades": 0}}}])

    def test_a_complete_grid_validates(self):
        rep = performance.validate_index(self.doc())
        self.assertTrue(rep["ok"], rep["errors"])

    def test_a_real_index_with_no_holdout_boundary_is_refused(self):
        doc = self.doc()
        doc.pop("holdout", None)
        doc.pop("meta", None)
        rep = performance.validate_index(doc)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("no holdout boundary" in e for e in rep["errors"]), rep["errors"])

    def test_a_declared_book_with_no_row_that_day_is_an_error(self):
        doc = self.doc()
        del doc["days"][1]["books"]["V1"]
        rep = performance.validate_index(doc)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("no row for V1" in e for e in rep["errors"]), rep["errors"])

    # ---------------------------------------------------------------- one checker (GR-21)
    # The portal's validate_index is the only one: the replay runs it through serve.py, so a file
    # that passes the runbook's command cannot fail the check the tests prove.

    def window_doc(self, start="2025-01-03", end=None, rules_final=False):
        return index([{"day": "2025-01-02", "books": {"V0": {"pnl": 1.0, "trades": 1},
                                                     "V1": {"pnl": 0.0, "trades": 0}}},
                      {"day": "2025-01-03", "books": {"V0": {"pnl": 2.0, "trades": 1},
                                                     "V1": {"pnl": 0.0, "trades": 0}}}],
                     holdout={"start": start, "end": end, "rules_final": rules_final,
                              "sealed_at": "2026-12-12T02:00:00Z",
                              "rules_sha256": "aaaa1111bbbb2222"})

    def test_a_session_inside_the_window_is_an_error_not_a_warning(self):
        rep = performance.validate_index(self.window_doc())
        self.assertFalse(rep["ok"])
        self.assertTrue(any("inside the holdout window" in e for e in rep["errors"]), rep["errors"])

    def test_the_window_rule_applies_whatever_the_file_calls_itself(self):
        # the page does not enforce a window on a synthetic run, but the checker does: a declared
        # window with sessions inside it is malformed, not synthetic
        doc = self.window_doc()
        doc["synthetic"] = True
        doc["data_source"] = "fixture"
        rep = performance.validate_index(doc)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("inside the holdout window" in e for e in rep["errors"]), rep["errors"])

    def test_a_session_after_the_window_is_not_an_error(self):
        # the forward test: 2025-01-03 is past a window that closed in December
        rep = performance.validate_index(self.window_doc(start="2024-12-01", end="2024-12-31"))
        self.assertTrue(rep["ok"], rep["errors"])

    def test_a_sealed_window_carrying_its_sessions_is_fine(self):
        rep = performance.validate_index(self.window_doc(rules_final=True))
        self.assertTrue(rep["ok"], rep["errors"])

    def test_the_runbook_command_is_the_one_that_checks_it(self):
        # the exact command the runbook runs: no import, no second copy, exit code only
        good = os.path.join(self.replay, "index.json")
        write(good, self.doc())
        run = subprocess.run([sys.executable, os.path.join(ROOT, "serve.py"),
                              "--check-index", good], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(json.loads(run.stdout)["ok"])
        write(good, self.window_doc())
        bad = subprocess.run([sys.executable, os.path.join(ROOT, "serve.py"),
                              "--check-index", good], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
        report = json.loads(bad.stdout)
        self.assertFalse(report["ok"])
        self.assertTrue(any("inside the holdout window" in e for e in report["errors"]),
                        report["errors"])

    def test_the_shipped_fixture_carries_every_book_on_every_session(self):
        fixture = os.path.join(ROOT, "fixtures", "index.json")
        if not os.path.exists(fixture):
            self.skipTest("no fixture index")
        with open(fixture) as f:
            doc = json.load(f)
        rep = performance.validate_index(doc)
        self.assertTrue(rep["ok"], rep["errors"])
        for row in doc["days"]:
            self.assertEqual(sorted(row["books"]), sorted(b["id"] for b in doc["books"]),
                             row["day"])


class TestShippedFixture(unittest.TestCase):
    def test_the_fixture_is_synthetic_and_draws_everything(self):
        fixture = os.path.join(ROOT, "fixtures")
        if not os.path.exists(os.path.join(fixture, "index.json")):
            self.skipTest("no fixture index")
        p = performance.build_performance(fixture, replay_dir=fixture, source="replay")
        self.assertTrue(p["source"]["synthetic"])
        for wid, w in widgets(p).items():
            if wid == "perf.gap":
                continue                      # the replay has no real account to compare against
            self.assertNotEqual(w["shape"], "missing", wid)
        self.assertGreater(p["range"]["sessions"], 100)


if __name__ == "__main__":
    unittest.main()
