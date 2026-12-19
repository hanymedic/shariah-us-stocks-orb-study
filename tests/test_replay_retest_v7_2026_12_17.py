"""SPEC §8.8 and §11.15: V7, the retest-entry shadow of V4, and its paired report.

V7 waits, after each V4 signal, for one of the next five one-minute candles to dip at least a cent
under the opening-range high and close above it, then buys under V4's limit rules with V4's share
count and V4's stop. It changes the entry and nothing else, and it changes no book.
"""
import copy
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import cli                 # noqa: E402
from monday.replay import engine as R         # noqa: E402
from monday.replay import retest as T         # noqa: E402
from monday.replay import synth               # noqa: E402

DAY = "2025-02-03"
V4 = [b for b in B.BOOKS if b.name == "V4"][0]


def _fixture(seed=1):
    bars = synth.make_day(seed=seed, symbols=6, minutes=390, trend=0.0004, spike=3.0)
    hist = synth.make_history(days=20, symbols=6)
    rb = {s: 1.0 for s in bars if s != "QQQ"}
    return bars, hist, rb


def _run(bars, hist, rb, books=None, retest=True, policy="stop_first"):
    return R.simulate_day(DAY, bars, hist, qqq=bars["QQQ"], books=books or [V4], relvol_base=rb,
                          k=1.0, retest=retest, policy=policy)


def _with_retest(bars, hist, rb):
    """The fixture day, with the second candle after V4's first signal made into a retest."""
    first = _run(bars, hist, rb).retest_rows[0]
    b2 = copy.deepcopy(bars)
    j, lv = first["signal_i"] + 2, first["level"]
    bar = [b for b in b2[first["symbol"]] if b and b["i"] == j][0]
    bar.update(l=round(lv - 0.05, 2), c=round(lv + 0.03, 2), o=round(lv + 0.02, 2))
    bar["h"] = max(bar["h"], bar["c"], bar["o"])
    return b2, first


# ---------------------------------------------------------------- the touch rule

@pytest.mark.parametrize("low,close,want", [
    (99.99, 100.01, True),       # a cent under, closing above: the retest
    (100.00, 100.01, False),     # a low exactly at the level is not a touch (caveat 1)
    (99.995, 100.01, False),     # half a cent under is not a cent under
    (99.50, 100.00, False),      # a close at the level is not above it
    (99.50, 99.90, False),       # a close under the level is a break, not a retest
    (100.20, 100.40, False),     # never came back to the level
])
def test_the_touch_is_a_low_a_cent_under_and_a_close_above(low, close, want):
    assert T.touched({"l": low, "c": close}, 100.0) is want


def test_a_missing_bar_or_a_missing_level_is_never_a_touch():
    assert T.touched(None, 100.0) is False
    assert T.touched({"l": 99.0, "c": 101.0}, None) is False


def test_the_watch_reads_five_candles_then_gives_up():
    w = T.new_watch(DAY, "X", 10, 100.0, True, 50, 98.0)
    for i in range(11, 16):
        assert T.watching(w, i)
        assert T.see_candle(w, i, {"l": 100.5, "c": 101.0}) is False
    assert w["outcome"] == "no_retest"
    assert not T.watching(w, 16)
    assert len(w["candles"]) == 5


def test_a_missing_or_halted_candle_counts_among_the_five_and_cannot_be_the_retest():
    w = T.new_watch(DAY, "X", 10, 100.0, True, 50, 98.0)
    assert T.see_candle(w, 11, None) is False
    assert T.see_candle(w, 12, {"l": 99.0, "c": 100.5}, halted=True) is False
    assert w["missing_candles"] == 1 and w["halted_candles"] == 1
    assert T.see_candle(w, 13, {"l": 99.0, "c": 100.5}) is True
    assert w["touch_i"] == 13 and w["outcome"] is None


def test_a_missing_fifth_candle_still_ends_the_watch():
    w = T.new_watch(DAY, "X", 10, 100.0, True, 50, 98.0)
    for i in range(11, 15):
        T.see_candle(w, i, {"l": 101.0, "c": 101.5})
    T.see_candle(w, 15, None)
    assert w["outcome"] == "no_retest"


def test_the_exit_is_costed_as_every_book_trade_is():
    w = T.new_watch(DAY, "X", 10, 100.0, True, 100, 98.0)
    w.update(fill_price=100.10)
    T.close_out(w, 101.10, 300, "time")
    costs = 2 * B.COMMISSION_PER_SHARE * 100 + B.slip_cost(100.10, 100) + B.slip_cost(101.10, 100)
    assert w["gross"] == pytest.approx(100.0)
    assert w["costs"] == pytest.approx(costs)
    assert w["pnl"] == pytest.approx(100.0 - costs)


# ---------------------------------------------------------------- the engine

def test_v7_changes_no_book():
    bars, hist, rb = _fixture()
    books = [b for b in B.BOOKS]
    off = _run(bars, hist, rb, books=books, retest=False)
    on = _run(bars, hist, rb, books=books, retest=True)
    assert json.dumps(off.trades, sort_keys=True, default=str) == \
        json.dumps(on.trades, sort_keys=True, default=str)
    assert json.dumps(off.entries, sort_keys=True, default=str) == \
        json.dumps(on.entries, sort_keys=True, default=str)
    assert off.retest_rows == [] and off.retest is None
    assert on.retest == "V7"


def test_one_row_per_v4_signal_with_v4s_result_beside_it():
    bars, hist, rb = _fixture()
    res = _run(bars, hist, rb)
    v4_entries = [e for e in res.entries if e["book"] == "V4"]
    assert v4_entries and len(res.retest_rows) == len(v4_entries)
    assert [(w["symbol"], w["signal_i"]) for w in res.retest_rows] == \
        [(e["symbol"], e["i"]) for e in v4_entries]
    v4_total = sum(t["pnl"] for t in res.trades if t["book"] == "V4")
    assert sum(w["v4_pnl"] for w in res.retest_rows) == pytest.approx(v4_total)
    for w in res.retest_rows:
        assert w["outcome"] in T.OUTCOMES


def test_a_retest_fills_with_v4s_shares_and_v4s_stop_and_exits_by_the_flatten_or_the_stop():
    bars, hist, rb = _fixture()
    b2, first = _with_retest(bars, hist, rb)
    res = _run(b2, hist, rb)
    w = res.retest_rows[0]
    v4 = [t for t in res.trades if t["entry_id"] == w["v4_entry_id"]][0]
    assert w["outcome"] == "filled" and w["touch_i"] == first["signal_i"] + 2
    assert w["shares"] == int(v4["shares"]) and w["stop"] == v4["stop"]
    assert w["entry_minute"] == w["touch_i"] + 1
    assert w["limit"] == B.entry_limit(w["ask"], widened=V4.widened)["limit"]
    assert w["fill_price"] <= w["limit"] + 1e-9
    assert w["exit_kind"] in ("time", "stop", "quote-defect")
    costs = (2 * B.COMMISSION_PER_SHARE * w["shares"] + B.slip_cost(w["fill_price"], w["shares"])
             + B.slip_cost(w["exit"], w["shares"]))
    assert w["pnl"] == pytest.approx((w["exit"] - w["fill_price"]) * w["shares"] - costs)
    # the stored candles let anyone re-check the touch without the engine
    touch = [c for c in w["candles"] if c["i"] == w["touch_i"]][0]
    assert T.touched(touch, w["level"])
    assert not any(T.touched(c, w["level"]) for c in w["candles"] if c["i"] < w["touch_i"]
                   and not c.get("missing"))


def test_the_level_is_the_opening_range_high_of_the_first_five_candles():
    bars, hist, rb = _fixture()
    res = _run(bars, hist, rb)
    w = res.retest_rows[0]
    orh = max(b["h"] for b in bars[w["symbol"]] if b is not None and b["i"] <= 4)
    assert w["level"] == pytest.approx(orh)


def test_the_bound_run_carries_no_v7_and_the_cli_rides_the_official_run_only():
    src = open(os.path.join(ROOT, "monday", "replay", "cli.py")).read()
    assert 'retest=(meta.get("retest") == "V7")' in src
    assert "kw_bound = dict(kw, dump=None)" in src      # no retest key reaches the bound run


def test_the_shard_round_trip_keeps_the_v7_rows():
    bars, hist, rb = _fixture()
    res = _run(bars, hist, rb)
    doc = cli._dump([res], [res])
    path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "v7-shard-roundtrip.json")
    with open(path, "w") as f:
        json.dump(doc, f, default=str)
    back, _ = cli._load(path)
    assert back[0].retest == "V7"
    assert len(back[0].retest_rows) == len(res.retest_rows)
    os.remove(path)


def test_the_cli_refuses_v7_with_the_compounded_pass_and_the_merge():
    for extra in (["--compound"], ["--compound-pass"], ["--merge", "4"]):
        with pytest.raises(SystemExit):
            cli.main(["--retest-v7", "--out", "/tmp/never"] + extra)


# ---------------------------------------------------------------- the report

def _row(day, pnl, v4, outcome="filled", **kw):
    r = {"day": day, "pnl": pnl, "v4_pnl": v4, "outcome": outcome, "gross": pnl + 1.0,
         "costs": 1.0, "missing_candles": 0, "priced_without_quote": False, "quote_defect": False,
         "fill_price": 99.0 if outcome == "filled" else None, "v4_fill_price": 99.1}
    r.update(kw)
    return r


def test_a_skipped_signal_scores_zero_and_the_pairing_is_per_signal():
    rows = [_row("2024-01-02", 10.0, -5.0), _row("2024-01-02", 0.0, -20.0, outcome="no_retest"),
            _row("2024-01-03", -3.0, 4.0)]
    v4 = [{"_day": "2024-01-02", "pnl": -25.0}, {"_day": "2024-01-03", "pnl": 4.0}]
    f = T.window_figures(rows, v4, ["2024-01-02", "2024-01-03"])
    assert f["v7"]["total_usd"] == pytest.approx(7.0)
    assert f["v4"]["total_usd"] == pytest.approx(-21.0)
    assert f["v4_rows_match_trades"] is True
    assert f["paired"]["signals"] == 3
    assert f["paired"]["mean_diff_usd"] == pytest.approx((15.0 + 20.0 - 7.0) / 3, abs=1e-3)
    assert f["outcomes"] == {"filled": 2, "no_retest": 1}


def test_the_data_gaps_are_counted_and_their_union_is_not_double_counted():
    rows = [_row("2024-01-02", 0, 0, missing_candles=1, priced_without_quote=True),
            _row("2024-01-02", 0, 0, outcome="no_decision_quote"),
            _row("2024-01-02", 0, 0)]
    f = T.window_figures(rows, [], ["2024-01-02"])
    g = f["data_gaps"]
    assert g["missing_candle"]["count"] == 1 and g["no_decision_quote"]["count"] == 1
    assert g["exit_without_quote"]["count"] == 1
    assert g["any"]["count"] == 2 and g["any"]["pct"] == pytest.approx(66.67)


def test_the_drawdown_is_on_one_hundred_thousand_and_each_year_is_reported():
    c = T._curve(["2023-12-29", "2024-01-02", "2024-01-03"],
                 {"2023-12-29": 500.0, "2024-01-02": -1500.0, "2024-01-03": 200.0})
    assert c["by_year_usd"] == {"2023": 500.0, "2024": -1300.0}
    assert c["max_drawdown_usd"] == pytest.approx(1500.0)
    assert c["max_drawdown_pct"] == pytest.approx(1500.0 / 100500.0 * 100, abs=1e-3)


def test_the_success_test_needs_all_three():
    def fig(total, dev_mean, dev_t, hold_mean):
        return {"five_years": {"v7": {"total_usd": total}},
                "development": {"paired": {"mean_diff_usd": dev_mean, "t": dev_t}},
                "holdout": {"paired": {"mean_diff_usd": hold_mean, "t": None}}}
    assert T.verdict(fig(10.0, 2.0, 2.5, 1.0))["passes"] is True
    assert T.verdict(fig(-1.0, 2.0, 2.5, 1.0))["passes"] is False
    assert T.verdict(fig(10.0, 2.0, 1.9, 1.0))["passes"] is False
    assert T.verdict(fig(10.0, 2.0, 2.5, -1.0))["passes"] is False


def test_the_report_cli_reads_shards_and_refuses_shards_without_v7(tmp_path):
    rows = [_row("2024-01-02", 10.0, -5.0), _row("2025-12-15", -1.0, 2.0)]
    doc = {"meta": {"retest": "V7"},
           "results": [{"day": "2024-01-02", "retest_rows": [rows[0]],
                        "trades": [{"book": "V4", "pnl": -5.0}]},
                       {"day": "2025-12-15", "retest_rows": [rows[1]],
                        "trades": [{"book": "V4", "pnl": 2.0}]}]}
    (tmp_path / "shard-0.json").write_text(json.dumps(doc))
    assert T.main(["--shards", str(tmp_path), "--n", "1", "--holdout-start", "2025-12-12"]) == 0
    rep = json.loads((tmp_path / "v7-report.json").read_text())
    assert rep["development"]["signals"] == 1 and rep["holdout"]["signals"] == 1
    assert "already seen" in (tmp_path / "v7-report.md").read_text()
    doc["meta"] = {}
    (tmp_path / "shard-0.json").write_text(json.dumps(doc))
    with pytest.raises(SystemExit):
        T.main(["--shards", str(tmp_path), "--n", "1", "--holdout-start", "2025-12-12"])


def test_v4_is_checked_against_the_published_index(tmp_path):
    idx = {"days": [{"day": "2024-01-02", "books": {"V4": {"pnl": -5.0}}},
                    {"day": "2024-01-03", "books": {"V4": {"pnl": 3.0}}}]}
    p = tmp_path / "index.json"
    p.write_text(json.dumps(idx))
    v4 = [{"_day": "2024-01-02", "pnl": -5.0}, {"_day": "2024-01-03", "pnl": 3.004}]
    c = T.compare_index(v4, ["2024-01-02", "2024-01-03"], [str(p)])
    assert c["same"] is True and c["sessions_compared"] == 2
    v4[1]["pnl"] = 4.0
    c = T.compare_index(v4, ["2024-01-02", "2024-01-03"], [str(p)])
    assert c["same"] is False and c["first_differences"] == [("2024-01-03", 4.0, 3.0)]
