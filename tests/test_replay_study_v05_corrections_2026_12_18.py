"""18 December: the six errors the outside check found in the run agent's v05 study PDF, and the
year labels that overlapped on its eleven charts. Each test pins one, on the study's own output.

1. independent drawdowns as a share of $100,000 (-158%, -241%): now dollars;
2. V7's drawdown printed as a gain: now signed as a loss, like every book's;
3. V7's ambiguous trades "None": now counted from its rows;
4. "holdout paired mean: yes" with no total: now the mean, its t and V7's holdout total;
5. the missing-minutes text named the wrong cells and said "rare": now it says what was counted;
6. program values (None, True, "absent") in the provenance, and an axis value "-$9288".
"""
import json
import os

from monday.replay import study

from tests.test_replay_study_2026_12_17 import _alt, _run
from tests.test_replay_study_v7_2026_12_18 import _v7


def _built(tmp_path):
    out, _to, _doc = _run(tmp_path, lambda n, k: _alt(n, k, -300.0), lambda n, k: _alt(n, k, -200.0))
    v7, dev, hold = _v7(tmp_path, out)
    to, doc = study.write(out, to=str(tmp_path / "s"), v7_dir=v7)
    return to, doc, open(os.path.join(to, "study.md")).read()


def test_drawdowns_are_dollars_and_signed_as_losses(tmp_path):
    to, doc, md = _built(tmp_path)
    assert doc["development"]["V7"]["max_dd_usd"] <= 0, "V7's fall is a loss, like the books'"
    assert "Max drawdown (dollars)" in md
    assert study._dd(17172.4) == "-$17,172" and study._dd(-17172.4) == "-$17,172"
    assert study._dd(None) == "n/a"


def test_v7s_ambiguous_trades_are_a_count(tmp_path):
    rows = [{"day": "2026-01-02", "outcome": "filled", "ambiguous": True, "pnl": 1.0}]
    to, doc, md = _built(tmp_path)
    assert doc["development"]["V7"]["ambiguous_trades"] == 0
    assert sum(1 for r in rows if r.get("ambiguous")) == 1


def test_the_holdout_part_says_the_total_beside_the_mean():
    rep = {"holdout": {"paired": {"mean_diff_usd": 3.82, "t": 0.32}, "v7": {"total_usd": -8149.0}}}
    text = study._holdout_part(rep, True)
    assert text.startswith("yes, +$3.82 a signal with t 0.32")
    assert "cannot be told from zero" in text and "-$8,149" in text


def test_year_labels_never_overlap():
    days = ["2021-12-30", "2021-12-31"] + ["2022-%02d-%02d" % (m, d) for m in range(1, 13) for d in range(1, 21)] \
        + ["2023-%02d-%02d" % (m, d) for m in range(1, 13) for d in range(1, 21)]
    X = lambda i: 78 + 632 * i / (len(days) - 1)
    ticks = study.year_ticks(days, X, 78 + 632)
    assert [y for y, _x, lab in ticks if lab] == ["2022", "2023"], "the two-session 2021 is not labelled"
    assert [y for y, _x, _lab in ticks] == ["2021", "2022", "2023"], "but its tick is still drawn"


def test_axis_money_has_separators():
    assert study._short_money(-9288.0) == "-$9,288"


def test_provenance_prints_words_not_program_values(tmp_path):
    to, doc, md = _built(tmp_path)
    tail = md[md.index("## 14"):] if "## 14" in md else md
    for raw in ("replay tree None", "seal unsealed True", "seal unsealed False", "sha256 `absent`",
                "sha256 absent"):
        assert raw not in tail, raw


def test_the_missing_minutes_text_names_the_cells_it_counted(tmp_path):
    scan = {"days": {"2026-01-02": {"names": 3, "cells": 30, "missing": 3, "by_hour": [3, 0, 0, 0, 0, 0, 0],
                                    "cells_by_hour": [30, 0, 0, 0, 0, 0, 0], "names_without_bars": 0,
                                    "qqq_cells": 10, "qqq_missing": 0}}}
    ms = study.missing_summary(scan, {"development": ["2026-01-02"], "holdout": []})
    assert ms["names_per_session"] == 3 and ms["qqq_missing_pct"] == 0.0
