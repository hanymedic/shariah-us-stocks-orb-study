"""The rate is the account's, and a refusal holds everyone until the server says it may continue.

Three things this pins, all of which were absent: the pause comes from the server's own reset header
when there is one; three refusals in a row halve the rate and every success walks it back; and a window
that was refused is not recorded as done, so the next run asks for it again.
"""
import json
import os
import sys
import threading
import time
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402

DAY = "2024-06-03"


class _Resp:
    def __init__(self, body, headers=None):
        self.body = body
        self.headers = headers or {}

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_the_pause_comes_from_the_reset_header_and_every_worker_waits(monkeypatch):
    starts = []
    refused = {"done": False}
    reset = str(int(time.time()) + 3)

    def fake_urlopen(req, timeout=30):
        starts.append(time.time())
        if not refused["done"]:
            refused["done"] = True
            raise urllib.error.HTTPError(req.full_url, 429, "slow down", {"X-RateLimit-Reset": reset}, None)
        return _Resp(b'{"quotes": {}}', {"X-RateLimit-Limit": "9000"})

    monkeypatch.setattr(F.urllib.request, "urlopen", fake_urlopen)
    src = F.AlpacaQuotes("k", "s", calls_per_minute=0, sleep=lambda s: time.sleep(s),
                         jitter=lambda a, b: 1.0)
    errors = []

    def worker():
        try:
            src._once({"symbols": "AAA", "start": "a", "end": "b"})
        except Exception as e:
            errors.append(e)

    t1 = threading.Thread(target=worker)
    t1.start()
    time.sleep(0.05)
    t2 = threading.Thread(target=worker)
    t2.start()
    t1.join()
    t2.join()

    assert not errors, errors
    t0 = starts[0]
    inside = [s for s in starts[1:] if s < float(reset) - 0.2]
    assert not inside, ("a request started before the server's reset time: %r"
                        % ([round(s - t0, 2) for s in starts],))


def test_three_refusals_in_a_row_halve_the_rate_and_success_walks_it_back(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=30):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise urllib.error.HTTPError(req.full_url, 429, "slow down", {}, None)
        return _Resp(b'{"quotes": {}}')          # no rate headers: the configured rate stands

    monkeypatch.setattr(F.urllib.request, "urlopen", fake_urlopen)
    src = F.AlpacaQuotes("k", "s", calls_per_minute=240, sleep=lambda s: None, jitter=lambda a, b: 1.0)
    before = src.min_interval
    src._once({"symbols": "AAA"})
    assert src.consecutive_refusals == 0, "a success must clear the refusal count"
    assert src.min_interval > before, "three refusals in a row must halve the rate"
    # and every success walks it back down toward the configured rate
    for _ in range(200):
        src._observe_ok({})
    assert abs(src.min_interval - src.base_interval) < 1e-9, (src.min_interval, src.base_interval)


def test_the_rate_comes_from_the_accounts_own_header(monkeypatch):
    def fake_urlopen(req, timeout=30):
        return _Resp(b'{"quotes": {}}', {"X-RateLimit-Limit": "10000"})

    monkeypatch.setattr(F.urllib.request, "urlopen", fake_urlopen)
    src = F.AlpacaQuotes("k", "s", calls_per_minute=0, sleep=lambda s: None, jitter=lambda a, b: 1.0)
    assert src.rate_source.startswith("fallback"), src.rate_source
    src._once({"symbols": "AAA"})
    assert src.rate_adopted and "10000" in src.rate_source, src.rate_source
    assert abs(src.base_interval - 60.0 / 10000) < 1e-9
    # a cap below the header still wins: the operator can always slow the pull down
    src2 = F.AlpacaQuotes("k", "s", calls_per_minute=240, sleep=lambda s: None)
    src2._once({"symbols": "AAA"})
    assert abs(src2.base_interval - 60.0 / 240) < 1e-9, src2.rate_source


def test_a_refused_window_is_not_marked_done(tmp_path, monkeypatch):
    store = tmp_path / "store"
    (store / "bars").mkdir(parents=True)
    (store / "bars" / ("%s.json" % DAY)).write_text(json.dumps({
        "AAA": [{"t": DAY + "T09:31:00-05:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}], "QQQ": []}))
    monkeypatch.setattr(F.bars_mod, "normalise_day",
                        lambda d, day=None: {"AAA": [{"i": 31, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}],
                                             "QQQ": []})
    monkeypatch.setattr(F.corporate, "require", lambda *a, **k: {})
    monkeypatch.setattr(F, "plan_day", lambda store, day, splits: {"AAA": {31, 32}})

    class Refused:
        calls = 0

        def quotes(self, symbols, start_iso, end_iso, **_kw):
            self.calls += 1
            raise urllib.error.HTTPError("u", 429, "slow down", {}, None)

    out = tmp_path / "out"
    state = {}
    r = F.fetch_day(DAY, str(store), Refused(), str(out), state, log=lambda *_: None, workers=1,
                    available=lambda: 8 * 1024 ** 3, batch="auto")
    assert r["quotes"] == 0
    done = (state.get(DAY) or {}).get("done") or []
    assert "AAA" not in done, "a refused window was marked done: %r" % (done,)
