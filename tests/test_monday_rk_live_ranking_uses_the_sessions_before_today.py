"""RK: the live universe ranking measures the 20 sessions BEFORE the session, as the replay does.

The replay ranks day D on the 20 sessions before D (`monday/replay/engine.compute_baseline`, SPEC v10
§3.1 and §11.1). The live read asked Alpaca for daily bars with no end, so at the 09:20 pre-open a
daily bar for today - built from the pre-market prints - came back as the newest row and took one of
the 20 places: the live window was today's partial session plus 19, and a name with a heavy
pre-market could rank on it. Today's bar is no longer read.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                       # noqa: E402
from monday import marketdata                                      # noqa: E402

TODAY = "2026-12-14"


def _prior(n=20):
    days = []
    d = 1
    while len(days) < n:
        days.append("2026-11-%02d" % d)
        d += 1
    return days


def test_todays_premarket_bar_is_not_one_of_the_twenty():
    prior = _prior()
    daily = {"AAA": [fakes.day_bar(d, 10.0, 1000) for d in prior] + [fakes.day_bar(TODAY, 10.0, 10 ** 7)],
             "BBB": [fakes.day_bar(d, 10.0, 2000) for d in prior]}
    client = fakes.FakeAccountClient("data", daily_bars=daily)
    out, _ = marketdata.daily_dollar_volume(client, ["AAA", "BBB"], 20, before=TODAY)
    assert out["AAA"] == 10000.0, "today's pre-market bar was averaged into the ranking: %r" % out
    assert out["BBB"] == 20000.0
    assert sorted(out, key=lambda s: -out[s]) == ["BBB", "AAA"]


def test_a_name_with_only_nineteen_prior_sessions_and_today_is_not_ranked():
    """§3.1: all 20 prior sessions; today's bar cannot make up the twentieth."""
    prior = _prior()
    daily = {"AAA": [fakes.day_bar(d, 10.0, 1000) for d in prior[1:]] + [fakes.day_bar(TODAY, 10.0, 1000)]}
    client = fakes.FakeAccountClient("data", daily_bars=daily)
    out, _ = marketdata.daily_dollar_volume(client, ["AAA"], 20, before=TODAY)
    assert "AAA" not in out, out
