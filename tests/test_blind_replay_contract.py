"""The blind-replay contract (SPEC v02 §11): the checks the agent's historical replay must pass.

The checks are proven here on toy engines: an honest one that passes, and three that cheat in the
ways a replay usually does (the day's high, the next bar, today's data in the baseline). Each cheat
must be caught. To run the contract against the real replay, wrap it as `run_day(day_bars, history)`
and `compute(history_by_day, day)` and call the same two functions.
"""
import random

import pytest

from contract.blindfeed import BlindFeed, HoldoutSealed, LookaheadError
from contract.lookahead import check_history_isolation, check_no_lookahead

SYMS = ["AAA", "BBB", "CCC"]
DAYS = ["2025-01-%02d" % d for d in range(2, 31)]   # 29 synthetic sessions


def make_day(rng, trend):
    px, out = 100.0, []
    for i in range(390):
        o = px
        c = max(1.0, px * (1 + trend + rng.gauss(0, 0.001)))
        v = 1000 * (3 if rng.random() < 0.1 else 1) * rng.uniform(0.6, 1.4)
        out.append({"i": i, "o": round(o, 2), "h": round(max(o, c) * 1.001, 2), "l": round(min(o, c) * 0.999, 2),
                    "c": round(c, 2), "v": round(v)})
        px = c
    return out


@pytest.fixture(scope="module")
def market():
    rng = random.Random(3)
    return {d: {s: make_day(rng, rng.choice([0.0004, 0.0, -0.0003])) for s in SYMS} for d in DAYS}


def baseline(history, sym, i):
    """Same-minute average volume over the prior sessions given."""
    vals = [bars[i]["v"] for _d, bars in history.get(sym, []) if len(bars) > i]
    return sum(vals) / len(vals) if vals else None


# ---------------------------------------------------------------- toy engines
def honest(day_bars, history):
    """ORB on completed bars only: at bar i, uses bars 0..i and prior sessions."""
    out = []
    for sym, bars in day_bars.items():
        for i in range(9, 360):
            seen = bars[:i + 1]
            orh = max(b["h"] for b in seen[:5])
            base = baseline(history, sym, i)
            last = seen[-1]
            if last["c"] > orh and last["c"] > last["o"] and base and last["v"] >= 1.5 * base:
                out.append({"i": i, "sym": sym, "px": last["c"]})
    return sorted(out, key=lambda d: (d["i"], d["sym"]))


def cheat_day_high(day_bars, history):
    """Only buys names that will make a new high later in the day: reads the whole day."""
    keep = {s for s, b in day_bars.items() if max(x["h"] for x in b) > max(x["h"] for x in b[:60]) * 1.01}
    return [d for d in honest(day_bars, history) if d["sym"] in keep]


def cheat_next_bar(day_bars, history):
    """Skips a signal if the next bar closes lower: reads one minute ahead."""
    out = []
    for d in honest(day_bars, history):
        nxt = day_bars[d["sym"]][d["i"] + 1] if d["i"] + 1 < 390 else None
        if nxt and nxt["c"] >= d["px"]:
            out.append(d)
    return out


def compute_baseline_honest(history_by_day, day):
    prior = [d for d in sorted(history_by_day) if d < day][-20:]
    return {s: round(sum(history_by_day[d][s][100]["v"] for d in prior) / len(prior), 3) for s in SYMS}


def compute_baseline_cheat(history_by_day, day):
    """Includes the day itself in its own baseline."""
    days = [d for d in sorted(history_by_day) if d <= day][-20:]
    return {s: round(sum(history_by_day[d][s][100]["v"] for d in days) / len(days), 3) for s in SYMS}


def _inputs(market, day):
    prior = [d for d in DAYS if d < day][-20:]
    history = {s: [(d, market[d][s]) for d in prior] for s in SYMS}
    return market[day], history


CUTS = [30, 90, 200, 330]


# ---------------------------------------------------------------- the checks catch cheats
def test_honest_engine_passes(market):
    day_bars, history = _inputs(market, DAYS[-1])
    assert honest(day_bars, history), "the toy must produce signals, or it tests nothing"
    assert check_no_lookahead(honest, day_bars, history, CUTS) == []


@pytest.mark.parametrize("cheat", [cheat_day_high, cheat_next_bar], ids=["whole-day high", "next bar"])
def test_lookahead_is_caught(market, cheat):
    caught = False
    for day in DAYS[-6:]:
        day_bars, history = _inputs(market, day)
        if check_no_lookahead(cheat, day_bars, history, CUTS):
            caught = True
            break
    assert caught, "%s peeks at the future and must be caught" % cheat.__name__


def test_honest_baseline_is_isolated(market):
    assert check_history_isolation(compute_baseline_honest, market, DAYS[-3]) == []


def test_baseline_that_includes_today_is_caught(market):
    assert check_history_isolation(compute_baseline_cheat, market, DAYS[-3])


# ---------------------------------------------------------------- the gate refuses by construction
def _store(market):
    return {(s, d): bars for d, row in market.items() for s, bars in row.items()}


def test_gate_serves_only_completed_bars(market):
    feed = BlindFeed(_store(market), DAYS)
    ses = feed.session(DAYS[-1])
    ses.advance_to(10)
    bars = ses.bars("AAA")
    assert len(bars) == 10 and bars[-1]["i"] == 9          # bar 10 is still forming at minute 10
    with pytest.raises(LookaheadError):
        ses.bars("AAA", upto=11)
    with pytest.raises(LookaheadError):
        ses.day_bars("AAA")
    with pytest.raises(LookaheadError):
        ses.advance_to(5)


def test_gate_history_is_strictly_before_today(market):
    feed = BlindFeed(_store(market), DAYS)
    ses = feed.session(DAYS[-1])
    hist = ses.history("AAA", 20)
    assert len(hist) == 20 and all(d < DAYS[-1] for d, _ in hist)


def test_holdout_is_sealed_until_the_rules_hash_unseals_it(market, tmp_path):
    rules = tmp_path / "frozen_rules.json"
    rules.write_text('{"stop": 0.65}')
    from contract.blindfeed import rules_sha256
    sha = rules_sha256(rules)
    holdout = DAYS[-5]
    sealed = BlindFeed(_store(market), DAYS, holdout_start=holdout, frozen_rules_sha=sha)
    sealed.session(DAYS[-6])                                   # development window: fine
    with pytest.raises(HoldoutSealed):
        sealed.session(DAYS[-1])
    wrong = BlindFeed(_store(market), DAYS, holdout_start=holdout, frozen_rules_sha=sha, unseal_token="0" * 64)
    with pytest.raises(HoldoutSealed):
        wrong.session(DAYS[-1])
    opened = BlindFeed(_store(market), DAYS, holdout_start=holdout, frozen_rules_sha=sha, unseal_token=sha)
    assert opened.session(DAYS[-1]).day == DAYS[-1]


def test_an_engine_written_on_the_gate_cannot_cheat(market):
    """The same ORB as `honest`, driven minute by minute through the gate."""
    feed = BlindFeed(_store(market), DAYS)
    ses = feed.session(DAYS[-1])
    got = []
    for minute in range(10, 361):
        ses.advance_to(minute)
        for sym in SYMS:
            seen = ses.bars(sym)
            i = len(seen) - 1
            orh = max(b["h"] for b in seen[:5])
            base = baseline({sym: ses.history(sym, 20)}, sym, i)
            last = seen[-1]
            if last["c"] > orh and last["c"] > last["o"] and base and last["v"] >= 1.5 * base:
                got.append({"i": i, "sym": sym, "px": last["c"]})
    day_bars, history = _inputs(market, DAYS[-1])
    assert sorted(got, key=lambda d: (d["i"], d["sym"])) == honest(day_bars, history)
