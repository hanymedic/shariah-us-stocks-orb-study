"""L13: the decision quote sees the streamed quote, not only the REST snapshot.

`_decision_quote` asks `quote_at` first and only falls back to the strict door `quote_for` when that
returns nothing. `quote_at` reads `quote_hist`, and `quote_hist` was appended in exactly two places:
`set_quote`, which is the REST snapshot path, and `ReplayMarket.load`. `on_quote` - the live stream's
handler - wrote `self.quote[sym]` and never called `_remember_quote`.

So on the live path the series held one entry per qualifying spell: the snapshot taken the first time
the name entered interest. From the next minute on `quote_at` returned that snapshot, `quote_for` was
never consulted, and the age gate measured the snapshot against `now` - so the entry was refused as
`quote_stale` while a fresh quote sat in `self.quote`. A name could enter only in the first minute of
a spell, and the rejection blamed the quote.
"""
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest   # noqa: E402

DAY = "2026-12-14"


def _at(hhmmss):
    return datetime.fromisoformat("%sT%s-05:00" % (DAY, hhmmss))


def test_the_decision_quote_reads_a_streamed_quote_not_only_the_rest_snapshot(tmp_path):
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    market = eng.market
    sym = sorted(symbols)[0]

    # the REST snapshot that opened the interest in this name, a minute before the decision
    market.set_quote(sym, 99.98, 100.00, _at("09:39:02"))
    # the stream, one second before the decision moment
    market.on_quote(sym, 100.48, 100.50, _at("09:40:01"))

    # a candle that opened at 09:39:00 closes at 09:40:00, so the decision moment is 09:40:02
    sig = {"bar_ts": "%sT09:39:00-05:00" % DAY}
    out = eng._decision_quote(sym, sig, _at("09:40:05"))

    assert not out.get("refused"), (
        "the entry was refused (%s) while a fresh streamed quote was on the wire" % out.get("reason"))
    assert out["quote_ts"].startswith("%sT09:40:01" % DAY), (
        "the decision used %s, not the streamed quote at 09:40:01" % out["quote_ts"])
    assert out["ask"] == pytest.approx(100.50)
    assert out["age_sec"] == pytest.approx(4.0, abs=0.5)


def test_the_series_keeps_the_streamed_quotes_in_order(tmp_path):
    """The mechanism, not only the outcome: on_quote must feed the series quote_at reads."""
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    market = eng.market
    sym = sorted(symbols)[0]
    market.set_quote(sym, 99.98, 100.00, _at("09:39:02"))
    market.on_quote(sym, 100.48, 100.50, _at("09:40:01"))
    market.on_quote(sym, 100.58, 100.60, _at("09:40:30"))

    series = [ts.strftime("%H:%M:%S") for ts, _b, _a in market.quote_hist.get(sym, [])]
    assert series == ["09:39:02", "09:40:01", "09:40:30"], series
    q = market.quote_at(sym, _at("09:40:10"))
    assert q["ask"] == pytest.approx(100.50), "the newest entry at or before the moment wins"
    q = market.quote_at(sym, _at("09:40:45"))
    assert q["ask"] == pytest.approx(100.60)


def test_a_stale_snapshot_still_refuses_when_the_stream_has_nothing_fresher(tmp_path):
    """The fix must not turn the age gate off: no fresh quote means the entry is still refused."""
    from test_monday_engine import build

    eng, cfg, symbols = build(tmp_path)
    market = eng.market
    sym = sorted(symbols)[0]
    market.set_quote(sym, 99.98, 100.00, _at("09:39:02"))
    sig = {"bar_ts": "%sT09:39:00-05:00" % DAY}
    out = eng._decision_quote(sym, sig, _at("09:40:05"))
    assert out.get("refused") and "quote" in str(out.get("reason")).lower(), out
