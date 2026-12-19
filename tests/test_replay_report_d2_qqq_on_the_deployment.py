"""D2 (the owner's decision of 15 December 2026, decision 34): QQQ on the actual deployment.

The books are flat overnight and every session starts from $100,000 (§11.9's primary figure), so the
benchmark set against a book is QQQ's OPEN-TO-CLOSE move of each session, times that book's mean
intraday share at market that session, and the sessions are SUMMED on the $100,000-a-day basis.
The full return (last close over first open, overnight gaps included) stays as §11.9 defines it.

Hand check, three sessions:
    session 1: open 100.00, close 103.00   -> open to close +3%,  deployment 40% -> +1.2%
    session 2: open 104.00 (a gap up), close 101.92 -> open to close -2%, deployment 20% -> -0.4%
    session 3: open 101.00, close 102.01   -> open to close +1%,  deployment 0%  -> 0
    on the deployment: 1.2% - 0.4% + 0 = +0.800%, which is $800.00 on $100,000.
    full return: 102.01 / 100.00 - 1 = +2.010% (unchanged).
The old figure compounded the close-to-close moves (the first from its open):
    session 1 103 / 100 - 1 = +3%; session 2 101.92 / 103 - 1 = -1.04854%; session 3 102.01 / 101.92 - 1
    = +0.08830%: (1 + 0.012)(1 - 0.0020971)(1 + 0) - 1 = +0.9878%, which is not 0.800%.
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import cli as C       # noqa: E402
from monday.replay import engine as R    # noqa: E402
from monday.replay import report as RPT  # noqa: E402

DAYS = ["2025-03-03", "2025-03-04", "2025-03-05"]
OPENS = [100.00, 104.00, 101.00]
CLOSES = [103.00, 101.92, 102.01]
DEPLOY = [0.4, 0.2, 0.0]


def _meta():
    meta = {}
    for d, o, c in zip(DAYS, OPENS, CLOSES):
        C.note_qqq_day(meta, d, [{"i": 0, "o": o, "c": o}, {"i": 1, "o": o, "c": c}])
    meta["deployment"] = {"V0": dict(zip(DAYS, DEPLOY))}
    return meta


def test_the_deployed_figure_is_open_to_close_summed():
    q = RPT.qqq_block(_meta(), ["V0"])
    x = q["per_book"]["V0"]
    assert x["deployed_return_pct"] == pytest.approx(0.800, abs=1e-9), x
    assert x["deployed_return_usd"] == pytest.approx(800.00, abs=1e-6), x
    assert x["mean_deployment_pct"] == pytest.approx(20.0)
    # the full return is unchanged: last close over first open, gaps included
    assert q["full_return_pct"] == pytest.approx(2.01, abs=1e-9)
    # and the old figure, close to close and compounded, is a different number
    c2c = [CLOSES[0] / OPENS[0] - 1.0, CLOSES[1] / CLOSES[0] - 1.0, CLOSES[2] / CLOSES[1] - 1.0]
    old = 1.0
    for r, f in zip(c2c, DEPLOY):
        old *= 1.0 + r * f
    old = (old - 1.0) * 100.0
    assert old == pytest.approx(0.9878, abs=1e-4)
    assert abs(x["deployed_return_pct"] - old) > 0.18


def _trade(pnl):
    return {"book": "V0", "symbol": "AAA", "entry": 100.0, "exit": 101.3, "shares": 200,
            "pnl": pnl, "risk": 130.0, "r": pnl / 130.0, "kind": "target", "ambiguous": False,
            "offset_cents": 2.0, "offset_bps": 2.0, "offset_over_r": 0.03, "below_33_33": False,
            "entry_minute": 10, "exit_minute": 20}


def test_the_report_states_the_basis():
    results = [R.DayResult(d) for d in DAYS]
    results[0].trades = [_trade(130.0)]
    meta = _meta()
    doc = RPT.build(results, meta=meta)
    md = RPT.render(doc)
    assert "open to close" in md and "summed" in md, md
    assert "800.00" in md


def test_without_session_opens_the_deployed_figure_is_not_invented():
    """A meta that holds only close-to-close moves cannot give the open-to-close figure."""
    meta = {"qqq_daily_returns": dict(zip(DAYS, (0.03, -0.02, 0.01))), "qqq_first_open": 100.0,
            "qqq_last_close": 102.01, "deployment": {"V0": dict(zip(DAYS, DEPLOY))}}
    x = RPT.qqq_block(meta, ["V0"])["per_book"]["V0"]
    assert x["deployed_return_pct"] is None and x["deployed_return_usd"] is None, x


def test_after_the_unseal_each_part_sums_its_own_sessions():
    meta = _meta()
    meta["holdout_start"] = DAYS[1]
    results = [R.DayResult(d) for d in DAYS]
    dev = C._part_meta(meta, results[:1], "development", 2)
    hold = C._part_meta(meta, results[1:], "holdout", 1)
    assert RPT.qqq_block(dev, ["V0"])["per_book"]["V0"]["deployed_return_pct"] == pytest.approx(1.2)
    assert RPT.qqq_block(hold, ["V0"])["per_book"]["V0"]["deployed_return_pct"] == pytest.approx(-0.4)
    # the parts' QQQ series hold their own sessions only, even when only the series was kept
    bare = {k: v for k, v in meta.items() if k not in ("qqq_opens", "qqq_closes")}
    hold2 = C._part_meta(bare, results[1:], "holdout", 1)
    assert sorted(hold2.get("qqq_session_returns") or {}) == DAYS[1:]
    assert sorted(hold2.get("qqq_daily_returns") or {}) == DAYS[1:]
