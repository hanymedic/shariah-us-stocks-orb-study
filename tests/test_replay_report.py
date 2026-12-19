"""The replay report: ambiguous-minute bound, R beside dollars, both curves (items 15e, 15f, 5)."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as R         # noqa: E402
from monday.replay import report as RPT       # noqa: E402
from monday.replay import synth               # noqa: E402

DAY = "2025-01-30"


def _res(day, trades, entries, ambiguous=0):
    r = R.DayResult(day)
    r.trades = trades
    r.entries = entries
    r.ambiguous = ambiguous
    return r


def _trade(book="V0", pnl=130.0, risk=130.0, amb=False, day=None, entry=100.0, exit=101.3, shares=200):
    return {"book": book, "symbol": "AAA", "entry": entry, "exit": exit, "shares": shares,
            "pnl": pnl, "risk": risk, "r": pnl / risk, "kind": "target", "ambiguous": amb,
            "offset_cents": 2.0, "offset_bps": 2.0, "offset_over_r": 0.03, "below_33_33": False,
            "entry_minute": 10, "exit_minute": 20}


def _entry(book="V0", filled=True, limit=100.02, ask=100.0, ret=None):
    return {"book": book, "symbol": "AAA", "i": 10, "ask": ask, "limit": limit,
            "offset": limit - ask, "offset_cents": round((limit - ask) * 100, 4),
            "offset_bps": (limit - ask) / ask * 1e4, "below_33_33": ask < 33.33,
            "filled": filled, "returned_within_60s": ret}


def test_the_ambiguous_minute_bound_sits_beside_the_official_figure():
    official = _res("2025-01-02", [_trade(pnl=130.0), _trade(pnl=-65.0, amb=True)],
                    [_entry()], ambiguous=1)
    bound = _res("2025-01-02", [_trade(pnl=130.0), _trade(pnl=130.0, amb=True)], [_entry()],
                 ambiguous=1)
    doc = RPT.build([official], [bound])
    a = doc["ambiguous"]
    assert a["trades"] == 1 and a["share_of_trades_pct"] == pytest.approx(50.0)
    assert a["official_policy"] == "stop_first"
    assert a["official_pnl"] == pytest.approx(65.0)
    assert a["target_first_pnl"] == pytest.approx(260.0)
    assert a["gap_pnl"] == pytest.approx(195.0)      # the measured bias toward loss


def test_every_book_reports_r_beside_dollars_and_dollars_at_risk():
    trades = [_trade("V0", 130.0, 130.0), _trade("V2", 260.0, 260.0)]
    entries = [_entry("V0"), _entry("V2")]
    doc = RPT.build([_res("2025-01-02", trades, entries)])
    for b in ("V0", "V2"):
        s = doc["books_summary"][b]
        assert s["pnl"] is not None and s["r_mean"] is not None and s["risk_mean"] is not None
    assert doc["books_summary"]["V2"]["risk_mean"] > doc["books_summary"]["V0"]["risk_mean"]


def test_both_curves_are_published_and_labelled():
    days = [_res(d, [_trade("V0", pnl=p)], [_entry()])
            for d, p in zip(("2025-01-02", "2025-01-03", "2025-01-06"), (1000.0, -500.0, 750.0))]
    doc = RPT.build(days, meta={"first_day": "2025-01-02", "last_day": "2025-01-06"})
    c = doc["curves"]["V0"]
    assert c["days"] == 3
    assert c["independent_final"] == pytest.approx(100000 + 1250.0)
    # A2B-52: without the second replay there is no compounded account to publish, and the row says so.
    # It used to carry the scaled estimate here, which is why this assertion is on the status and not
    # only on the number: a None that no one labels is as misleading as a wrong figure.
    assert c["compounded_final"] is None
    assert c["compounded_status"] == "not measured"
    assert c["scaled_on_start_final"] == pytest.approx(100000.0 * 1.01 * 0.995 * 1.0075)
    md = RPT.render(doc)
    assert "not the verdict" in md
    assert "Survivor bias" in md
    assert "path-dependent" in md
    assert "target-first figure bounds" in md


def test_offsets_below_33_33_are_counted_with_their_own_mean_bps():
    entries = [_entry(limit=10.01, ask=10.0), _entry(limit=100.02, ask=100.0)]
    doc = RPT.build([_res("2025-01-02", [_trade(), _trade()], entries)])
    s = doc["books_summary"]["V0"]
    assert s["below_33_33"] == 1
    assert s["below_33_33_share_pct"] == pytest.approx(50.0)
    assert s["below_33_33_bps"] == pytest.approx(10.0)
    assert s["above_33_33_bps"] == pytest.approx(2.0)


# ---------------------------------------------------------------- the item-23 difference, measured
def test_buying_the_ask_fills_a_trade_the_limit_rule_could_not_get():
    """A constructed mechanism check: the ask runs and never returns to the limit."""
    day_bars = synth.make_day(seed=5, symbols=1)
    history = synth.make_history(days=20, symbols=1)
    sym = "SYM00"
    lat = R.DECISION_LATENCY_S
    tape = {(sym, DAY): {}}
    p0 = day_bars[sym][0]["o"]
    for b in day_bars[sym]:
        # the decision is at the bar close plus the latency; the ask there is A, and from that moment
        # the ask only rises, so the limit (A plus the offset) is never touched again
        at = (b["i"] + 1) * 60.0 + lat
        a = p0 * (1 + 0.001 * b["i"])
        events = [(at - 0.5, a * 0.9995, a, a)]
        # EA-20: the ask runs past the limit 0.2 s after the decision, before the order reaches the
        # broker, so the standing quote on arrival is already above the limit
        events += [(at + 0.2 + k, (a * 1.002) * 0.999, a * 1.002, a * 1.002) for k in range(10)]
        # filed under the minute the events print in, which is the minute the order rests in
        tape[(sym, DAY)][b["i"] + 1] = synth._Path(events)
    limit_run = R.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                               books=[B.BookSpec("V0")])
    ask_run = R.simulate_day(DAY, day_bars, history, tape=tape, qqq=day_bars["QQQ"],
                             books=[B.BookSpec("V0")], fill_model="ask")
    assert limit_run.entries, "the day must produce entry attempts"
    assert not [e for e in limit_run.entries if e["filled"]]
    assert [e for e in ask_run.entries if e["filled"]]


def _res_day(day, trades, entries=()):
    r = R.DayResult(day)
    r.trades, r.entries, r.ambiguous = list(trades), list(entries), 0
    r.decisions = []
    return r


def test_each_year_is_the_sum_of_its_daily_figures():
    days = [_res_day("2024-06-03", [_trade("V0", pnl=1000.0)]),
            _res_day("2024-06-04", [_trade("V0", pnl=-400.0)]),
            _res_day("2025-03-03", [_trade("V0", pnl=500.0)])]
    doc = RPT.build(days, meta={"data_source": "sip"})
    y = doc["years"]["by_book"]["V0"]
    assert doc["years"]["years"] == ["2024", "2025"]
    assert y["2024"]["pnl"] == 600.0 and y["2024"]["pct"] == pytest.approx(0.6)
    assert y["2024"]["sessions"] == 2 and y["2025"]["sessions"] == 1
    total = sum(r["pnl"] for r in doc["years"]["by_book"]["V0"].values())
    assert total == doc["books_summary"]["V0"]["pnl"]          # the year figures sum to the total


def test_the_ranking_names_a_leader_only_when_the_bands_are_separated():
    # V0 wins every day by a wide, steady margin: separated
    days = []
    for n in range(6):
        days.append(_res_day("2024-06-%02d" % (3 + n),
                             [_trade("V0", pnl=1000.0), _trade("V1", pnl=10.0)]))
    doc = RPT.build(days, meta={"data_source": "sip"})
    v = doc["ranking"]["verdict"]
    assert v["leader"] == "V0" and v["separated"] is True


def test_overlapping_bands_are_reported_as_tied_not_as_a_winner():
    # two books whose daily results interleave: their bands overlap
    days = []
    for n in range(6):
        a = 1000.0 if n % 2 == 0 else -500.0
        b = 1000.0 if n % 2 == 1 else -500.0
        days.append(_res_day("2024-06-%02d" % (3 + n),
                             [_trade("V0", pnl=a), _trade("V1", pnl=b)]))
    doc = RPT.build(days, meta={"data_source": "sip"})
    v = doc["ranking"]["verdict"]
    assert v["separated"] is False and v["tied_with"]
    md = RPT.render(doc)
    assert "Tied:" in md and "No winner is named" in md


def test_the_index_carries_a_years_array_for_the_dashboard():
    import json
    import tempfile
    days = [_res_day("2024-06-03", [_trade("V0", pnl=1000.0)], [_entry("V0")]),
            _res_day("2025-06-03", [_trade("V0", pnl=500.0)], [_entry("V0")])]
    from monday.replay import index as IDX
    doc = IDX.build(days, meta={"data_source": "sip"}, declared=["V0"])
    assert [y["year"] for y in doc["years"]] == ["2024", "2025"]
    row = doc["years"][0]["books"]["V0"]
    assert row["pnl"] == 1000.0 and row["pct"] == 1.0 and row["trades"] == 1 and row["wins"] == 1
    assert doc["years"][0]["sessions"] == 1


# ---------------------------------------------------------------- the §11.5 checklist, pinned
REQUIRED_115 = [
    # (the §11.5 line, a phrase the rendered report must contain to answer it)
    ("primary figure", "The primary figure is the after-cost return on the $100,000-per-day basis"),
    ("compounded curve", "compounded max DD %"),
    ("deepest drawdown as its own figure", "compounded max DD $"),
    ("R per trade per book", "| book / account | trades | win% | mean win $ | mean loss $ | mean win R | mean loss R |"),
    ("mean dollars at risk", "mean $ at risk"),
    ("costs as their own line", "## Costs, as their own line (§11.5)"),
    ("before and after costs", "before costs % | after costs %"),
    ("exit classes of §7", "## Exit classes (§7, §11.5)"),
    ("QQQ full return and on the actual deployment", "## QQQ over the same sessions (§11.5)"),
    ("development and holdout apart", "**Sessions: 1 replayed"),
    ("splits applied (§13.8)", "## Splits applied (§2, §13.8)"),
    ("ambiguous minute count and bound", "## Ambiguous minutes (§11.3, per book)"),
]


def test_every_line_of_115_is_answered_in_the_rendered_report():
    """The checklist in docs/REPORT-CHECKLIST-2026-12-12.md, pinned so it cannot rot silently."""
    doc = RPT.build([_res("2025-01-02", [_trade()], [_entry()])],
                    meta={"data_source": "sip", "splits": "applied", "splits_applied": [],
                          "sessions_run": 1, "tradable_sessions": 1, "warmup_sessions": 0,
                          "qqq_daily_returns": {"2025-01-02": 0.01}})
    md = RPT.render(doc)
    missing = [(line, phrase) for line, phrase in REQUIRED_115 if phrase not in md]
    assert not missing, missing
    # every §7 exit class is printed even when it never happened
    for cls in RPT.EXIT_CLASSES:
        assert "| %s |" % cls in md, cls


def test_the_report_states_eligible_sessions_apart_from_sessions_with_a_trade():
    """the owner's distinction: eligible sessions are the evidence and a check; sessions with a trade are a
    result, and a strategy that correctly does nothing on a day is not a missing day."""
    r = R.DayResult("2025-01-02")
    r.trades, r.entries, r.decisions = [], [], []
    doc = RPT.build([r], meta={"data_source": "sip", "sessions_run": 1004,
                               "tradable_sessions": 984, "warmup_sessions": 20,
                               "first_tradable_day": "2022-01-12"})
    md = RPT.render(doc)
    line = [l for l in md.split("\n") if l.startswith("**Sessions:")][0]
    assert "984 eligible" in line
    assert "in which a trade actually happened" in line
    assert "a result and not a check" in line


def test_the_report_says_at_the_top_that_the_tape_carries_no_last_trade():
    """the owner's decision, 2026-12-12: one line at the top, so the field is never read as a data fault."""
    doc = RPT.build([_res("2025-01-02", [_trade()], [_entry()])],
                    meta={"data_source": "sip", "splits": "applied", "splits_applied": []})
    md = RPT.render(doc)
    head = md.split("**Decision timing:**")[0]
    assert "**The tape carries no last trade.**" in head
    assert "not available in replay" in head
    assert "not a data fault" in head and "audit-only" in head
    # a tape that does carry the field drops the sentence rather than printing a false one
    doc = RPT.build([_res("2025-01-02", [_trade()], [_entry()])],
                    meta={"data_source": "sip", "tape_has_last_trade": True})
    assert "The tape carries no last trade" not in RPT.render(doc)
    # and a synthetic run makes no claim about the SIP tape
    doc = RPT.build([_res("2025-01-02", [_trade()], [_entry()])], meta={"synthetic": True})
    assert "The tape carries no last trade" not in RPT.render(doc)


def test_the_header_names_both_trees_the_seal_and_the_checklist():
    """The provenance line: a reader must be able to tell which tree a figure came from."""
    from monday.replay import report as R
    meta = {"trees": {"replay": {"commit": "abcdef1234567890", "dirty": 0},
                      "live": {"commit": "1234567890abcdef", "dirty": 2}},
            "seal": {"rules_sha256": "f" * 64, "holdout_start": "2025-12-12"}}
    text = R._trees_and_seal(meta)
    assert "replay tree abcdef123456" in text
    assert "live tree 1234567890ab (2 uncommitted change(s))" in text
    assert "frozen rules sha256 " + "f" * 16 in text
    assert "holdout from 2025-12-12" in text
    assert "docs/REPORT-CHECKLIST-2026-12-12.md" in text


def test_the_header_says_so_when_a_tree_or_a_seal_was_not_recorded():
    from monday.replay import report as R
    text = R._trees_and_seal({})
    assert "replay tree not recorded" in text and "live tree not recorded" in text
    assert "no seal recorded" in text and "no boundary declared" in text


def test_tree_commits_reads_the_running_tree():
    from monday.replay import cli as C
    got = C.tree_commits()
    # 4c: the tree sha travels with the commit, because two trees can share a commit message
    assert set(got) == {"commit", "tree", "dirty"}
    assert got["commit"] is None or len(got["commit"]) == 40
    assert got["tree"] is None or len(got["tree"]) == 40


def test_the_report_counts_how_stops_and_targets_were_priced():
    """The gap exposure as a table: n and the mean result of each pricing group."""
    from monday.replay import report as R
    trades = [
        {"book": "V0", "kind": "stop", "fill_source": "open", "pnl": -65.0, "r": -1.0},
        {"book": "V0", "kind": "stop", "fill_source": "open", "pnl": -70.0, "r": -1.05},
        {"book": "V0", "kind": "stop", "fill_source": "bid", "pnl": -60.0, "r": -0.95},
        {"book": "V0", "kind": "target", "fill_source": "target", "pnl": 130.0, "r": 2.0},
        {"book": "V0", "kind": "target", "fill_source": "open", "pnl": 150.0, "r": 2.2},
        {"book": "V0", "kind": "close_below_ema9", "fill_source": "bid", "pnl": 10.0, "r": 0.1},
    ]
    rows = R.fill_source_rows(trades)
    got = {(r["group"], r["fill_source"]): (r["n"], r["mean_pnl"]) for r in rows}
    assert got[("stop", "open")] == (2, -67.5)
    assert got[("stop", "bid")] == (1, -60.0)
    assert got[("target", "target")] == (1, 130.0)
    assert got[("target", "open")] == (1, 150.0)
    assert ("stop", "bid") in got and len(rows) == 4       # a candle exit is not a stop or a target


def test_the_report_prints_which_latency_figure_it_used():
    """SPEC §4: the report prints which figure it used; §10: a measured median replaces it later."""
    from monday.replay import report as R
    meta = {"latency_s": 2.0,
            "latency_source": "the sealed rules: execution.decision_latency_declared_sec"}
    doc = RPT.build([_res("2025-01-02", [_trade()], [_entry()])], meta=meta)
    line = [l for l in RPT.render(doc).split("\n") if "Decision timing" in l]
    assert line and "2.0 s of latency" in line[0] and "sealed rules" in line[0]
    assert "measured median" in line[0]
