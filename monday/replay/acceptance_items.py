"""The replay side's acceptance items, in the live builder's runner schema.

One command, one file: monday.acceptance imports items() from here, so the gate is a single run
and a single result file rather than two lists joined by hand. Each item maps to the tests that
prove it, and the ones that need recorded data or the new engine's cycle say so instead of
passing quietly.
"""

import sys

BOOKS = "tests/test_replay_books.py"
REPORT = "tests/test_replay_report.py"
MISSED = "tests/test_replay_missed.py"
HOLDOUT = "tests/test_replay_holdout.py"
CONTRACT = "tests/test_replay_contract.py"
TAPE = "tests/test_replay_tape.py"
SPLITS = "tests/test_replay_splits.py"
CANDIDATES = "tests/test_replay_candidates.py"
HOLDOUT_GATE = "tests/test_replay_cli_holdout.py"
UNIVERSE = "tests/test_replay_growing_universe.py"
FROZEN = "tests/test_replay_frozen_rules.py"
REVIEW = "tests/test_replay_review_findings.py"


def _pt(*args):
    return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + list(args)


def items(item, pytest_item=None, not_run=None):
    out = [
        item("23", "Item 23: every book enters on the §6 limit rule against the recorded ask path",
             "pytest", _pt(BOOKS, "-k",
                           "limit or resting or widened or cancel or book_enters or buying_the_ask"),
             expect={"min_passed": 8}, timeout=120),
        item("14-books", "Item 14: target 1 c through, the trade-triggered stop, the V6 floors",
             "pytest", _pt(BOOKS, "-k", "target or stop_triggers or floor or slots or r_is"),
             expect={"min_passed": 6}, timeout=120),
        item("15e", "Item 15e and 20: ambiguous minutes, stop first, with the target-first bound",
             "pytest", _pt(BOOKS + "::test_same_minute_stop_and_target_is_stop_first_and_flagged",
                           REPORT + "::test_the_ambiguous_minute_bound_sits_beside_the_official_figure"),
             expect={"min_passed": 2}, timeout=120),
        item("15f", "Item 15f: R beside dollars and mean dollars at risk per trade",
             "pytest", _pt(REPORT + "::test_every_book_reports_r_beside_dollars_and_dollars_at_risk",
                           REPORT + "::test_offsets_below_33_33_are_counted_with_their_own_mean_bps",
                           BOOKS + "::test_r_is_the_result_divided_by_the_risk_entered_with",
                           BOOKS + "::test_v2_risks_more_dollars_than_v0_and_r_leaves_only_the_stop",
                           BOOKS + "::test_every_entry_records_its_offset_in_cents_bps_and_r"),
             expect={"min_passed": 5}, timeout=120),
        item("22", "Item 22: the missed book, the 60 s split, each group its own lever",
             "pytest", _pt(MISSED), expect={"min_passed": 7}, timeout=120),
        item("19", "Item 19: the holdout sealed by the frozen rules' sha256, opened once",
             "pytest", _pt(HOLDOUT), expect={"min_passed": 5}, timeout=120),
        item("16-17", "Items 16 and 17: no lookahead and history isolation on our run_day",
             "pytest", _pt(CONTRACT), expect={"min_passed": 5}, timeout=300),
        item("daily-curves", "Item 5: independent days are the verdict, the compounded curve beside it",
             "pytest", _pt(REPORT + "::test_both_curves_are_published_and_labelled",
                           CONTRACT + "::test_the_report_always_carries_its_data_source_and_the_not_comparable_note"),
             expect={"min_passed": 2}, timeout=120),
        item("splits", "Split adjustment: bars raw, each day adjusted only by splits effective by then",
             "pytest", _pt(SPLITS), expect={"min_passed": 25}, timeout=120),
        item("review-findings", "The five review defects: tape minute, c5 baseline, short symbol, merge, fills",
             "pytest", _pt(REVIEW), expect={"min_passed": 25}, timeout=120),
        item("frozen-rules", "The seal covers session, universe and execution, not only the 13 rules",
             "pytest", _pt(FROZEN), expect={"min_passed": 8}, timeout=120),
        item("growing-universe", "A name with no bars yet is absent, never a zero: ranking, tradable, c5",
             "pytest", _pt(UNIVERSE), expect={"min_passed": 7}, timeout=120),
        item("holdout-gate", "The sealed sessions are held back, and a refusal writes no partial report",
             "pytest", _pt(HOLDOUT_GATE), expect={"min_passed": 3}, timeout=120),
        item("candidates", "The candidate dump: seven flags, ask, rs, day bars, nulls never false",
             "pytest", _pt(CANDIDATES), expect={"min_passed": 11}, timeout=120),
        item("tape", "The tape fetcher: RFC3339 bounds with the day's own offset, nanosecond stamps, "
             "qualifying minutes only, resumable, nothing invented",
             "pytest", _pt(TAPE), expect={"min_passed": 14}, timeout=120),
        item("1", "Item 1: the 20 replay scenarios ported to the Monday engine", "script",
             [sys.executable, "-m", "monday.replay.port_scenarios", "--run"],
             expect={"contains": "20/20 ported and passing"}, timeout=300),
    ]
    return out
