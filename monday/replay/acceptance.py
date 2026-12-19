#!/usr/bin/env python3
"""One command, one result file, a line per acceptance item.

    python3 engine/replay/acceptance.py --out out

Every item this side owns maps to the tests that prove it; the items the live builder owns are
listed as NOT-MINE so the file is a complete picture of the gate rather than half of it. Exit 0
only when every item this side owns passes.

The replay items that need recorded data (a real five-year run) are listed with their state
rather than faked: DATA-PENDING means the machinery is tested and no real number exists yet.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
T = "tests/"

BOOKS = T + "test_replay_books.py"
REPORT = T + "test_replay_report.py"
MISSED = T + "test_replay_missed.py"
HOLDOUT = T + "test_replay_holdout.py"
CONTRACT = T + "test_replay_contract.py"

# (item, what it proves, owner, test node ids, state)
ITEMS = [
    ("23", "every book enters on the §6 limit rule against the recorded ask path, not at the ask",
     "replay", [BOOKS + "::test_limit_above_33_33_is_two_bps_capped_at_three",
                BOOKS + "::test_below_33_33_the_one_cent_tick_wins_over_the_cap",
                BOOKS + "::test_widened_offset_is_five_bps_capped_at_six",
                BOOKS + "::test_widened_offset_steps_in_whole_cents_below_33_33",
                BOOKS + "::test_a_resting_limit_fills_only_when_the_ask_comes_to_it",
                BOOKS + "::test_the_order_never_outlives_its_own_minute",
                BOOKS + "::test_a_cancel_records_whether_the_ask_returned_within_60_s",
                BOOKS + "::test_widened_window_is_twenty_seconds_and_still_ends_with_the_minute",
                BOOKS + "::test_a_book_enters_on_the_limit_never_the_ask",
                REPORT + "::test_buying_the_ask_fills_a_trade_the_limit_rule_could_not_get"], "tested"),
    ("14", "the target fills only on a trade 1 c through it; the stop triggers on the last trade",
     "replay", [BOOKS + "::test_the_target_needs_a_trade_a_cent_through_it",
                BOOKS + "::test_the_stop_triggers_on_the_last_trade_and_fills_at_the_level",
                BOOKS + "::test_v6a_floor_arithmetic",
                BOOKS + "::test_v6b_first_floor_is_at_plus_0_65_percent",
                BOOKS + "::test_each_book_runs_its_own_slots_cooldown_and_stop_ban",
                BOOKS + "::test_a_book_holds_two_slots_and_a_working_buy_counts"], "tested"),
    ("15e/20", "a minute spanning stop and target is stop first; counted, with the target-first bound",
     "replay", [BOOKS + "::test_same_minute_stop_and_target_is_stop_first_and_flagged",
                REPORT + "::test_the_ambiguous_minute_bound_sits_beside_the_official_figure"], "tested"),
    ("15f", "every book reports R beside dollars and mean dollars at risk per trade",
     "replay", [BOOKS + "::test_r_is_the_result_divided_by_the_risk_entered_with",
                BOOKS + "::test_v2_risks_more_dollars_than_v0_and_r_leaves_only_the_stop",
                BOOKS + "::test_every_entry_records_its_offset_in_cents_bps_and_r",
                REPORT + "::test_every_book_reports_r_beside_dollars_and_dollars_at_risk",
                REPORT + "::test_offsets_below_33_33_are_counted_with_their_own_mean_bps"], "tested"),
    ("5", "independent days are the verdict; the compounded curve is published beside it, labelled",
     "replay", [REPORT + "::test_both_curves_are_published_and_labelled"], "tested"),
    ("22", "the missed book: first ask after the cancel, the 60 s split, each group its own lever",
     "replay", [MISSED + "::test_a_cancelled_entry_opens_at_the_first_ask_after_the_cancel",
                MISSED + "::test_the_split_is_the_60_second_rule",
                MISSED + "::test_the_ran_group_moves_the_offset_only_after_20_trades_and_one_standard_error",
                MISSED + "::test_the_returned_group_moves_the_window_to_20_s_and_stops_there",
                MISSED + "::test_each_group_moves_only_its_own_lever"], "tested"),
    ("19", "the holdout sealed by the frozen rules' sha256, recorded before opening, opened once",
     "replay", [HOLDOUT + "::test_the_hash_is_recorded_before_the_holdout_is_opened",
                HOLDOUT + "::test_a_wrong_token_does_not_open_it_and_the_right_one_does",
                HOLDOUT + "::test_it_is_opened_once",
                HOLDOUT + "::test_the_rules_cannot_change_after_sealing",
                HOLDOUT + "::test_holdout_days_are_refused_until_unsealed"], "tested"),
    ("16", "no lookahead: future perturbation on run_day, 20 days x 4 cut minutes", "replay",
     [CONTRACT + "::test_no_lookahead_over_twenty_days_and_four_cut_minutes",
      CONTRACT + "::test_a_cheating_replay_is_caught"], "tested"),
    ("17", "history isolation: the baseline does not move when today or later days change",
     "replay", [CONTRACT + "::test_history_isolation_over_twenty_days"], "tested"),
    ("18", "every read goes through the data gate; a holdout day is refused", "replay",
     [CONTRACT + "::test_every_read_goes_through_the_gate"], "tested"),
    ("21", "survivor bias and the data source stated at the top of every report", "replay",
     [CONTRACT + "::test_the_report_always_carries_its_data_source_and_the_not_comparable_note"],
     "tested"),
    ("real replay", "a five-year run on the recorded SIP data", "replay", [], "DATA-PENDING"),
    ("1", "the 20 replay scenarios ported to the new engine", "replay+live", [], "BLOCKED: needs "
     "the new engine's cycle entry point and its four seams (see engine/replay/PORTING.md)"),
    ("2-13, 15a-15d", "the live engine, its scenarios, latency and entry stages", "live", [], "NOT-MINE"),
]


def run_item(node_ids, timeout=180):
    if not node_ids:
        return None
    cmd = [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider"] + node_ids
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    tail = [l for l in p.stdout.strip().splitlines() if l.strip()]
    return {"ok": p.returncode == 0, "detail": tail[-1] if tail else "", "nodes": len(node_ids),
            "stderr": (p.stderr or "")[-400:] if p.returncode else ""}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--only", default=None, help="one item id, e.g. 23")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for item, what, owner, nodes, state in ITEMS:
        if a.only and a.only != item:
            continue
        res = run_item(nodes) if owner != "live" else None
        if owner == "live":
            status, detail = "NOT-MINE", "the live builder's items"
        elif res is None:
            status, detail = state.split(":")[0], state.split(":", 1)[1].strip() if ":" in state else ""
        else:
            status, detail = ("PASS" if res["ok"] else "FAIL"), res["detail"]
        rows.append({"item": item, "what": what, "owner": owner, "state": state,
                     "status": status, "detail": detail})
        print("%-6s %-10s %s  %s" % (status, item, what, detail))

    doc = {"items": rows,
           "passed": sum(1 for r in rows if r["status"] == "PASS"),
           "failed": sum(1 for r in rows if r["status"] == "FAIL"),
           "pending": [r["item"] for r in rows if r["status"] in ("DATA-PENDING", "BLOCKED")],
           "not_mine": [r["item"] for r in rows if r["status"] == "NOT-MINE"]}
    json.dump(doc, open(os.path.join(a.out, "acceptance.json"), "w"), indent=1)
    with open(os.path.join(a.out, "acceptance.md"), "w") as f:
        f.write("# Replay side acceptance\n\n| item | status | what it proves |\n|---|---|---|\n")
        for r in rows:
            f.write("| %s | %s | %s |\n" % (r["item"], r["status"], r["what"]))
        f.write("\n%d passed, %d failed, pending: %s\n"
                % (doc["passed"], doc["failed"], ", ".join(doc["pending"]) or "none"))
    print("\n%d passed, %d failed, pending: %s" % (doc["passed"], doc["failed"],
                                                   ", ".join(doc["pending"]) or "none"))
    print("wrote %s/acceptance.json and acceptance.md" % a.out)
    return 0 if doc["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
