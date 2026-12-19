# Testing

Four layers. Each one catches what the others cannot.

| Layer | Where | Count | Proves |
|---|---|---|---|
| Unit | `tests/test_chain.py`, `test_signals.py`, `test_bars_pagination.py`, `test_exits.py`, `test_logcounts_report.py`, `test_universe.py` | 91 | each function does what the rules say, at the edges included |
| Replay | `engine/harness/` (20 scenarios), run inside pytest by `test_harness_and_hygiene.py` | 20 + 11 | one full `engine.main()` cycle against a scripted broker gives the right orders, log and state |
| Whole day | `tests/test_day_simulation.py` | 73 | across every cycle of a simulated session, the account the broker holds obeys the rules |
| Evidence | `test_bars_pagination.py::test_friday_log_shows_the_truncation`, `test_red_team_claims.py`, the Friday checks in `test_chain.py` and `test_logcounts_report.py` | 8 + several | statements about the 11 Dec session are true of its recorded log |

```bash
python3 -m pytest                                   # everything, about 3 minutes
python3 -m pytest --ignore=tests/test_day_simulation.py   # about 2 seconds
python3 engine/harness/run_all.py                   # the replay gate on its own, with a readable report
SIM_SEEDS=21,34,55 python3 -m pytest tests/test_day_simulation.py   # other market days
```

## Unit tests, by area

- **Chain (20).**
  - What is checked on every record: append and link; the hash recomputes; unicode; 300 records.
  - Every way of tampering, each of which must be caught: an edited record; an edited record with its hash recomputed; a deleted middle record; reordered lines; a garbage line; a record without a hash; a head pointing at an old record; a duplicated line; a file cut short without touching the head.
  - The head manifest.
  - The Friday log: it verifies; one byte of META's record changed is caught at `decisions.jsonl` line 5; deleting a record from before unification is caught.
- **Signals (36).**
  - All seven conditions hold.
  - Each condition fails alone.
  - c5 at exactly 1.5× passes.
  - The candle still forming is ignored.
  - Stale data is refused.
  - A halted name (no bid or ask), a crossed quote and a quote older than 60 s are refused; one 50 s old passes; `quote_check` across five cases.
  - The session open is correct in December and in July.
  - Timestamp parsing with nanoseconds; EMA; quote fallbacks.
- **Bars (4).**
  - 10 × 200 and 100 × 390 bars arrive complete through pages.
  - A failing page is logged, and the bars collected so far are returned.
  - The Friday truncation shown from the log.
- **Exits (14).** Target; real stop; the META and AVGO invalid-quote exits; an explicit `exit_validity`; time; the daily stop; trend; unclassified; the Friday tally.
- **Counts and report (6).** Friday's 2,231 rejection counts by condition; the session filter; unparsable lines; unknown keys; reconciliation; the report rebuilt from `sessions/2026-12-11`.
- **Universe (11).**
  - The approved hashes are unchanged.
  - The manifest matches the files.
  - The pool's shape.
  - top100 equals the pool's first 100.
  - One Alphabet class.
  - Membership reproduces from the workbook.
  - The builder's `--check`.
  - The builder rebuilds both CSVs byte for byte.

## Replay scenarios

The original seven:
- flatten at 15:50;
- settle a partial fill;
- cancel, then sell;
- the quote-validity gate, held and fired;
- a 7/7 entry;
- a 6/7 rejection.

The nine added by the audit, each failing on the delivered code:

| Scenario | Defect it pins |
|---|---|
| `bars_paginate_in_cycle` | bars truncated at one page |
| `slots_count_a_working_buy` | a third position through a working buy |
| `daily_stop_cancels_working` | liquidation with orders still working |
| `shadow_exit_quote_gate` | shadow stopped on a refused bid |
| `cooldown_after_reconciled_exit` | no cooldown after a reconciled exit |
| `fills_record_filled_qty` | planned qty logged as filled |
| `status_error_keeps_the_order` | a failed status read cancelled the order |
| `flat_time_from_config` | `flat_by` ignored |
| `exit_records_quote_validity` | exit records without validity and spread |

Four more came from the second code review (Antigravity). Each also fails on the delivered code:

| Scenario | Defect it pins |
|---|---|
| `accepted_buys_hold_slots` | five ready names with buys left `accepted`: five orders, 100% of the account (T18) |
| `deployment_cap_is_total` | the 40% cap never bound (T19) |
| `halted_name_not_bought` | a name with no quote passed c7 at 0.000% (T28) |
| `stop_ban_after_execution` | the stop ban was written before the stop executed (T25) |

`docs/audit/delivered-engine-vs-all-scenarios.txt` is the run of all 20 scenarios against the delivered engine: 7 pass, 13 fail.

The fake broker (`engine/harness/replay.py`) now honours Alpaca's multi-symbol page limit (`bars_page_limit`) and can fail a status read (`get_errors`). The old fake returned every bar at once, which is why the harness never saw the truncation.

## Whole-day simulations

`run_day(seed)` runs `engine.main()` once a minute, 09:31 to 16:00, against a simulated market and broker:

- **Market:** ten names plus QQQ on random walks. Each name has a drift (up, flat or down), 1% shocks, volume bursts 12% of minutes, and spreads past the 0.30% cap 4% of minutes.
- **Broker:**
  - market buys fill at the ask, and 8% stay partially filled and working;
  - sells fill at the bid, or at the last trade when the quote is an artefact;
  - 1% of status reads fail;
  - each name's quote drops out (no bid, no ask) 1% of minutes;
  - bars come in pages of 1,000.

After every cycle, these are checked against the **broker's** book:
- slots;
- the entry window;
- sizing and the cash guard;
- the deployment cap;
- the cooldown and no re-entry after a stop;
- that every buy had a 7/7 decision;
- flat by 15:50, with nothing working;
- no entries after the daily stop;
- no buy sent while the name has no quote.

At the end of the day:
- the chain verifies, manifest included;
- the engine's realised P&L equals the broker's cash change to the cent.

Six seeds by default. Each seed trades, or the test fails, because a day with no trades tests nothing. `test_a_forced_daily_stop_day` gaps the whole market down 3% right after the first entry, and checks that the engine halts, liquidates on the same cycle and never buys again.

## What the tests cannot tell you

They test that the engine follows its rules. They say nothing about whether the rules make money; that needs a replay on recorded SIP data and a holdout. See `docs/review/RED-TEAM-ASSESSMENT.md`. The simulated market is not a model of real prices.

## Baseline

`docs/audit/baseline-test-run.txt` is the run against the code as delivered: 25 failed, 83 passed, and 7 of 16 scenarios passing. The whole-day simulations and red-team checks were added afterwards.
