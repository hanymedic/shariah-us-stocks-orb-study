# §13.5 audit — the fourteen bullets, each with the test that covers it

§13.5 is "Rules of 12 Dec, each with a scenario". A test name that contains a keyword is not a
scenario, so each line below names the test whose body asserts the bullet, or says "none". The ones
that had none are written, in `tests/test_replay_13_5_audit.py`, `tests/test_replay_quote_defect.py`
and `tests/test_replay_missed.py`.

| # | Bullet | Covered by | Verdict |
|---|---|---|---|
| 1 | a bid below the stop, with the last trade above it: no exit | `tests/test_replay_13_5_audit.py::test_a_bid_below_the_stop_with_the_last_trade_above_it_is_no_exit` | **written this pass** (was none: the nearest test asserted the trigger, not the non-trigger) |
| 2 | a trade at the target but not 1¢ above: no exit; 1¢ above: fills at the target | `tests/test_replay_books.py::test_the_target_needs_a_trade_a_cent_through_it`; `tests/test_replay_review_findings.py::test_the_target_needs_a_trade_a_cent_through_it_and_a_touch_does_not_fill` | covered |
| 3 | a stop on a gap: the fill is at the open | `tests/test_replay_review_findings.py::test_a_stop_that_gaps_through_fills_at_the_minute_bar_open`; `tests/test_replay_books.py::test_the_stop_triggers_on_the_last_trade_and_fills_at_the_level` | covered |
| 4 | B's runner below EMA9 on a tick but not on the candle's close: no exit | `tests/test_replay_13_5_audit.py::test_b_runner_below_ema9_on_a_tick_but_not_on_the_candle_close_is_no_exit` | **written this pass** (was none: the candle-exit tests used a low that never crossed the level) |
| 5 | a missing minute: nothing shifts, and the name keeps being evaluated | `tests/test_replay_review_findings.py::test_the_engine_reads_a_name_by_its_own_minute_through_a_gap`; `::test_a_missing_minute_does_not_shift_the_series_or_end_the_name` | covered |
| 6 | a name with no 09:30–09:34 bar: no trade, and a data_gap record | `tests/test_replay_13_5_audit.py::test_a_name_with_no_opening_bar_at_all_does_not_trade_and_is_recorded` (`evaluate` returns `no_orh`, and the row is written at minute 4) and `::test_a_name_with_four_of_the_five_opening_bars_trades_on_the_bars_it_has` (parametrised over 4-of-5, 3-of-5 and 1-of-5: partial data is NOT an exclusion, the range comes from the candles present); `tests/test_replay_missed.py::test_a_name_with_no_opening_range_bars_is_a_data_gap_at_the_0934_minute` | covered, both halves |
| 7 | a name with 19 prior sessions: not qualified | `tests/test_replay_13_5_audit.py::test_nineteen_prior_sessions_is_not_qualified_and_twenty_is` (the boundary itself); `tests/test_replay_growing_universe.py::test_a_name_with_fewer_sessions_than_the_lookback_does_not_rank` | covered, **boundary written this pass** |
| 8 | a split day: the baseline restated, and condition 5 not passed by the split alone | `tests/test_replay_splits.py::test_a_split_inside_the_baseline_window_does_not_make_condition_5_pass`; `::test_a_ten_for_one_split_multiplies_pre_split_volumes_only` | covered |
| 9 | conditions 2, 3 and 6 on the candle's close, while the live price differs | `tests/test_replay_review_findings.py::test_conditions_two_three_and_six_are_on_the_completed_candle_close`; `tests/test_replay_13_5_audit.py::test_conditions_two_three_and_six_follow_the_candle_close_even_when_the_quote_differs` | covered; **the "live price differs" half written this pass** |
| 10 | the decision quote at close + latency | `tests/test_replay_review_findings.py::test_the_decision_quote_is_the_close_plus_the_declared_latency` | covered |
| 11 | a half-cent level: half-up, identical in live and replay | `tests/test_replay_review_findings.py` (0.125 → 0.13, 1.005 → 1.01, 99.715 → 99.72) | **half covered.** The replay's rounding is pinned. There is no second implementation in this tree, so "identical in live and replay" cannot be asserted here: the live engine's rounding lives in the engine tree, which is not merged yet. It must be asserted when the merge happens, by importing both and comparing on the same inputs. |
| 12 | costs on both sides of every execution | `tests/test_replay_quote_defect.py::test_costs_are_charged_on_both_sides_of_every_execution` | **written this pass** (was exercised only inside book-level tests) |
| 13 | a breakeven runner exit: a cooldown, no ban | `tests/test_replay_review_findings.py::test_a_runner_stopped_at_its_entry_is_breakeven_and_is_not_banned` (asserts the cooldown, no ban, and that a real stop still bans) | covered |
| 14 | a decision at 15:30 accepted; one at 15:31 refused | `tests/test_replay_13_5_audit.py::test_a_decision_at_1530_is_inside_the_window_and_one_at_1531_is_refused` | **written this pass** (was none) |

## The reading of §2 that this audit got wrong, and the correction

`data_gap.rows_for_day` used to write a `no_opening_range` row only when all five 09:30-09:34 bars
were absent, and `signals.Series` required all five to set the range, so a name with four of the five
could not trade. I read §2's "a name never disappears without a log line" as a rule about a name that
could not trade and changed the condition to exclude any name missing any of the five. That was
wrong, and it is the kind of wrong that changes the numbers: it silently removed trades.

The rule, corrected by the owner: the range is the high and low of the candles that exist in 09:30-09:34
(§2, CL-5: a missing minute is an absence, not a gap), so a name with four of the five trades on the
four. Only a name with NO candle in the window has no range, does not trade, and is written to
data_gap (§4). §2's sentence is a logging rule: if a name is not evaluated, write why. It does not
say partial data excludes a name, and it must not be read in that direction again.

`signals.Series` now computes the range from the candles present, `data_gap` logs only the
no-candle case, and the audit test asserts both directions: 4-of-5, 3-of-5 and 1-of-5 trade with a
range from the bars present and produce no data_gap row; 0-of-5 refuses and is logged.
