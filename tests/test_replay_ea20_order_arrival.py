"""EA-20: an entry order meets the quote standing when the broker has it.

The owner's decision of 13 Dec 2026. Live, a marketable limit fills at once on the market it finds
when it arrives; the replay used to wait for a NEW quote after the send, so a quiet name with no
update in ten seconds was a missed trade the live account would have bought. Now the order arrives
`arrival_s` after the decision (a pre-declared 0.5 s until live measures it, never zero by default),
fills on the standing ask when that ask is at or under the limit, rests on the asks that follow when
the ask ran past the limit during the delay, and is cancelled when its ten seconds end. Each entry
says which happened, and the run can be repeated at 0, 0.25 and 0.5 s and compared.
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import books as B          # noqa: E402
from monday.replay import engine as R         # noqa: E402
from monday.replay import quote_source as Q   # noqa: E402

SEND = 662.0            # bar 10's close plus the declared 2 s


def _path(events):
    return Q.RecordedPath(events, None)


def test_the_headline_delay_is_half_a_second_and_never_zero_by_default():
    assert R.ORDER_ARRIVAL_S == 0.5
    assert R.ORDER_ARRIVAL_SENSITIVITY_S == (0.0, 0.25, 0.5)
    assert "not a measurement" in R.ORDER_ARRIVAL_SOURCE


def test_a_quiet_name_fills_on_the_standing_ask_on_arrival():
    """No quote update for the whole ten seconds: live buys at the ask it finds; so does the replay."""
    lim = B.entry_limit(100.00)["limit"]
    quiet = _path([(675.0, 99.98, 100.00, None)])      # the next update is 13 s after the send
    rec = B.rest_against_path(quiet, lim, SEND, 10.0, arrival_s=0.5, prior_ask=100.00)
    assert rec["filled"] and rec["fill_how"] == "on_arrival"
    assert rec["fill_price"] == pytest.approx(100.00) and rec["fill_t"] == pytest.approx(662.5)
    assert rec["ask_at_arrival"] == pytest.approx(100.00)


def test_an_ask_that_runs_past_the_limit_during_the_delay_makes_the_order_wait():
    lim = B.entry_limit(100.00)["limit"]               # 100.02
    ran = _path([(662.2, 100.08, 100.10, None),         # inside the half second, before arrival
                 (665.0, 100.00, 100.02, None)])        # comes back inside the ten seconds
    rec = B.rest_against_path(ran, lim, SEND, 10.0, arrival_s=0.5, prior_ask=100.00)
    assert rec["filled"] and rec["fill_how"] == "waited"
    assert rec["ask_at_arrival"] == pytest.approx(100.10)
    assert rec["fill_price"] == pytest.approx(100.02) and rec["fill_t"] == pytest.approx(665.0)


def test_an_ask_that_runs_and_stays_away_is_cancelled():
    lim = B.entry_limit(100.00)["limit"]
    away = _path([(662.2, 100.08, 100.10, None), (666.0, 100.18, 100.20, None)])
    rec = B.rest_against_path(away, lim, SEND, 10.0, arrival_s=0.5, prior_ask=100.00)
    assert not rec["filled"] and rec["fill_how"] == "cancelled"
    assert rec["cancel_t"] == pytest.approx(672.5), "ten seconds from the broker's acceptance"


def test_zero_delay_fills_at_the_exact_decision_ask_and_a_longer_one_may_not():
    lim = B.entry_limit(100.00)["limit"]
    ran = _path([(662.2, 100.08, 100.10, None), (666.0, 100.18, 100.20, None)])
    zero = B.rest_against_path(ran, lim, SEND, 10.0, arrival_s=0.0, prior_ask=100.00)
    half = B.rest_against_path(ran, lim, SEND, 10.0, arrival_s=0.5, prior_ask=100.00)
    assert zero["filled"] and zero["fill_price"] == pytest.approx(100.00), "the optimistic reading"
    assert not half["filled"]


def test_no_recorded_path_is_no_market_to_meet():
    lim = B.entry_limit(100.00)["limit"]
    rec = B.rest_against_path(None, lim, SEND, 10.0, arrival_s=0.5, prior_ask=100.00)
    assert not rec["filled"]


def _engine_day():
    from monday.replay import synth
    day = "2025-11-28"

    def minute(i, o, c, vol):
        return {"i": i, "t": "%sT%02d:%02d:00-05:00" % (day, 9 + (30 + i) // 60, (30 + i) % 60),
                "o": o, "h": max(o, c) + 0.05, "l": min(o, c) - 0.05, "c": c, "v": vol, "vw": c}

    bars, qqq = [], []
    for i in range(210):
        if i < 165:
            bars.append(minute(i, 100.0, 100.0, 2000))
        elif i == 165:
            bars.append(minute(i, 100.4, 101.0, 5000))
        else:
            bars.append(minute(i, 101.0, 101.0 + (0.05 if i % 2 else -0.05), 2000))
        qqq.append(minute(i, 400.0, 400.0, 90000))
    day_bars = {"SYM00": bars, "QQQ": qqq}
    return day, day_bars, synth.make_history(days=20, symbols=1), synth.tape_for(day_bars, day)


def test_the_engine_records_how_each_entry_met_the_market_and_the_delay_it_used():
    day, bars, hist, tape = _engine_day()
    res = R.simulate_day(day, bars, hist, tape=tape, qqq=bars["QQQ"], books=[B.BookSpec("V0")],
                         arrival_s=0.25)
    assert res.arrival_s == 0.25
    assert res.entries
    for e in res.entries:
        assert e["arrival_s"] == 0.25
        assert e["fill_how"] in ("on_arrival", "waited", "cancelled")
        assert "ask_at_arrival" in e and e["ask"] is not None, "the decision ask is kept apart"


def test_a_delay_outside_zero_to_ten_seconds_is_refused():
    day, bars, hist, tape = _engine_day()
    with pytest.raises(ValueError):
        R.simulate_day(day, bars, hist, tape=tape, qqq=bars["QQQ"], books=[B.BookSpec("V0")],
                       arrival_s=-0.1)


def test_the_cli_takes_the_delay_per_run_and_the_report_says_it_is_an_assumption(tmp_path):
    from monday.replay import cli
    out = str(tmp_path / "run")
    cli.main(["--synthetic", "2", "--arrival-latency-ms", "250", "--out", out])
    doc = json.load(open(os.path.join(out, "report.json")))
    assert doc["meta"]["arrival_s"] == 0.25
    md = open(os.path.join(out, "report.md")).read()
    assert "250 ms" in md and "assumption, not a measurement" in md
    assert "How the entry orders met the market" in md
    out2 = str(tmp_path / "default")
    cli.main(["--synthetic", "1", "--out", out2])
    assert json.load(open(os.path.join(out2, "report.json")))["meta"]["arrival_s"] == 0.5


def test_the_book_summary_counts_the_three_outcomes():
    from monday.replay import report as RPT
    entries = [dict(book="V0", filled=True, fill_how="on_arrival", ask=100.0, fill_price=100.0,
                    offset_cents=2, offset_bps=2.0),
               dict(book="V0", filled=True, fill_how="waited", ask=100.0, fill_price=100.02,
                    offset_cents=2, offset_bps=2.0),
               dict(book="V0", filled=False, fill_how="cancelled", ask=100.0, fill_price=None,
                    offset_cents=2, offset_bps=2.0)]
    s = RPT.book_summary([], entries, "V0")
    assert (s["fills_on_arrival"], s["fills_waited"], s["cancelled"]) == (1, 1, 1)
    assert s["fill_over_decision_cents_mean"] == pytest.approx(1.0)


def _fake_run(folder, arrival, pnl, sessions=("2025-02-03",), holdout=None):
    os.makedirs(folder, exist_ok=True)
    totals = {"V0": {"trades": 3, "pnl": pnl, "after_cost_pct": pnl / 1000.0, "r_total": 1.5,
                     "attempts": 4, "fills_on_arrival": 2, "fills_waited": 1, "cancelled": 1,
                     "fill_over_decision_cents_mean": 0.4}}
    json.dump({"meta": {"arrival_s": arrival, "rules_sha": "abc"}, "sessions": list(sessions),
               "all_names": ["V0"], "books_totals": totals}, open(os.path.join(folder, "report.json"), "w"))
    if holdout:
        os.makedirs(os.path.join(folder, "holdout"), exist_ok=True)
        json.dump({"meta": {"arrival_s": arrival}, "sessions": list(holdout), "all_names": ["V0"],
                   "books_totals": totals}, open(os.path.join(folder, "holdout", "report.json"), "w"))


def test_the_three_runs_render_side_by_side_with_the_headline_and_the_optimistic_one_named(tmp_path):
    from monday.replay import latency_compare as LC
    for ms in (0, 250, 500):
        _fake_run(str(tmp_path / str(ms)), ms / 1000.0, 1000.0 - ms, holdout=("2025-12-15",))
    out = str(tmp_path / "compare.md")
    LC.main(["--run", str(tmp_path / "500"), "--run", str(tmp_path / "0"), "--run",
             str(tmp_path / "250"), "--out", out])
    md = open(out).read()
    assert "500 ms (headline, pre-declared)" in md and "0 ms (optimistic)" in md
    assert "## Development window" in md and "## Holdout" in md
    assert "assumption, not a measurement" in md
    dev = md.split("## Development window")[1].split("## Holdout")[0]
    assert dev.index("| 0 ms (optimistic)") < dev.index("| 250 ms |") < dev.index("| 500 ms (headline")
    assert os.path.exists(str(tmp_path / "compare.json"))


def test_runs_over_different_sessions_are_not_compared(tmp_path):
    from monday.replay import latency_compare as LC
    _fake_run(str(tmp_path / "a"), 0.0, 10.0, sessions=("2025-02-03",))
    _fake_run(str(tmp_path / "b"), 0.5, 10.0, sessions=("2025-02-04",))
    with pytest.raises(SystemExit):
        LC.main(["--run", str(tmp_path / "a"), "--run", str(tmp_path / "b"),
                 "--out", str(tmp_path / "c.md")])


def test_the_coverage_gate_requires_every_minute_any_of_the_three_runs_reads(monkeypatch):
    """A signal that fills on arrival at 0 ms and is cancelled at 500 ms needs both sets of minutes."""
    from monday.replay import synth
    from monday.replay import tape_coverage as TC
    day_bars = {"AAA": synth.walk(minutes=390, start=50.0, trend=0.0005, seed=3),
                "QQQ": synth.walk(minutes=390, start=400.0, trend=0.0001, seed=9)}
    monkeypatch.setattr(TC, "entry_requirement",
                        lambda *a, **k: {"AAA": {10: TC.DECISION, 11: TC.FILL}})
    tape = {"AAA": {10: [[655.0, 99.99, 100.00, None]],
                    11: [[662.0, 99.99, 100.00, None], [662.2, 100.08, 100.10, None],
                         [665.0, 100.08, 100.10, None]]}}
    res = TC.check_day("2025-02-02", day_bars, {}, day_bars["QQQ"], tape, flat_i=300,
                       books=[B.BookSpec("V0")], latency_s=2.0)
    roles = {role for row in res["rows"] for role in row["roles"]}
    assert TC.CANCEL in roles, "the 500 ms run cancels and reads the cancel window"
    assert any(r.startswith("exit.") or r.startswith("close.") for r in roles), (
        "the 0 ms run fills and reads the exit minutes: %s" % sorted(roles))
