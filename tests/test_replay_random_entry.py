"""SPEC v10 §11.10 (v09 §11.10 carried unchanged): the random-entry test (monday/replay/random_entry.py).

Synthetic sessions only (monday/replay/synth.py): nothing here is a result.
"""
import inspect
import json
import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from monday.replay import random_entry as RE  # noqa: E402
from monday.replay import synth  # noqa: E402
from monday.replay.gate import HoldoutSealed  # noqa: E402

HOLDOUT = "2025-12-12"
SPEC = os.path.join(ROOT, "docs", "specs", "SPEC-v10-2026-12-15.md")


def _fixture(day, seed):
    """A flat-drift session with a handful of V0 trades, winners and losers both."""
    d = synth.make_day(seed=seed, symbols=5, trend=0.0, vol=0.0012)
    h = synth.make_day(seed=seed, symbols=5, trend=0.0, vol=0.0012, spike=1.0)
    hist = {s: [("2025-02-%02d" % (k + 1), h[s]) for k in range(20)] for s in h}
    kw = {"tape": synth.tape_for(d, day), "tradable": {s for s in d if s != "QQQ"},
          "qqq": d["QQQ"]}
    return d, hist, kw


DAYS = {"2025-03-02": 2, "2025-03-03": 1}


def _load(day):
    return _fixture(day, DAYS[day])


@pytest.fixture(scope="module")
def day_ctx():
    day = "2025-03-02"
    d, hist, kw = _load(day)
    res = RE.run_v0_day(day, d, hist, holdout_start=HOLDOUT, **kw)
    ents = RE.v0_entries(res)
    assert ents, "the fixture must give V0 entries"
    ctx = RE.prepare_day(day, d, hist, ents, holdout_start=HOLDOUT, **kw)
    return day, d, hist, kw, res, ents, ctx


def _ctx_with(day_ctx, entries, eligible=None):
    day, d, hist, kw, _res, _ents, _ctx = day_ctx
    ctx = RE.prepare_day(day, d, hist, entries, holdout_start=HOLDOUT, **kw)
    if eligible is not None:
        ctx.eligible = {s: list(m) for s, m in eligible.items()}
        ctx.name_pool = sorted(ctx.eligible)
    return ctx


# ------------------------------------------------------------------------------------ the V0 path
def test_random_entry_path_reproduces_v0_from_v0s_own_entries(day_ctx):
    _day, _d, _h, _kw, res, _ents, ctx = day_ctx
    ok, out = RE.parity(ctx, res.trades_for("V0"))
    assert ok
    assert len(out.trades) == len(res.trades_for("V0"))


# ------------------------------------------------------------------------------------ seeds
def test_random_entry_each_seed_is_deterministic(day_ctx):
    ctx = day_ctx[-1]
    for variant in RE.VARIANTS:
        a_out, a = RE.draw_day(ctx, variant, np.random.default_rng(7))
        b_out, b = RE.draw_day(ctx, variant, np.random.default_rng(7))
        assert a == b
        assert RE._trade_keys(a_out.trades) == RE._trade_keys(b_out.trades)
    draws = {tuple(RE.draw_day(ctx, "R-time", np.random.default_rng(s))[1]["entries"])
             for s in range(1, 9)}
    assert len(draws) > 1, "different seeds should give different draws"


def test_random_entry_whole_run_is_a_function_of_the_seeds():
    a = RE.run(sorted(DAYS), _load, runs=2, holdout_start=HOLDOUT)
    b = RE.run(sorted(DAYS), _load, runs=2, holdout_start=HOLDOUT)
    assert json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def test_random_entry_resume_changes_nothing(day_ctx):
    ctx = day_ctx[-1]
    for variant in RE.VARIANTS:
        for s in (1, 2, 3):
            fast_out, fast = RE.draw_day(ctx, variant, np.random.default_rng(s), resume=True)
            slow_out, slow = RE.draw_day(ctx, variant, np.random.default_rng(s), resume=False)
            assert fast == slow
            assert RE._trade_keys(fast_out.trades) == RE._trade_keys(slow_out.trades)


# ------------------------------------------------------------------------------------ the variants
def test_random_entry_r_time_keeps_names_and_day(day_ctx):
    _day, _d, _h, _kw, _res, ents, ctx = day_ctx
    for s in range(1, 6):
        out, st = RE.draw_day(ctx, "R-time", np.random.default_rng(s))
        assert st["planned"] == len(ents)
        assert len(st["entries"]) + st["skipped"] == len(ents)
        v0_names = [sym for sym, _i in ents]
        drawn = [sym for sym, _i in st["entries"]]
        # every drawn entry is one of V0's trades, by name, in V0's order with skips removed
        it = iter(v0_names)
        assert all(any(n == m for m in it) for n in drawn)
        for sym, i in st["entries"]:
            assert i in ctx.eligible[sym]
            assert RE.sig.ENTRY_FIRST_I <= i <= ctx.entry_last
        assert {t["symbol"] for t in out.trades} <= set(v0_names)


def test_random_entry_r_name_keeps_each_days_count(day_ctx):
    _day, _d, _h, _kw, _res, ents, ctx = day_ctx
    for s in range(1, 6):
        _out, st = RE.draw_day(ctx, "R-name", np.random.default_rng(s))
        assert st["planned"] == len(ents)
        assert len(st["entries"]) + st["skipped"] == len(ents)
        for sym, i in st["entries"]:
            assert sym in ctx.name_pool
            assert i in ctx.eligible[sym]


def test_random_entry_minutes_are_only_guard_passing_minutes(day_ctx):
    """A minute without a quote fails the §5 no-quote guard and is never drawn."""
    day, d, hist, kw, _res, ents, _ctx = day_ctx
    sym = ents[0][0]
    tape = dict(kw["tape"])
    per = dict(tape[(sym, day)])
    # bar i's decision quote is read two seconds into minute i + 1, falling back to minute i
    dropped = list(range(RE.sig.ENTRY_FIRST_I, 121))
    for m in range(RE.sig.ENTRY_FIRST_I, 122):
        per.pop(m, None)
    tape[(sym, day)] = per
    ctx = RE.prepare_day(day, d, hist, ents, holdout_start=HOLDOUT, **dict(kw, tape=tape))
    assert ctx.guard_counts["NoQuote"] > 0
    assert not set(ctx.eligible[sym]) & set(dropped)


# ------------------------------------------------------------------------------------ collisions
def test_random_entry_collisions_are_redrawn_and_skips_counted(day_ctx):
    sym = day_ctx[5][0][0]
    # three trades of one name and two minutes to put them in: the name is held (or cooling down)
    # once the first is in, so the others are redrawn and, when no minute remains, skipped
    ctx = _ctx_with(day_ctx, [(sym, 0)] * 3, eligible={sym: [100, 101]})
    for s in range(1, 6):
        _out, st = RE.draw_day(ctx, "R-time", np.random.default_rng(s))
        assert st["planned"] == 3
        assert st["skipped_all_collided"] >= 1
        assert st["skipped"] == st["skipped_all_collided"]
        assert sum(st["collisions"].values()) == st["redraws"] + st["skipped_all_collided"]
        assert set(st["collisions"]) <= {"held", "cooldown", "banned"}
        plan = [{"k": k, "sym": n, "i": i, "remaining": []} for k, (n, i) in enumerate(st["entries"])]
        assert RE.simulate(ctx, plan).collision is None


def test_random_entry_a_full_slot_is_redrawn_then_skipped(day_ctx):
    names = sorted(day_ctx[-1].eligible)[:3]
    assert len(names) == 3
    # three names with one minute each, the same one: two slots, so the third collides, has no
    # minute left and is skipped
    ctx = _ctx_with(day_ctx, [(n, 0) for n in names], eligible={n: [60] for n in names})
    _out, st = RE.draw_day(ctx, "R-time", np.random.default_rng(1))
    assert st["collisions"] == {"slots": 1}
    assert st["skipped"] == st["skipped_all_collided"] == 1
    assert len(st["entries"]) == 2 and all(i == 60 for _n, i in st["entries"])
    # with a second minute, after the positions are gone, the colliding trade is redrawn there
    ctx = _ctx_with(day_ctx, [(n, 0) for n in names], eligible={n: [60, 300] for n in names})
    seen = 0
    for s in range(1, 30):
        _out, st = RE.draw_day(ctx, "R-time", np.random.default_rng(s))
        if st["collisions"].get("slots") and not st["skipped"]:
            seen += 1
            assert st["redraws"] >= 1
            # the colliding trade moved to the other minute, and the final day has no collision
            assert {i for _n, i in st["entries"]} == {60, 300}
            plan = [{"k": k, "sym": n, "i": i, "remaining": []}
                    for k, (n, i) in enumerate(st["entries"])]
            assert RE.simulate(ctx, plan).collision is None
    assert seen


def test_random_entry_a_name_with_no_guard_passing_minute_is_skipped(day_ctx):
    sym = day_ctx[5][0][0]
    ctx = _ctx_with(day_ctx, [(sym, 0)], eligible={})
    _out, st = RE.draw_day(ctx, "R-time", np.random.default_rng(1))
    assert st["skipped"] == st["skipped_no_minute"] == 1
    _out, st = RE.draw_day(ctx, "R-name", np.random.default_rng(1))
    assert st["skipped"] == st["skipped_no_name"] == 1


# ------------------------------------------------------------------------------------ the holdout
def test_random_entry_refuses_holdout_days_before_reading_anything():
    calls = []

    def load(day):
        calls.append(day)
        return _load("2025-03-02")

    with pytest.raises(HoldoutSealed):
        RE.run(["2025-12-11", "2025-12-12"], load, runs=1, holdout_start=HOLDOUT)
    assert calls == []
    with pytest.raises(HoldoutSealed):
        RE.refuse_holdout(["2026-03-02"], HOLDOUT)
    RE.refuse_holdout(["2025-12-11"], HOLDOUT)


def test_random_entry_day_gate_refuses_the_holdout_even_with_an_unseal_token():
    d, hist, kw = _load("2025-03-02")
    day = "2025-12-15"
    kw = dict(kw, frozen_rules_sha="abc", unseal_token="abc")
    with pytest.raises(HoldoutSealed):
        RE.prepare_day(day, d, hist, [], **RE._sealed_kw(kw, HOLDOUT))
    with pytest.raises(HoldoutSealed):
        RE.run_v0_day(day, d, hist, holdout_start=HOLDOUT, **kw)


def test_random_entry_cli_refuses_a_holdout_day(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    (store / "days.json").write_text(json.dumps(["2025-12-11", "2025-12-12"]))
    with pytest.raises(SystemExit) as e:
        RE.main(["--store", str(store), "--out", str(tmp_path / "out"), "--holdout-start", HOLDOUT,
                 "--day", "2025-12-12", "--runs", "1"])
    assert "holdout" in str(e.value)
    assert not (tmp_path / "out" / RE.REPORT_FILE).exists()


# ------------------------------------------------------------------------------------ the decision
def test_random_entry_decision_rule_maps_its_three_cases():
    assert RE.decide(1.0, 0.5, 0.5) == ("both", RE.READINGS["both"])
    assert RE.decide(1.0, 1.5, 0.5) == ("name_only", RE.READINGS["name_only"])
    assert RE.decide(0.4, 0.3, 0.5) == ("none", RE.READINGS["none"])
    # "above" is strict: equal to the 95th percentile is not above it
    assert RE.decide(0.5, 0.1, 0.5)[0] == "none"
    assert RE.decide(0.5, 0.5, 0.1)[0] == "name_only"
    assert RE.decide(None, 0.1, 0.1)[0] is None


def test_random_entry_readings_are_the_spec_words():
    text = open(SPEC, encoding="utf-8").read()
    for case in ("both", "name_only", "none"):
        assert RE.READINGS[case] in text


def test_random_entry_percentile_and_distribution():
    assert RE.percentile_of(1.0, [0.0, 1.0, 2.0]) == 50.0
    assert RE.percentile_of(3.0, [0.0, 1.0, 2.0]) == 100.0
    assert RE.percentile_of(-1.0, [0.0, 1.0, 2.0]) == 0.0
    xs = list(np.linspace(-1, 1, 21))
    d = RE.distribution(xs)
    assert d["median"] == pytest.approx(float(np.percentile(xs, 50)))
    assert d["p5"] == pytest.approx(float(np.percentile(xs, 5)))
    assert d["p95"] == pytest.approx(float(np.percentile(xs, 95)))


# ------------------------------------------------------------------------------------ end to end
def test_random_entry_runs_default_to_200():
    assert RE.DEFAULT_RUNS == 200
    assert inspect.signature(RE.run).parameters["runs"].default == 200


def test_random_entry_small_end_to_end(tmp_path):
    log = tmp_path / "seeds.jsonl"
    doc = RE.run(sorted(DAYS), _load, runs=3, holdout_start=HOLDOUT, seed_log=str(log))
    assert doc["holdout_used"] is False and doc["window"] == "development"
    assert doc["sessions"] == 2
    assert doc["v0"]["trades"] > 0 and doc["v0"]["mean_r"] is not None
    assert doc["v0_parity"]["ok"], doc["v0_parity"]
    for v in RE.VARIANTS:
        block = doc["variants"][v]
        assert block["seeds"] == [1, 2, 3]
        assert [r["seed"] for r in block["runs"]] == [1, 2, 3]
        for key in ("median", "p5", "p95"):
            assert block["mean_r"][key] is not None
            assert key in block["mean_daily_usd"]
        assert 0.0 <= block["v0_percentile"] <= 100.0
        assert block["skipped_random_trades"] == sum(r["skipped"] for r in block["runs"])
        for r in block["runs"]:
            assert r["planned"] == doc["v0"]["entries"]
    dec = doc["decision"]
    assert dec["case"] in RE.READINGS and dec["reading"] == RE.READINGS[dec["case"]]
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(rows) == 6
    assert {(r["variant"], r["seed"]) for r in rows} == {(v, s) for v in RE.VARIANTS for s in (1, 2, 3)}
    assert all(r["generator"] == RE.GENERATOR for r in rows)


def test_random_entry_cli_writes_the_json_report(tmp_path):
    out = tmp_path / "out"
    assert RE.main(["--synthetic", "2", "--out", str(out), "--runs", "2", "--quiet"]) == 0
    doc = json.loads((out / RE.REPORT_FILE).read_text())
    assert doc["synthetic"] is True
    assert doc["runs_per_variant"] == 2
    assert set(doc["variants"]) == set(RE.VARIANTS)
    assert len((out / RE.SEED_LOG_FILE).read_text().splitlines()) == 4


def test_random_entry_cli_reads_the_seal_at_the_data_root_not_the_out_folder(tmp_path):
    """B2 (§11.5): a fresh --out with a later --holdout-start is refused when the data root is sealed."""
    import json as _json
    from monday.replay import holdout as _h
    store = tmp_path / "store"
    store.mkdir()
    (store / "days.json").write_text(_json.dumps(["2025-02-03", "2025-12-15"]))
    (store / _h.SEAL_NAME).write_text(_json.dumps({"holdout_start": "2025-12-12",
                                                    "rules_sha256": "x" * 64}))
    out = tmp_path / "fresh-out"
    with pytest.raises(SystemExit) as e:
        RE.main(["--store", str(store), "--out", str(out), "--holdout-start", "2026-06-01",
                 "--runs", "1"])
    assert "disagrees with the seal" in str(e.value)
    with pytest.raises(SystemExit) as e:
        RE.main(["--store", str(store), "--out", str(out), "--no-holdout", "--runs", "1"])
    assert "sealed" in str(e.value)
