#!/usr/bin/env python3
"""Pull the split records the replay adjusts with, once, before the tape and the run.

    python3 -m monday.replay.fetch_splits --store /var/lib/paper-trading/history \
        --symbols-from /var/lib/paper-trading/history/bars/2024-06-03.json \
        --start 2020-01-01 --end 2026-12-31

It writes <store>/splits.json: {"splits": {symbol: [{"ex_date": ..., "ratio": ...}]}}. Only forward
and reverse splits are pulled; nothing else is used by the replay.

Sizing: the endpoint takes a comma-separated symbol list, so the pool goes in chunks of 50. For 190
names over five years that is four requests plus whatever pages come back - seconds, not minutes.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from . import corporate as C   # noqa: E402

API = "https://data.alpaca.markets"


class Client:
    def __init__(self, key, secret, sleep=time.sleep, per_minute=240):
        self.key, self.secret = key, secret
        self.min_interval = 60.0 / max(1, per_minute)
        self.last = 0.0
        self.calls = 0
        self.sleep = sleep

    def get(self, path, params=None, data=False, attempt=0):
        wait = self.min_interval - (time.time() - self.last)
        if wait > 0:
            self.sleep(wait)
        url = API + path + "?" + urllib.parse.urlencode(params or {})
        req = urllib.request.Request(url, headers={"APCA-API-KEY-ID": self.key,
                                                  "APCA-API-SECRET-KEY": self.secret})
        self.last = time.time()
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return 200, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                self.sleep(min(60.0, 2.0 * (2 ** attempt)))
                return self.get(path, params, data, attempt + 1)
            return e.code, {"message": str(e)}
        except urllib.error.URLError as e:
            if attempt < 5:
                self.sleep(min(60.0, 2.0 * (2 ** attempt)))
                return self.get(path, params, data, attempt + 1)
            return 0, {"message": str(e)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--symbols-from", required=True, help="a bars file: its keys are the symbols")
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--chunk", type=int, default=50)
    a = ap.parse_args(argv)

    key = os.environ.get("APCA_API_KEY_ID") or os.environ.get("ALPACA_KEY_ID")
    secret = os.environ.get("APCA_API_SECRET_KEY") or os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        print("set APCA_API_KEY_ID and APCA_API_SECRET_KEY")
        return 2
    symbols = sorted(json.load(open(a.symbols_from)))
    client = Client(key, secret)
    table, pages = {}, 0
    for i in range(0, len(symbols), a.chunk):
        chunk = symbols[i:i + a.chunk]
        try:
            got = C.fetch(client, chunk, a.start, a.end)
        except RuntimeError as e:
            print("chunk %d failed: %s" % (i // a.chunk, e))
            continue
        for sym, rows in got.items():
            table.setdefault(sym, []).extend(rows)
        pages += 1
    path = C.write(os.path.join(a.store, "splits.json"), table)
    n = sum(len(v) for v in table.values())
    print("%d symbols, %d split records, %d chunks, %d calls -> %s"
          % (len(table), n, pages, client.calls, path))
    for sym in sorted(table)[:10]:
        print("  %s %s" % (sym, table[sym]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
