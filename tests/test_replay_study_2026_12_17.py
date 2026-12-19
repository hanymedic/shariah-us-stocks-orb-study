"""The five-year study report (monday/replay/study.py) on a small hand-made run."""
import gzip
import json
import os

from monday.replay import study

NAMES = ["V0", "V1", "V2", "V3", "V4", "V5", "V6a", "V6b"]


def _window(root, days, pnl_of, first_open=400.0):
    """A report.json and index.json the way cli.py writes them, for the names in pnl_of(name, k)."""
    os.makedirs(root, exist_ok=True)
    rows, totals, curves, years = [], {}, {}, {}
    for k, d in enumerate(days):
        books = {}
        for n in NAMES + ["B"]:
            p = pnl_of(n, k)
            if p is None:
                continue
            books[n] = {"pnl": p, "trades": 1, "wins": 1 if p > 0 else 0, "r": 0.0}
        rows.append({"day": d, "books": books})
    for n in NAMES + ["B"]:
        xs = [r["books"][n]["pnl"] for r in rows if n in r["books"]]
        wins = [x for x in xs if x > 0]
        losses = [x for x in xs if x <= 0]
        totals[n] = {"pnl": round(sum(xs), 2), "trades": len(xs), "wins": len(wins), "losses": len(losses),
                     "win_rate_pct": 100.0 * len(wins) / len(xs),
                     "mean_win_usd": sum(wins) / len(wins) if wins else None,
                     "mean_loss_usd": sum(losses) / len(losses) if losses else None,
                     "cost_commission": 10.0 * len(xs), "cost_slippage": 20.0 * len(xs),
                     "ambiguous": 1, "no_quote_priced": 2, "r_mean": 0.1}
        curves[n] = {"first_tradable_day": days[0], "independent_max_drawdown_pct": -1.5,
                     "compounded_return_pct": None, "compounded_status": "not measured"}
        years[n] = {days[0][:4]: {"pnl": sum(xs), "pct": sum(xs) / 1000.0, "trades": len(xs),
                                  "sessions": len(days)}}
    report = {"books": NAMES, "accounts": ["B"], "books_totals": totals, "curves": curves,
              "years": {"years": [days[0][:4]], "by_book": years},
              "qqq": {"full_return_pct": 3.0, "per_book": {n: {"deployed_return_pct": 1.0,
                                                               "mean_deployment_pct": 20.0}
                                                           for n in NAMES + ["B"]}},
              "ambiguous": {"by_book": {n: {"gap_pnl": 5.0} for n in NAMES + ["B"]}},
              "unresolved_exits": {"total": 1, "by_day": {days[0]: 1}, "share_of_exits_pct": 0.5},
              "priced_from_earlier_minute": {"total": 0, "by_day": {}, "share_of_exits_pct": 0.0},
              "meta": {"first_day": days[0], "last_day": days[-1], "first_tradable_day": days[0],
                       "qqq_first_open": first_open,
                       "qqq_closes": {d: first_open + k for k, d in enumerate(days)},
                       "rules_sha": "3ceeea83" + "0" * 56, "trees": {"replay": {"commit": "abc"}},
                       "sessions_run": len(days), "seal": {"unsealed": True}}}
    with open(os.path.join(root, "report.json"), "w") as f:
        json.dump(report, f)
    with open(os.path.join(root, "index.json"), "w") as f:
        json.dump({"days": rows}, f)


def _run(tmp_path, dev_pnl, hold_pnl, bars=False):
    out = str(tmp_path / "out")
    dev_days = ["2022-01-%02d" % d for d in range(3, 23)]
    hold_days = ["2025-12-%02d" % d for d in range(12, 32)]
    _window(out, dev_days, dev_pnl)
    _window(os.path.join(out, "holdout"), hold_days, hold_pnl)
    days = dev_days + hold_days
    with open(os.path.join(out, "compound.json"), "w") as f:
        eq = [100000.0]
        for k in range(len(days)):
            eq.append(eq[-1] + 10.0)
        json.dump({"days": days, "books": {n: {"equity": eq} for n in NAMES + ["B"]}}, f)
    dumps = None
    if bars:
        d = tmp_path / "shard-0"
        d.mkdir()
        with gzip.open(str(d / "bars-2022.jsonl.gz"), "wt") as f:
            full = [[1, 1, 1, 1, 100]] * 390
            hole = list(full)
            for i in range(0, 39):           # 39 minutes missing in the first hour: 09:30-10:08
                hole[i] = None
            f.write(json.dumps({"day": dev_days[0], "bars": {"AAA": full, "BBB": hole}}) + "\n")
        dumps = [str(d)]
    to, doc = study.write(out, bars_dirs=dumps)
    return out, to, doc


def _alt(n, k, base):
    return base + (50.0 if k % 2 else -50.0)


def test_a_losing_holdout_does_not_support_live(tmp_path):
    _out, to, doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, -200.0))
    assert doc["verdict"]["live"]["supported"] is False
    md = open(os.path.join(to, "study.md")).read()
    assert "not supported by these numbers" in md
    assert "Compounding:** not recommended" in md
    for fn in ["study.md", "study.html", "study.json", "charts/overview-independent.svg",
               "charts/book-V6b.svg", "charts/book-B.svg", "charts/holdout-mean-day.svg"]:
        assert os.path.exists(os.path.join(to, fn)), fn
    assert "EET" not in md and "Africa/" not in md


def test_a_winning_book_supports_live_and_the_paired_test_picks_b(tmp_path):
    def hold(n, k):
        return _alt(n, k, 400.0 if n == "B" else (300.0 if n == "V3" else -100.0))
    _out, _to, doc = _run(tmp_path, lambda n, k: _alt(n, k, 200.0), hold)
    assert set(doc["verdict"]["live"]["books"]) == {"V3", "B"}
    assert doc["a_or_b"]["pick"] == "B"
    assert doc["a_or_b"]["tests"]["holdout"]["tied"] is False
    assert doc["verdict"]["holdout_order"][0] == "B"


def test_a_tie_in_the_holdout_with_windows_disagreeing_picks_a(tmp_path):
    def dev(n, k):
        return _alt(n, k, 100.0 if n == "B" else 200.0)

    def hold(n, k):                              # B 1 dollar over A with 50 dollar noise: a tie
        return _alt(n, k, 0.0) + ((1.0 + (40.0 if k % 4 < 2 else -40.0)) if n == "B" else 0.0)
    _out, _to, doc = _run(tmp_path, dev, hold)
    assert doc["a_or_b"]["tests"]["holdout"]["tied"] is True
    assert doc["a_or_b"]["pick"] == "A"


def test_the_grid_sums_to_the_totals_and_the_figures_follow_the_formulas(tmp_path):
    _out, _to, doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, 25.0))
    assert all(r["ok"] for rows in doc["integrity"].values() for r in rows)
    f = doc["holdout"]["V0"]
    assert f["pnl"] == 500.0 and f["mean_day"] == 25.0
    assert f["pnl_2x_slippage"] == 500.0 - 20.0 * 20
    assert f["profit_factor"] == round((10 * 75.0) / (10 * 25.0), 2)
    assert f["t"] == round(25.0 / (f["se_day"]), 2) or abs(f["t"] - 25.0 / f["se_day"]) < 0.02
    assert f["worst_day"] == -25.0 and f["best_day"] == 75.0
    assert f["compounded_return_pct"] == round((100400.0 / 100200.0 - 1) * 100, 3)


def test_missing_minutes_are_one_share_with_hours_and_dates(tmp_path):
    _out, to, doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, 100.0),
                         bars=True)
    ms = doc["missing"]
    assert ms["cells"] == 780 and ms["missing"] == 39
    assert ms["missing_pct"] == 5.0
    assert ms["by_hour"][0]["hour"] == "09:30-10:00" and ms["by_hour"][0]["missing_pct"] == 50.0
    assert ms["worst_sessions"][0]["day"] == "2022-01-03"
    md = open(os.path.join(to, "study.md")).read()
    assert "5.000% of all name-minutes in the run had no bar" in md


def test_the_study_is_the_same_on_a_rerun(tmp_path):
    out, to, _doc = _run(tmp_path, lambda n, k: _alt(n, k, 300.0), lambda n, k: _alt(n, k, 100.0))
    a = json.load(open(os.path.join(to, "study.json")))
    study.write(out)
    b = json.load(open(os.path.join(to, "study.json")))
    a.pop("generated_at"), b.pop("generated_at")
    assert a == b
