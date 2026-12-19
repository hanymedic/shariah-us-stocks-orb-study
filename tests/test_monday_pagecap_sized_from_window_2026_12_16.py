"""PAGECAP (16 Dec 2026): the pre-open minute read is capped by its own window, not by 50 pages.

The engine refused every start from 07:00 ET on 16 December: "bars read stopped on its page cap after
50 pages with a token still present: 25 of 25 names collected". The read asks for one-minute bars,
extended hours included, for 25 names over 37 calendar days, and 50 pages of 10,000 bars held that
only while the window held 25 sessions. The morning it held 26 the last name of the batch was cut and
GR-5 refused the session, as it must for a read that did not finish. The cap now comes from the
window, so a read that the provider finishes is never cut, and a token that never ends still is.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402
from test_monday_gr5_baseline_cap import _engine                 # noqa: E402

from monday import marketdata                                    # noqa: E402


class LongReadClient:
    """Serves each bars read in `pages` pages, then ends it; the calendar says 09:30 to 16:00."""

    def __init__(self, pages=64, forever=False):
        self.pages, self.forever, self.calls, self.chain = pages, forever, [], {}

    def get(self, path, params=None, data=False):
        params = params or {}
        if path == "/v2/calendar":
            return 200, [{"date": "2026-12-%02d" % d, "open": "09:30", "close": "16:00"}
                         for d in range(1, 16)]
        self.calls.append(dict(params))
        syms = [s for s in str(params.get("symbols", "")).split(",") if s]
        key = params.get("symbols")
        n = self.chain[key] = (self.chain.get(key, 0) + 1) if params.get("page_token") else 1
        # a page carries one bar per name, at a minute of its own inside regular hours
        minute = "2026-12-%02dT%02d:%02d:00Z" % (1 + (n // 300) % 14, 15 + (n % 300) // 60, n % 60)
        bars = {s: [{"t": minute, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 10.0}] for s in syms}
        more = self.forever or n < self.pages
        return 200, {"bars": bars, "next_page_token": ("tok-%d" % n) if more else None}


def test_the_cap_holds_the_largest_window_the_engine_reads():
    # 25 names, 37 calendar days, every minute of every day: the read can never outgrow it
    cap = marketdata.pages_for_window(25, 37)
    assert cap > 50
    assert cap * 10000 >= 25 * 38 * 1440


def test_a_read_longer_than_fifty_pages_finishes_when_the_provider_ends_it(tmp_path):
    eng, cfg, symbols, data = _engine(tmp_path)
    client = LongReadClient(pages=64)
    now = datetime(2026, 12, 16, 7, 0, tzinfo=fakes.EST)
    names = symbols[:25]
    rows, closes = eng._read_session_minutes(client, names, now, eng._minute_window_days(), 25)
    assert sum(1 for c in client.calls if "symbols" in c) == 64
    assert set(rows) == set(names) and all(len(rows[s]) == 64 for s in names)


def test_a_token_that_never_ends_is_still_refused_at_the_window_cap(tmp_path):
    eng, cfg, symbols, data = _engine(tmp_path)
    client = LongReadClient(forever=True)
    now = datetime(2026, 12, 16, 7, 0, tzinfo=fakes.EST)
    days = eng._minute_window_days()
    with pytest.raises(marketdata.BarsTruncated) as e:
        eng._read_session_minutes(client, symbols[:25], now, days, 25)
    assert e.value.pages == marketdata.pages_for_window(25, days)
