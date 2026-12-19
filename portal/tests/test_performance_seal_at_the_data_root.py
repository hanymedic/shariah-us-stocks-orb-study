"""SEAL-ROOT (SPEC v11 §11.5, §0.F): the page reads the seal in force, at the data root.

The replay keeps one seal, `<store>/HOLDOUT-SEAL.json` (B2), and refuses a different copy beside
its output. The page read the seal only beside index.json, so the deploy that moved the seal to the
data root left the page with none: it drew the replay without cross-checking the boundary, and the
live page said it was not holdout-protected. The unit now names the data root in PORTAL_SEAL_DIR.
Standard library only.
"""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import performance  # noqa: E402
from test_performance import index, write  # noqa: E402

DAYS = ("2025-11-26", "2025-11-27", "2025-11-28", "2025-12-01", "2025-12-02")


def seal_doc(start="2025-12-01", sha="abcdef0123456789"):
    return {"rules_path": "/srv/paper/rules-frozen.json", "rules_sha256": sha,
            "holdout_start": start, "recorded_at": "2026-12-12T02:00:00Z",
            "development_days": 1020, "unsealed": False, "unseals": []}


class TheSealAtTheDataRoot(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="perf-seal-root-")
        self.sessions = os.path.join(self.home, "sessions")
        self.replay = os.path.join(self.home, "replay")
        self.history = os.path.join(self.home, "history")
        for d in (self.sessions, self.replay, self.history):
            os.makedirs(d)
        days = [{"day": d, "books": {"V0": {"pnl": 10.0, "trades": 1, "r": 0.1,
                                            "risk_sum": 100.0, "wins": 1}}} for d in DAYS]
        write(os.path.join(self.replay, "index.json"), index(
            days, holdout={"start": "2025-12-01", "rules_final": False,
                           "sealed_at": "2026-12-12T02:00:00Z",
                           "rules_sha256": "abcdef0123456789"}))

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def build(self, source="replay"):
        return performance.build_performance(self.home, sessions=self.sessions,
                                             replay_dir=self.replay, source=source)

    def test_the_page_finds_the_seal_the_deploy_moved_to_the_data_root(self):
        write(os.path.join(self.history, "HOLDOUT-SEAL.json"), seal_doc())
        with mock.patch.dict(os.environ, {"PORTAL_SEAL_DIR": self.history}):
            p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertTrue(p["source"]["seal_file"])
        self.assertEqual(p["source"]["seal_file_path"],
                         os.path.join(self.history, "HOLDOUT-SEAL.json"))
        self.assertTrue(p["source"]["holdout"]["compared"])
        self.assertEqual(p["range"]["to"], "2025-11-28")

    def test_the_data_root_seal_is_the_one_cross_checked(self):
        # a re-seal recorded at the data root and not in the index is caught, as before
        write(os.path.join(self.history, "HOLDOUT-SEAL.json"), seal_doc(start="2025-11-27"))
        with mock.patch.dict(os.environ, {"PORTAL_SEAL_DIR": self.history}):
            p = self.build("replay")
        self.assertEqual(p["refused"]["code"], "conflict")
        self.assertIn("2025-11-27", p["refused"]["why"])

    def test_a_copy_left_beside_the_index_is_not_the_seal_in_force(self):
        write(os.path.join(self.history, "HOLDOUT-SEAL.json"), seal_doc())
        write(os.path.join(self.replay, "HOLDOUT-SEAL.json"), seal_doc(start="2025-11-27"))
        with mock.patch.dict(os.environ, {"PORTAL_SEAL_DIR": self.history}):
            p = self.build("replay")
        self.assertNotIn("refused", p)
        self.assertEqual(p["source"]["seal_file_path"],
                         os.path.join(self.history, "HOLDOUT-SEAL.json"))

    def test_unset_the_page_reads_beside_the_index_as_before(self):
        write(os.path.join(self.replay, "HOLDOUT-SEAL.json"), seal_doc())
        env = {k: v for k, v in os.environ.items() if k != "PORTAL_SEAL_DIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            p = self.build("replay")
        self.assertTrue(p["source"]["seal_file"])
        self.assertEqual(p["source"]["seal_file_path"],
                         os.path.join(self.replay, "HOLDOUT-SEAL.json"))

    def test_the_shipped_unit_names_the_data_root(self):
        with open(os.path.join(ROOT, "..", "monday", "deploy", "paper-trading-portal.service")) as f:
            unit = f.read()
        self.assertIn("Environment=PORTAL_SEAL_DIR=/var/lib/paper-trading/history\n", unit)


class TheSealWithNoReplayIndex(unittest.TestCase):
    """SEAL-NOINDEX: the box on 16 December had the seal at the data root and no replay index yet.

    The replay source returned before reading the seal, so the deploy's check read `seal_found:
    false` with the seal in its place. The seal is reported on its own now, as the live source does.
    """

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="perf-seal-noindex-")
        self.sessions = os.path.join(self.home, "sessions")
        self.replay = os.path.join(self.home, "replay")
        self.history = os.path.join(self.home, "history")
        for d in (self.sessions, self.history):
            os.makedirs(d)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def build(self, source):
        with mock.patch.dict(os.environ, {"PORTAL_SEAL_DIR": self.history}):
            return performance.build_performance(self.home, sessions=self.sessions,
                                                 replay_dir=self.replay, source=source)

    def test_the_replay_source_reports_the_seal_without_an_index(self):
        write(os.path.join(self.history, "HOLDOUT-SEAL.json"), seal_doc())
        p = self.build("replay")
        self.assertFalse(p["source"]["present"])
        self.assertEqual(p["source"]["error"], "no index.json")
        self.assertTrue(p["source"]["seal_found"])
        self.assertTrue(p["source"]["seal_file"])
        self.assertEqual(p["source"]["seal_file_path"],
                         os.path.join(self.history, "HOLDOUT-SEAL.json"))
        self.assertEqual(p["source"]["holdout"]["start"], "2025-12-01")
        self.assertEqual(p["range"]["sessions"], 0)

    def test_the_live_source_already_did(self):
        write(os.path.join(self.history, "HOLDOUT-SEAL.json"), seal_doc())
        p = self.build("live")
        self.assertTrue(p["source"]["seal_file"])
        self.assertEqual(p["source"]["seal_file_path"],
                         os.path.join(self.history, "HOLDOUT-SEAL.json"))

    def test_no_seal_and_no_index_still_reads_no_seal(self):
        p = self.build("replay")
        self.assertFalse(p["source"]["seal_found"])
        self.assertFalse(p["source"]["seal_file"])


if __name__ == "__main__":
    unittest.main()
