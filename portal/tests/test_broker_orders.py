"""The broker reader, tested without a network.

`broker_orders.py` is the one part of the portal that talks to the broker, and it holds the
credentials while it does. These tests pin three things: the legs are read correctly, a failing
account does not stop the others, and no credential ever reaches the file the page reads.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import broker_orders  # noqa: E402

SECRET = "SUPERSECRETVALUE-should-never-appear"


def oco(symbol="PEP", stop="135.10", limit="138.80", side="sell", status="accepted"):
    return {"id": "parent-1", "symbol": symbol, "side": side, "status": status,
            "order_class": "oco", "type": "limit", "limit_price": limit, "stop_price": None,
            "legs": [
                {"id": "leg-1", "symbol": symbol, "side": side, "status": "held",
                 "type": "stop", "stop_price": stop, "limit_price": None},
                {"id": "leg-2", "symbol": symbol, "side": side, "status": "accepted",
                 "type": "limit", "stop_price": None, "limit_price": limit},
            ]}


class TestTheLegsAreRead(unittest.TestCase):
    def test_an_oco_parent_gives_a_stop_and_a_target(self):
        levels = broker_orders.levels_from_orders([oco()])
        self.assertEqual(levels["PEP"]["stop"], 135.10)
        self.assertEqual(levels["PEP"]["target"], 138.80)
        self.assertEqual(levels["PEP"]["legs"], 2)
        self.assertEqual(levels["PEP"]["stop_side"], "sell")

    def test_a_plain_sell_stop_is_read_without_legs(self):
        levels = broker_orders.levels_from_orders(
            [{"symbol": "CEG", "side": "sell", "status": "new", "type": "stop",
              "stop_price": "301.25", "limit_price": None, "legs": None}])
        self.assertEqual(levels["CEG"]["stop"], 301.25)
        self.assertIsNone(levels["CEG"]["target"])

    def test_a_market_order_rests_at_no_price_and_is_skipped(self):
        self.assertEqual(broker_orders.levels_from_orders(
            [{"symbol": "PEP", "side": "buy", "status": "new", "type": "market",
              "stop_price": None, "limit_price": None, "legs": None}]), {})

    def test_a_filled_order_is_not_a_resting_level(self):
        self.assertEqual(broker_orders.levels_from_orders([oco(status="filled")]), {})


class TestTheSnapshot(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="broker-test-")
        self.out = os.path.join(self.home, "portal_series", "broker_orders.json")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def accounts(self):
        return {"A": {"key_id": "KEY-A", "secret": SECRET, "base": "https://paper-api.alpaca.markets"},
                "B": {"key_id": "KEY-B", "secret": SECRET, "base": "https://paper-api.alpaca.markets"}}

    def test_one_failing_account_does_not_stop_the_other(self):
        def fetch(base, key, secret, timeout):
            if key == "KEY-B":
                raise RuntimeError("401 Unauthorized")
            return [oco()]

        doc = broker_orders.snapshot(self.accounts(), fetch=fetch)
        self.assertIsNone(doc["accounts"]["A"]["error"])
        self.assertEqual(doc["accounts"]["A"]["levels"]["PEP"]["stop"], 135.10)
        self.assertIn("401", doc["accounts"]["B"]["error"])
        self.assertEqual(doc["accounts"]["B"]["levels"], {})

    def test_no_credential_reaches_the_file(self):
        doc = broker_orders.snapshot(self.accounts(), fetch=lambda *a, **k: [oco()])
        broker_orders.write(self.out, doc)
        with open(self.out) as f:
            text = f.read()
        for secret in (SECRET, "KEY-A", "KEY-B"):
            self.assertNotIn(secret, text)
        self.assertIn("PEP", text)

    def test_the_write_is_atomic_and_leaves_one_file(self):
        broker_orders.write(self.out, broker_orders.snapshot(self.accounts(), fetch=lambda *a, **k: [oco()]))
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["broker_orders.json"])
        with open(self.out) as f:
            self.assertEqual(json.load(f)["source"], "broker")

    def test_the_reader_sees_the_shape_the_portal_expects(self):
        doc = broker_orders.snapshot(self.accounts(), fetch=lambda *a, **k: [oco()])
        self.assertEqual(sorted(doc), ["accounts", "asof", "source"])
        self.assertEqual(sorted(doc["accounts"]["A"]), ["error", "levels", "open_orders"])
        self.assertIn("ET", doc["asof"])
