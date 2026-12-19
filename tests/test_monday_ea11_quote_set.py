"""EA-11: a name that leaves the quote set could never be quoted again that day.

`want_quotes` dropped the subscription without clearing `self.quote[sym]`; `snapshot()` reads only
that cache; `quote_check` answers `quote_stale` once the cached quote passes `max_quote_age_sec`; and
the engine's interest test was `if sig.get("ready") or (fails and fails <= {"c7", "no_quote"})`, which
does not include `quote_stale`. So the name was never asked for again: one drop, and it is out for the
session.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from monday import marketdata, signals                            # noqa: E402


def test_dropping_a_name_clears_its_cached_quote():
    m = marketdata.LiveMarket(["AAA"])
    m.want_quotes(["AAA"], now=datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc))
    m.set_quote("AAA", 100.0, 100.02, "2026-12-14T14:59:59Z")
    assert "AAA" in m.quote
    m.want_quotes([], now=datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc))
    assert "AAA" not in m.quote, "the dropped name kept a quote the snapshot would serve as live"


def test_a_stale_quote_is_asked_for_again(tmp_path):
    """The interest call, on a signal whose only failure is `quote_stale`."""
    import monday_fakes as fakes
    from monday import engine as engine_mod
    from test_monday_engine import at, cfg_for

    pool = fakes.make_pool(tmp_path, n=190, tradeable=190)
    cfg = cfg_for(tmp_path, pool)
    m = marketdata.LiveMarket(["AAA"])
    eng = engine_mod.MondayEngine(str(tmp_path), cfg=cfg, market=m,
                                  clients={"A": fakes.FakeAccountClient("A"), "B": fakes.FakeAccountClient("B")},
                                  clock=lambda: at("10:00"))
    eng.attach_accounts()
    sig = {"symbol": "AAA", "ready": False, "fail": ["quote_stale"]}
    eng._ensure_quotes(at("10:00"), {"AAA": sig})
    assert "AAA" in m.quote_interest, m.quote_interest
