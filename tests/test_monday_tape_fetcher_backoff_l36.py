"""L36: a backoff holds every worker, not only the one the server refused.

`_once` slept its backoff outside `self.pace` and without moving `last_call`, so one worker waited out a
429 while the rest kept starting requests at the paced interval. With one worker that was a global
throttle by accident; with a pool it is a per-worker one, and the account keeps taking the full rate
while the server is saying it is over the limit.
"""
import os
import sys
import threading
import time
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import tape_fetcher as F          # noqa: E402


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_backoff_holds_every_worker(monkeypatch):
    starts = []
    refused = {"done": False}
    lock = threading.Lock()

    def fake_urlopen(req, timeout=30):
        with lock:
            starts.append(time.time())
            first = not refused["done"]
            refused["done"] = True
        if first:
            raise urllib.error.HTTPError(req.full_url, 429, "slow down", {}, None)
        return _Resp(b'{"quotes": {}}')

    monkeypatch.setattr(F.urllib.request, "urlopen", fake_urlopen)
    src = F.AlpacaQuotes("k", "s", calls_per_minute=6000, sleep=lambda s: time.sleep(s),
                         jitter=lambda a, b: 1.0)                 # 10 ms pace, deterministic backoff
    errors = []

    def worker():
        try:
            src._once({"symbols": "AAA", "start": "a", "end": "b"})
        except Exception as e:                       # a refusal that survives every retry is the caller's
            errors.append(e)

    t1 = threading.Thread(target=worker)
    t1.start()
    time.sleep(0.03)                                 # the first worker is refused and is now backing off
    t2 = threading.Thread(target=worker)
    t2.start()
    t1.join()
    t2.join()

    assert not errors, errors
    assert len(starts) >= 3, starts                  # the 429, its retry, and the other worker
    t0 = starts[0]
    inside = [s for s in starts[1:] if s < t0 + 1.8]
    assert not inside, ("a request started inside the 2 s backoff window: %r"
                        % ([round(s - t0, 3) for s in starts],))
    assert src.pause_until >= t0 + 1.8, src.pause_until
