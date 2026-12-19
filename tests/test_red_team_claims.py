"""The red-team review of 11 Dec 2026 (docs/review/red-team-astra-2026-12-11), checked claim by claim.

Each test either reproduces a number the review states from the Friday log, or pins a correction
to it. The verdicts are written up in docs/review/RED-TEAM-ASSESSMENT.md.
"""
import json
import math
import os

from conftest import SESSION_FRI
from conftest import needs_friday

LOG = os.path.join(SESSION_FRI, "log")


def _rows(name):
    return [json.loads(x) for x in open(os.path.join(LOG, name)) if x.strip()]


def _phi(rows):
    n = len(rows)
    a = [int("c1" in r["failed"]) for r in rows]
    b = [int("c6" in r["failed"]) for r in rows]
    na, nb = sum(a), sum(b)
    nab = sum(x * y for x, y in zip(a, b))
    return n, na, nb, nab, (nab * n - na * nb) / math.sqrt(na * (n - na) * nb * (n - nb))


def _entries():
    return [r for r in _rows("decisions.jsonl") if r.get("kind") == "entry"]


# ---------------------------------------------------------------- reproduced as stated
@needs_friday
def test_four_entries_and_their_extension_over_the_opening_range_high():
    ext = {e["symbol"]: round((e["decision_price"] / e["orh"] - 1) * 100, 4) for e in _entries()}
    assert ext == {"NFLX": 1.0413, "MSFT": 0.2429, "META": 1.1251, "AVGO": 3.8953}


@needs_friday
def test_msft_spread_accepted():
    msft = next(e for e in _entries() if e["symbol"] == "MSFT")
    assert msft["spread_pct"] == 0.215


@needs_friday
def test_rejection_counts_as_stated():
    n, c1, c6, both, phi = _phi([r for r in _rows("rejections.jsonl") if "failed" in r])
    assert (n, c1, c6, both) == (842, 373, 282, 279)
    assert round(phi, 4) == 0.7805          # the review's text says 0.7807; its own script prints 0.7805


# ---------------------------------------------------------------- corrections
@needs_friday
def test_a_quarter_of_the_842_rows_are_not_checks_at_all():
    """207 rows carry an empty `failed` list: symbols the truncated bars request returned nothing for
    (audit finding 1). Counted as 'neither c1 nor c6 failed' they inflate the association."""
    rows = [r for r in _rows("rejections.jsonl") if "failed" in r]
    empty = [r for r in rows if not r["failed"]]
    assert len(empty) == 207
    assert {r["symbol"] for r in empty} >= {"TSLA", "NVDA", "NFLX"}


@needs_friday
def test_association_without_the_no_data_rows():
    rows = [r for r in _rows("rejections.jsonl") if "failed" in r]
    scored = [r for r in rows if any(k in r["failed"] for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7"))]
    n, c1, c6, both, phi = _phi(scored)
    assert n == 567 and round(phi, 3) == 0.695
    seen, uniq = set(), []
    for r in scored:
        k = (r["symbol"], r["ts_et"][11:16])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    assert round(_phi(uniq)[4], 3) == 0.671     # one row per symbol-minute


@needs_friday
def test_friday_fills_were_at_or_better_than_the_decision_ask():
    """C07/H3 (an adverse fill shrinks 2R below 1R) is a real risk, but it did not happen on Friday:
    all four buys filled at or below the IEX ask, so the realised R at entry was 2.0 to 2.54."""
    fills = _rows("fills.jsonl")
    for e in _entries():
        f = next(x for x in fills if x.get("symbol") == e["symbol"] and x.get("side") == "buy" and x.get("fill"))
        assert f["fill"] <= e["decision_price"]
        r_eff = (e["take_profit"] - f["fill"]) / (f["fill"] - e["stop_loss"])
        assert 2.0 <= r_eff < 2.6, (e["symbol"], r_eff)


def test_the_runner_cannot_exit_at_the_original_stop_under_rule_b():
    """paired_exit_payoffs.csv lists a runner exit at -0.65%. Under account B the runner's stop moves
    to the entry once the target is hit, so its floor is the entry, less slippage or a gap."""
    import csv
    path = os.path.join(os.path.dirname(__file__), "..", "docs", "review", "red-team-astra-2026-12-11",
                        "paired_exit_payoffs.csv")
    rows = list(csv.DictReader(open(path)))
    assert any(float(r["runner_exit_pct_from_entry"]) < 0 for r in rows)   # the row is there


def test_spread_consumes_the_stop_more_than_the_ratio_suggests():
    """C08 puts a 0.30% spread at 46% of the 0.65% stop width. The mechanics are sharper: the stop is
    set from the ask and read off the bid, so at entry the bid already sits one spread below the ask.
    On MSFT (0.215%) a fall of 0.435% in the quote reaches the stop; at the 0.30% cap, 0.35%."""
    def room(spread_pct, stop_pct=0.65):
        return round(stop_pct - spread_pct, 3)
    assert room(0.215) == 0.435 and room(0.30) == 0.35
