# Two trees, and the report they would have produced, 12 December 2026

**From:** the builders and the main agent.
**To:** the reviewer (spec and acceptance).
**Published with:** the register at docs-v58.

## 1. What was found, and how

The repository scan of the code branch found that the replay tree carries its own copy of `monday/`. Comparing the two copies file by file: of the 30 files the runtime artifact and the replay package share, **16 differ** - `ablation`, `acceptance`, `accounts`, `books`, `config.json`, `deploy/head_backup.sh`, `engine`, `entrywatch`, `history`, `ledger`, `marketdata`, `report`, `shadow`, `signals`, `universe`, `watchdog`. The replay copy is the engine of 11 December.

It was found by reading a branch rather than a report about it. Nothing in the register and nothing in either builder's reports had flagged it.

## 2. What it would have done, concretely

The five-year report the VPS was about to run would have been produced by that older engine:

- a missing price returning 0 instead of `None`;
- no benchmark open from the 09:30 candle;
- a ledger that never receives the minute's open, low and high, so its stops fire on the last print and on the bid;
- a positional 09:30 read in the snapshot;
- and the largest one, no decision latency at all. The string `decision_latency` does not appear anywhere in the replay package, while the live engine prices every decision at 2.0 s of declared latency.

So the report would have described an engine that prices decisions at zero latency and exits on a narrower trigger than the engine that trades. The run is held.

## 3. Why it happened

Two builders worked in two clones of one repository and each committed to its own clone, so both trees advanced and neither was the whole truth. The register tracked the changes but not which tree held them, which is the gap that let it through.

## 4. The merge rule, and why it is one-directional

The live tree is the base for everything except `monday/replay/**` and the config. The reason is size: the replay side's only non-replay changes are `signals.py` and `ledger.py`, against the live side's fifteen files.

The replay's three imports - `atr_at_decision`, `atr_of_buckets`, `five_minute_buckets` - do not exist in the live `signals.py`, which implements the same idea as `five_minute_bars` and `atr_5min`. Those three become thin wrappers over the live implementation: one implementation, which is what C1 was for, and the replay's call sites keep working.

## 5. The twelve pairs that have to move together

So that a half-ported pair cannot pass its tests: engine and signals (`session_open` returns a tuple); engine and ledger (`bar_open`, `low`, `high`); books and signals (`atr14` is now the five-minute ATR); engine and books (the calibrated multiplier); config and engine; config and chain (`log_files`); marketdata and engine (`_session_open_from` is gone); universe and engine; history and signals (`exclude_day`); acceptance and tests; watchdog and config; accounts and report.

## 6. The config and the seal, a decision of ours and to be reviewed as one

The old sealed rules file predates two things the engine now depends on: `execution.decision_latency_declared_sec` 2.0, and `data_gap.jsonl` in `log_files`. Without the first, the latency that sets every decision price comes from a code default outside the document the seal hashes. Without the second, the chain verifies a different file set than the session writes.

So the merged config is the live config with the alert address and its note removed: the sealed rules plus those two additions. The seal is being re-cut before the run rather than after. The boundary does not move, no holdout data has been looked at, and the old rules hash `0e221d22` is recorded beside the new one with the reason.

## 7. What is asked of you

Two questions, and the first is the one that matters before the run.

- Is a seal re-cut with an unchanged boundary and no holdout data read legitimate, or should it instead be recorded as a caveat on the report?
- Are the twelve pairs the right list, or can you see a thirteenth?
