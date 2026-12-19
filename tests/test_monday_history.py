"""The historical replay: forward only, the sealed holdout, and the survivorship warning."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monday_fakes as fakes                                     # noqa: E402

from monday import history                                       # noqa: E402


def day_rows(day, px=100.0, vol=1000, minutes=("09:30", "09:35", "09:40")):
    return {"S%03d" % i: [fakes.minute_bar(day, m, px, px + 0.1, px - 0.1, px, vol) for m in minutes]
            for i in range(1, 191)}


# GR-1: the entry window ends twenty minutes before the session's own sale, so a stub day of three
# minutes is a session that flattens at 09:31 and can take no entry at all. The tests that need an entry
# tell the runner the session's real hours instead.
FULL_SESSION = {"day": "2026-12-09", "close": "16:00", "flat_by": "15:50", "confirm_by": "15:52",
                "source": "provided", "close_margin_min": 10}


def two_days():
    return {"2026-12-09": day_rows("2026-12-09"), "2026-12-10": day_rows("2026-12-10", vol=2000)}


def test_the_baseline_window_is_strictly_before_the_day():
    h = history.GuardedHistory(two_days())
    h.set_current("2026-12-10")
    assert h.baseline_window("2026-12-10") == ["2026-12-09"]
    assert "2026-12-10" not in h.baseline_window("2026-12-10")


def test_a_read_past_the_current_day_raises_and_is_logged():
    rows = []
    h = history.GuardedHistory(two_days(), log=lambda n, r: rows.append((n, r)))
    h.set_current("2026-12-09")
    with pytest.raises(history.LookaheadError):
        h.bars(["S001"], "2026-12-09", "2026-12-10")
    assert rows and rows[0][1]["event"] == "lookahead_refused"


def test_the_ranking_never_uses_the_day_it_is_ranking_for():
    days = two_days()
    days["2026-12-10"] = day_rows("2026-12-10", vol=10 ** 9)      # the day itself would dominate
    h = history.GuardedHistory(days)
    h.set_current("2026-12-10")
    traded, window = h.traded_value(["S001"], "2026-12-10")
    assert window == ["2026-12-09"]
    assert traded["S001"] < 10 ** 8, "the day's own volume must not enter its ranking"


def test_crossing_the_holdout_without_the_flag_is_refused_and_logged():
    rows = []
    h = history.GuardedHistory(two_days(), log=lambda n, r: rows.append((n, r)))
    calls = []
    with pytest.raises(history.HoldoutError):
        history.run(lambda d, hh, w: (lambda day: calls.append(day)), h, "2026-12-09", "2026-12-10",
                    holdout_start="2026-12-10", log=lambda n, r: rows.append((n, r)))
    assert calls == ["2026-12-09"], "the walk must stop at the boundary"
    assert any(r.get("event") == "holdout_blocked" for n, r in rows)


def test_the_holdout_opens_with_the_flag_and_says_so():
    rows = []
    h = history.GuardedHistory(two_days())
    out = history.run(lambda d, hh, w: (lambda day: {"day": day}), h, "2026-12-09", "2026-12-10",
                      holdout_start="2026-12-10", allow_holdout=True,
                      log=lambda n, r: rows.append((n, r)))
    assert [r["day"] for r in out] == ["2026-12-09", "2026-12-10"]
    opened = [r for n, r in rows if r.get("event") == "holdout_opened"]
    assert opened and opened[0]["holdout_start"] == "2026-12-10"


def test_every_historical_report_opens_with_the_survivorship_warning(tmp_path):
    path = os.path.join(str(tmp_path), "history.md")
    history.write_report(path, [{"day": "2026-12-09", "baseline_window": [], "result": {"ok": True}}])
    first = open(path).readline().strip()
    assert first.startswith("SURVIVORSHIP BIAS")
    assert "still missing" in first and "upper bound" in first


def test_the_replay_runs_the_live_decision_path_not_a_copy(tmp_path):
    from monday import engine as engine_mod
    pool = fakes.make_pool(tmp_path)
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False}
    calls = {"n": 0}
    original = engine_mod.MondayEngine.on_minute

    def counting(self, now=None):
        calls["n"] += 1
        return original(self, now)
    engine_mod.MondayEngine.on_minute = counting
    try:
        out = history.run_years(str(tmp_path), cfg, pool, two_days(), "2026-12-09", "2026-12-10",
                                report_path=os.path.join(str(tmp_path), "history.md"))
    finally:
        engine_mod.MondayEngine.on_minute = original
    assert calls["n"] > 0, "the live decision path must be the one that ran"
    assert [r["day"] for r in out] == ["2026-12-09", "2026-12-10"]
    assert out[1]["baseline_window"] == ["2026-12-09"]
    first = open(os.path.join(str(tmp_path), "history.md")).readline().strip()
    assert first.startswith("SURVIVORSHIP BIAS")


def test_a_name_without_bars_that_day_is_not_in_that_days_pool(tmp_path):
    from monday import engine as engine_mod
    pool = fakes.make_pool(tmp_path)
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False}
    days = two_days()
    days["2026-12-09"].pop("S190")          # not listed / not trading that day
    days["2026-12-10"].pop("S189")
    out = history.run_years(str(tmp_path), cfg, pool, days, "2026-12-09", "2026-12-10",
                            report_path=os.path.join(str(tmp_path), "history.md"))
    assert out[0]["result"]["pool_size"] == 189
    assert out[1]["result"]["pool_size"] == 189
    log = [json.loads(x) for x in open(os.path.join(str(tmp_path), "log", "system.jsonl"))]
    restricted = [r for r in log if r.get("event") == "pool_restricted"]
    assert restricted and "S190" in restricted[0]["missing"]


def test_the_warning_states_what_the_listing_restriction_removes_and_what_it_does_not(tmp_path):
    path = os.path.join(str(tmp_path), "history.md")
    history.write_report(path, [{"day": "2026-12-09", "result": {"pool_size": 189}}])
    text = open(path).read()
    first = text.splitlines()[0]
    assert "restricted on each session to the names that were actually listed and trading that day" in first
    assert "still missing" in first and "upper bound" in first
    assert "EXECUTION ASSUMPTION" in text
    assert "## Names in the pool, by year" in text
    assert "2026: 1 sessions, 189.0 names on average" in text


def test_condition_seven_is_not_assumed_when_no_quote_can_be_had(tmp_path):
    from monday import engine as engine_mod
    pool = fakes.make_pool(tmp_path)
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False}
    days = two_days()
    # a prior session builds the same-minute volume baseline, then a rising session with volume over
    # it, so six conditions hold and condition seven is the one that decides
    # R5: the same-minute volume baseline is over 20 SESSIONS, so the prior window carries 20 of them
    prior = ["2026-11-%02d" % d for d in range(10, 30)]
    for d in prior:
        days[d] = {sym: fakes.rising_bars(d, n=10, last_vol=1000)
                   for sym in ["S%03d" % i for i in range(1, 191)]}
        days[d]["QQQ"] = fakes.rising_bars(d, px=500.0, step=0.0, n=10)
    for i in range(1, 191):
        sym = "S%03d" % i
        days["2026-12-09"][sym] = fakes.rising_bars("2026-12-09", n=10, last_vol=5000)
    days["2026-12-09"]["QQQ"] = fakes.rising_bars("2026-12-09", px=500.0, step=0.0, n=10)
    guarded = history.GuardedHistory(days, quotes={})     # no quotes available at all
    # the session's real hours: a stub day that ends at 09:40 flattens at 09:31 and has an empty entry
    # window, so `entries == 0` would be satisfied by the window rather than by condition seven
    res = history.session_runner(str(tmp_path), cfg, pool, guarded, "2026-12-09", prior,
                                 hours=FULL_SESSION)
    assert res["unquotable"] > 0, "a name that would fire without a quote must be recorded unquotable"
    assert res["entries"] == 0, "nothing may be taken on an invented spread"
    rows = [json.loads(x) for x in open(os.path.join(str(tmp_path), "log", "decisions.jsonl"))]
    assert any(r.get("kind") == "unquotable_signal" for r in rows)


def test_condition_seven_uses_the_fetched_quote_and_a_tight_one_lets_the_entry_through(tmp_path):
    pool = fakes.make_pool(tmp_path)
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "monday", "config.json")))
    cfg["universe"]["pool_csv"] = pool
    cfg["vol_baseline"] = {"build": False}
    days = two_days()
    # R5: the same-minute volume baseline is over 20 SESSIONS
    prior = ["2026-11-%02d" % d for d in range(10, 30)]
    for d in prior:
        days[d] = {sym: fakes.rising_bars(d, n=10, last_vol=1000)
                   for sym in ["S%03d" % i for i in range(1, 191)]}
        days[d]["QQQ"] = fakes.rising_bars(d, px=500.0, step=0.0, n=10)
    for i in range(1, 191):
        days["2026-12-09"]["S%03d" % i] = fakes.rising_bars("2026-12-09", n=10, last_vol=5000)
    days["2026-12-09"]["QQQ"] = fakes.rising_bars("2026-12-09", px=500.0, step=0.0, n=10)
    px = days["2026-12-09"]["S001"][-1]["c"]
    quotes = {("2026-12-09", "S001", m): {"bid": round(px - 0.01, 2), "ask": round(px + 0.01, 2),
                                          "ts": "2026-12-09T%s:00-05:00" % m}
              for m in ("09:30", "09:31", "09:32", "09:33", "09:34", "09:35", "09:36", "09:37", "09:38", "09:39")}
    guarded = history.GuardedHistory(days, quotes=quotes)
    res = history.session_runner(str(tmp_path), cfg, pool, guarded, "2026-12-09", prior,
                                 hours=FULL_SESSION)
    assert res["unquotable"] < 190 * 3, "the quoted name is not recorded unquotable"
    log = [json.loads(x) for x in open(os.path.join(str(tmp_path), "log", "decisions.jsonl"))]
    assert any(r.get("kind") == "entry_decision" for r in log), "a tight fetched quote lets the entry through"
