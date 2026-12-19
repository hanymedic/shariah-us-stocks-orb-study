"""Implementation-agnostic no-lookahead checks (SPEC v02 §11.2).

They work on any replay engine, whatever its design, as long as it can be called as a function:

    run_day(day_bars, history) -> list of decisions, each a dict carrying "i", the index of the
                                  last completed bar the decision was made on

    compute(history_by_day, day) -> any value used on `day` (universe ranking, volume baseline)

check_no_lookahead replaces every bar after a cut minute T with noise and runs the day again.
Every decision made at or before T must come out identical. An engine that read anything after T,
directly or through a statistic computed over the whole day, gives a different answer.

check_history_isolation changes day D's data and every later day's, and checks the value used
on day D does not move.
"""
import copy
import json
import random


def _canon(rows):
    return [json.dumps(r, sort_keys=True, default=str) for r in rows]


def perturb_after(day_bars, cut, rng):
    """Copy of {symbol: bars} where every bar with index > cut is replaced by an unrelated walk."""
    out = {}
    for sym, bars in day_bars.items():
        rows = copy.deepcopy(bars)
        last = next((b["c"] for b in reversed(rows) if b["i"] <= cut), rows[0]["o"] if rows else 100.0)
        px = last
        for b in rows:
            if b["i"] > cut:
                step = rng.choice([-1, 1]) * rng.uniform(0.002, 0.03) * px
                o, c = px, max(0.01, px + step)
                b.update(o=round(o, 2), c=round(c, 2), h=round(max(o, c) * 1.004, 2),
                         l=round(min(o, c) * 0.996, 2), v=rng.randint(1, 50) * 1000)
                px = c
        out[sym] = rows
    return out


def check_no_lookahead(run_day, day_bars, history, cuts, seed=7, trials=2):
    """Returns a list of violations; empty means the engine passed."""
    base = run_day(copy.deepcopy(day_bars), copy.deepcopy(history))
    violations = []
    rng = random.Random(seed)
    for cut in cuts:
        expect = _canon([d for d in base if d["i"] <= cut])
        for k in range(trials):
            got_all = run_day(perturb_after(day_bars, cut, rng), copy.deepcopy(history))
            got = _canon([d for d in got_all if d["i"] <= cut])
            if got != expect:
                first = next((j for j, (a, b) in enumerate(zip(expect, got)) if a != b), min(len(expect), len(got)))
                violations.append({"cut": cut, "trial": k, "first_difference_at": first,
                                   "expected": expect[first] if first < len(expect) else None,
                                   "got": got[first] if first < len(got) else None})
                break
    return violations


def check_history_isolation(compute, history_by_day, day, seed=11):
    """history_by_day: {day: {symbol: bars}}. Changing `day` and later days must not change compute(..., day)."""
    base = compute(copy.deepcopy(history_by_day), day)
    rng = random.Random(seed)
    poisoned = copy.deepcopy(history_by_day)
    for d in poisoned:
        if d >= day:
            poisoned[d] = perturb_after(poisoned[d], -1, rng)
    got = compute(poisoned, day)
    return [] if json.dumps(base, sort_keys=True, default=str) == json.dumps(got, sort_keys=True, default=str) else [
        {"day": day, "expected": base, "got": got}]
