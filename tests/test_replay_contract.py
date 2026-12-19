"""The blind-replay contract against our own replay (items 16, 17, 18).

The checks are the ones shipped in tests/contract/lookahead.py, called on our run_day and our
baseline. They are not reimplemented here.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from monday.replay import engine as R                  # noqa: E402
from monday.replay import synth                        # noqa: E402
from contract.lookahead import check_history_isolation, check_no_lookahead  # noqa: E402
from contract.blindfeed import BlindFeed, HoldoutSealed, LookaheadError     # noqa: E402

SYMS = ["SYM00", "SYM01", "SYM02"]
DAYS = ["2025-03-%02d" % d for d in range(3, 25)]      # 22 synthetic sessions
CUTS = [30, 90, 200, 330]


@pytest.fixture(scope="module")
def market():
    days = {}
    for n, d in enumerate(DAYS):
        days[d] = synth.make_day(seed=n + 11, symbols=3, minutes=390)
    return days


def _inputs(market, day):
    prior = [d for d in DAYS if d < day][-20:]
    history = {s: [(d, market[d][s]) for d in prior] for s in SYMS}
    return {s: market[day][s] for s in SYMS}, history


def test_no_lookahead_over_twenty_days_and_four_cut_minutes(market):
    """Future perturbation: every decision at or before T must be identical."""
    for day in DAYS[-20:]:
        day_bars, history = _inputs(market, day)
        violations = check_no_lookahead(lambda db, h, **kw: R.run_day(db, h, day=day, **kw),
                                        day_bars, history, CUTS, trials=1)
        assert violations == [], (day, violations[:1])


def test_history_isolation_over_twenty_days(market):
    for day in DAYS[-20:]:
        assert check_history_isolation(R.compute_baseline, market, day) == [], day


def test_a_cheating_replay_is_caught(market):
    """The check has teeth on our wiring: a decision that reads the day's high fails it."""
    def cheat(day_bars, history, **kw):
        out = R.run_day(day_bars, history, **kw)
        top = max(max(b["h"] for b in bars) for bars in day_bars.values())
        return out + [{"i": 0, "kind": "peek", "symbol": "X", "day_high": top}]

    day = DAYS[-1]
    day_bars, history = _inputs(market, day)
    assert R.run_day(day_bars, history, day=day) is not None
    assert check_no_lookahead(cheat, day_bars, history, CUTS, trials=1) != []


def test_every_read_goes_through_the_gate(market):
    """A holdout day cannot be replayed without the seal, and the day cannot be read whole."""
    day_bars, history = _inputs(market, DAYS[-1])
    with pytest.raises(HoldoutSealed):
        R.run_day(day_bars, history, day=DAYS[-1], holdout_start=DAYS[-2],
                  frozen_rules_sha="a" * 64, unseal_token="b" * 64)
    store = {(s, DAYS[-1]): day_bars[s] for s in SYMS}
    ses = BlindFeed(store, [DAYS[-1]]).session(DAYS[-1])
    with pytest.raises(LookaheadError):
        ses.day_bars("SYM00")


def test_the_report_always_carries_its_data_source_and_the_not_comparable_note():
    from monday.replay import report as RPT
    day = DAYS[-1]
    day_bars = {s: synth.make_day(seed=1, symbols=3)[s] for s in SYMS}
    res = R.simulate_day(day, day_bars, {}, books=[])
    doc = RPT.build([res], meta={"data_source": "unstated"})
    md = RPT.render(doc)
    assert "SYNTHETIC" in md or "not a result" in md
    assert "not comparable to the old ones" in md
