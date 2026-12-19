"""17 December, before the repository goes public: the external check's items 1 to 4 and the pool.

WINALL (item 1): the report's win rate and profit factor leave quote-defect trades out (MR6, §7.12),
and in a window where most exits are quote-defect flattens that reads far off the book's result. The
totals now carry the same two figures over every entry, and the study prints those.
Hand check, three trades: target +130, stop -91, quote-defect flatten +60.
    averaged (MR6): 1 win of 2 = 50%; over all entries: 2 of 3 = 66.67%, PF (130 + 60) / 91 = 2.088.

NOQB (item 3): account B's stops and breakeven runners priced at the level never carried
priced_without_quote, so the report counted none for B. They carry it now, by account A's test.

NOQ, POOL (items 2 and 4, and the owner's message of 16:29Z): the study names the no-quote column for
what it counts, puts the no-quote exits in its missing-data section, and ends with the 190-name pool.
"""
import os

import pytest

from monday.replay import books as BK
from monday.replay import report as RPT
from monday.replay import study

from tests.test_replay_study_2026_12_17 import _alt, _run


def _t(kind, pnl):
    return {"book": "V0", "symbol": "AAA", "kind": kind, "pnl": pnl, "risk": 130.0, "r": pnl / 130.0,
            "gross": pnl, "costs": {"commission": 0.0, "slippage": 0.0}, "offset_over_r": 0.0}


def test_win_rate_and_profit_factor_over_every_entry():
    s = RPT.book_summary([_t("target", 130.0), _t("stop", -91.0), _t("quote-defect", 60.0)], [], "V0")
    assert s["win_rate_pct"] == pytest.approx(50.0)            # MR6 unchanged
    assert (s["wins_all"], s["losses_all"]) == (2, 1)
    assert s["win_rate_all_pct"] == pytest.approx(200.0 / 3)
    assert s["gross_win_all_usd"] / s["gross_loss_all_usd"] == pytest.approx(190.0 / 91.0)


POS = {"entry": 100.0, "stop": 99.35, "target": 101.30, "floor": None, "trail": None}
STOP_BAR = {"i": 5, "o": 99.80, "h": 99.90, "l": 99.20, "c": 99.30}


def _b_pos():
    return dict(POS, shares=10, b={"h1": 5, "h2": 5, "h1_open": True, "h2_open": True})


def test_b_stop_at_the_level_without_a_quote_is_counted_like_a():
    b = BK.b_exits_for_bar(STOP_BAR, _b_pos(), 5, {"bid": None, "quote_defect": "no quote",
                                                   "policy": "stop_first"})
    a = BK.exit_for_bar(STOP_BAR, dict(POS), "stop_first", bid=None, quote_defect=True)
    assert b[0]["kind"] == "stop" and b[0]["fill_source"] == "level"
    assert b[0]["priced_without_quote"] is True and a["priced_without_quote"] is True


def test_b_stop_on_a_usable_bid_is_not_counted():
    b = BK.b_exits_for_bar(STOP_BAR, _b_pos(), 5, {"bid": 99.30, "policy": "stop_first"})
    assert b[0]["kind"] == "stop" and b[0]["priced_without_quote"] is False


def test_the_study_says_what_its_rates_cover_and_ends_with_the_pool(tmp_path):
    _out, to, doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, -200.0))
    md = open(os.path.join(to, "study.md")).read()
    # the hand-made report has no all-entry figures, so the study says which entries it used
    assert "Win rate and profit factor are over entries without a quote-defect exit" in md
    assert "exits without a usable quote:**" in md
    assert "Stops and targets priced at the level, no quote" in md
    assert "## 15. Appendix: the 190-stock pool" in md
    assert len(doc["pool"]["names"]) == 190
    assert "| 1 | NVDA | Nvidia Corp |" in md
    tickers = {r["ticker"] for r in doc["pool"]["names"]}
    assert len(tickers) == 190 and "GOOGL" in tickers


def test_the_study_uses_the_all_entry_rates_when_the_report_has_them(tmp_path):
    rep = {"books_totals": {"V0": {"trades": 3, "wins": 1, "losses": 1, "win_rate_pct": 50.0,
                                   "mean_win_usd": 130.0, "mean_loss_usd": -91.0,
                                   "win_rate_all_pct": 200.0 / 3, "gross_win_all_usd": 190.0,
                                   "gross_loss_all_usd": 91.0, "quote_defect_excluded": 1}},
           "curves": {}}
    idx = {"days": [{"day": "2022-01-03", "books": {"V0": {"pnl": 99.0}}}]}
    f = study.window_figures(rep, idx, "V0")
    assert f["win_rate_pct"] == pytest.approx(66.7)
    assert f["profit_factor"] == pytest.approx(2.09)
    assert f["rates_over"] == "all entries" and f["quote_defect_trades"] == 1
