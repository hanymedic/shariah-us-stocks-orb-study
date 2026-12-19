"""EA-64 row 12: one authority for which book a name is in - the universe lock's lists.

`shadow.is_shadow` answered from the rank window (101-190) while `universe.rank_pool` put the top 100
MEASURED names in tradeable and everything else in shadow. On a day that cannot fill 100 measured names
the two disagree: an unmeasured name at rank 45 is in the lock's shadow list and the rank test calls it
tradable, so it is in neither book - not traded, not measured.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if os.path.join(ROOT, "tests") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "tests"))

from monday import shadow as shadowbook       # noqa: E402
from monday import universe                   # noqa: E402

CFG = {"position_pct": 10.0, "max_invested_pct": 40.0, "max_positions": 2}


def _pool(n=190):
    return [{"ticker": "T%03d" % i} for i in range(1, n + 1)]


def test_a_day_that_cannot_fill_a_hundred_measured_names_has_one_authority(tmp_path):
    # forty measured names, ranked 1..40; every other name is unmeasured and lands after them
    traded = {"T%03d" % i: 1e6 - i for i in range(1, 41)}
    ranked = universe.rank_pool(_pool(), traded, 100, 190)
    shadow_tickers = {t for _r, t in [(p["liquidity_rank"], p["ticker"]) for p in ranked["shadow"]]}
    tradeable_tickers = {p["ticker"] for p in ranked["tradeable"]}
    assert len(tradeable_tickers) == 40, len(tradeable_tickers)

    # a name the lock put in shadow whose rank is inside the old tradable window
    # the best-ranked of them, ties by name: a set's order depends on the hash seed, so picking the
    # first of it made this test pass or fail by PYTHONHASHSEED
    ranks = {p["ticker"]: p["liquidity_rank"] for p in ranked["ranked"]}
    sym = min(shadow_tickers, key=lambda t: (ranks[t], t))
    assert ranks[sym] <= 100, ranks[sym]
    assert shadowbook.is_shadow(ranks, sym) is False, "the fixture must show the disagreement"

    log = lambda name, rec: None
    book = shadowbook.ShadowBook(ranks, CFG, log, lambda s: s, lambda d=None: "t",
                                 shadow_names=shadow_tickers)
    assert book.is_shadow(sym) is True, "the book must follow the lock's list, not the rank window"
    # and a name the lock called tradeable is not the shadow book's, whatever its rank
    tradable_sym = sorted(tradeable_tickers)[0]
    assert book.is_shadow(tradable_sym) is False

    # without a lock the book falls back to the rank window, which is what the older tests exercise
    fallback = shadowbook.ShadowBook(ranks, CFG, log, lambda s: s, lambda d=None: "t")
    assert fallback.is_shadow(sym) is False
