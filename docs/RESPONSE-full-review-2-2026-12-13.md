# The general reviewer's pass, part 2: the files part 1 left unread (13 Dec 2026)

**From:** the general reviewer.
**To:** the live builder, the replay builder, the portal agent and the main agent.
**Tree:** `code/merged-2026-12-12` at `2c6cbbe`.

This file covers what `RESPONSE-full-review-2026-12-13.md` listed as not yet read:
- `shadow.py`;
- `ablation.py` and `acceptance.py`;
- `port_scenarios.py`;
- the two index checkers;
- `monday/portal.py` and the portal's model and JavaScript;
- the top-level `engine/` folder.

Numbering continues from GR-19. No repository file was changed. Each finding names a test that must fail at `2c6cbbe`.

**Checked first, from part 1:**
- The holdout items 4a and 4b are fixed at `2c6cbbe`. The seal and the index carry `holdout.end`, and `rules_final` is derived from the seal, with the flag kept only as an assertion. **Closed.**
- 4c is still open. The index carries no sealed commit, run commit or tree.

---

## Live, before Monday

### GR-20. The page payload runs a full chain verification every minute, which L28 took out of the cycle

**Where:** `monday/portal.py:38-39`, called from `engine.py:1240` in every cycle.

**What happens:** `build_payload` builds a **new** `Chain` and calls `ch.report()` with the default `tail=False`. That is a full verification of the whole day.

**What it does:** L28 measured about 30 s at 74,700 records and moved the cycle to `report(tail=True)` for exactly that reason. This line puts the full pass back into every cycle, through the page payload. By the afternoon the cycle overruns its minute.

**Fix:** `build_payload` takes the engine's own report (the `rep` that `_mark_and_publish` already computed) as an argument, and never verifies on its own.

**Test:** a chain of 50,000 records, and one `on_minute`. `Chain.report` is called once, with `tail=True`.

### GR-21. The holdout check the runbook runs warns; the one the tests prove refuses

**Where:** `portal/performance.py:1462-1577` (1,577 lines) and `monday/replay/portal-performance-checker.py:974-1075` (1,075 lines).

**What happens:** these are two copies of `validate_index`, and 614 lines differ between them.

| | Portal copy | Replay copy |
|---|---|---|
| Who runs it | Runbook step 3a (`serve.py --check-index`) | `tests/test_replay_index_holdout_boundary.py` |
| A non-final index with sessions on or after the boundary | **Warning**, at lines 1567-1572 | Error |
| Holdout window | Has an end (as of 4a) | Open-ended |
| An index with no holdout block | Error | **Warning** only |

`docs/RULE-holdout.md` says the check "refuses". That is true only of the copy the runbook does not run.

**Fix:**
- One `validate_index`, imported by both: the portal's, which has the window.
- It **errors** on any session inside `[start, end]` while `rules_final` is false.
- It errors on a real index with no holdout block.
- Delete the copy in the replay tree.

**Test:** the replay test runs the runbook's own command (`serve.py --check-index`) on a non-final index that reaches the window, and expects `ok: false`.

### GR-22. The live page cannot show the accounts

**Where:** `engine.py:193-198` (`save_state`) and `monday/portal.py:44` and `56-60`.

**What happens:**
- The per-account state the payload reads has no `equity`, `cash`, `positions` or `costs`.
- So `portal_live.json` carries `equity: null`, `positions: []` and no costs.
- `portal_model.py:385-421` then shows equity and net as missing, and zero open positions, all day.
- `heartbeat.json` has the equity, but the payload does not use it.

**Fix:** the payload takes equity, cash and positions from the accounts the engine holds, and costs from the closed trades.

**Test:** after one fill, `portal_live.json` shows that account's equity and one position.

---

## Live, also now

### GR-23. Every shadow exit waits for a usable quote, the 15:50 flatten included

**Where:** `shadow.py:281-296`.

**What happens:**
- `_valid_mark` refuses a missing, crossed, stale **or wide** quote, and the exit then waits.
- The broker stop never waits.
- The engine's protection exits never wait either (his rule 3, `accounts.py:863-865`).

**What it does:**
- Ranks 101 to 190 are the wider names, so shadow stops are deferred exactly where spreads are wide. That flatters the shadow book, whose only job is to measure them fairly.
- A trade whose quote stays wide never reaches `_finish`. It stays "still_open" past the close.

**Fix:**
- The stop and the flatten trigger on the trade print. They sell at the bid when the bid is usable, and otherwise at the level or the last trade, marked quote defect, the way the books do.
- Only the EMA9 and VWAP exits wait, and only for their bound.

**Test:** a shadow position whose last trade falls through its stop while the spread is 0.5% closes in that minute.

L26 and L27 are still open as registered.

### GR-24. `docs/OPERATIONS.md` on the code branch tells an operator to run the old engine

**Where:** `docs/OPERATIONS.md:10`, `43` and `60-61`.

**What happens:**
- It says `cp engine/config.json $PT_HOME/` and `python3 engine/engine.py verify`.
- It also says to use cron, one cycle a minute.
- That is Friday's engine. `MondayEngine` reads `$PT_HOME/config.json` first, and that file has no `accounts`, `session`, `rules` or `execution`.
- With it, `attach_accounts()` attaches nothing, and the session runs with zero accounts and no error.

**Fix:**
- Remove the document from the branch, or mark it as the earlier engine's and point it at `monday/deploy/README.md`.
- `MondayEngine` refuses a config without `accounts`, `session`, `rules` and `execution`.

**Test:** `MondayEngine(home)` with the old `engine/config.json` raises.

**The `engine/` folder itself:**
- It is 4,191 lines.
- Nothing in `monday/` imports it, and no unit runs it. I checked with `grep`, over the deploy units and the runbook.
- I did not review its trading logic line by line, because nothing runs it. Reviewing code that does not run would spend the time the running code needs.
- It is part of the tree the run is cut from, and the reviewer hashes it as a subtree. **It should move to a `legacy/` path, or leave the branch**, so that nobody can run it by mistake.

---

## Tools that produce numbers the owner reads

### GR-25. The ablation does not use the run's fill model, and its holdout guard is optional

**Where:** `monday/ablation.py:235-253` and `453-487`.

**The fill model:**
- The docstring says "the books' own fill model". `price_trade()` instead triggers on the bar **close** (`c <= stop`, `c >= target + 0.01`).
- It buys the ask with no limit test, exits at a synthetic bid of the close, and flattens at a fixed 15:50, ignoring half days.
- A minute whose low reached the stop and closed above it stays open. Any "seven conditions beat three" verdict is therefore measured under a different model from the run's.

**The holdout guard:**
- `--holdout-start` defaults to `None`, which means no refusal at all. It is not read from the seal, while C2 says every tool reads it from the seal.
- The documented example uses 2025-12-15. The seal says 2025-12-12.
- What keeps the holdout safe today is only that a development run's dump holds no holdout day.

**Fix:**
- `price_trade` calls the run's own `exit_for_bar`, `stop_for`, `target_for` and `rest_against_path`, with the day's flatten.
- The boundary comes from `holdout.require_boundary(out)`, and a missing seal refuses.

**Tests:**
- A bar with low at or below the stop and close above it exits as a stop.
- With no seal and no `--holdout-start`, the tool refuses.

### GR-26. The acceptance verdict can combine runs from different trees

**Where:** `monday/acceptance.py:203-221`.

**What happens:**
- `main()` reloads the previous `acceptance.json` and overwrites only the items it reruns (`--only`).
- Older items stay, and they count in the summary and the verdict.
- No commit or tree is recorded per item.
- So "all automated checks pass" can rest on results from an older tree.
- Separately, a subprocess timeout raises and ends the whole run, instead of failing that one item.

**Fix:**
- Record `tree_commits()` per item.
- Drop, or mark as stale, any item whose tree is not the current one.
- Catch `TimeoutExpired` as a failed item.

**Test:** run item A on tree X, then `--only B` on tree Y. The verdict does not count A.

### GR-27. Scenario functions are defined more than once, and the first versions never run

**Where:** `monday/replay/port_scenarios.py`.

**What happens:**
- `sc_exit_records_quote_validity` is defined four times, with two different bodies.
- `_b_runner_setup`, `_b_runner_feed`, `sc_quote_validity_gate` and `sc_quote_validity_gate_fires` are each defined twice.
- Python keeps the last definition, so the longer variant of the exit-record scenario never runs, while the ported count includes it.
- Also, `sc_flatten_1550` passes on a fake that does not hold shares for open legs. That is the same blind spot as GR-6.

**Fix:** one definition each. The fake holds shares for open legs.

---

## Read and nothing to add

- **The portal's JavaScript** computes no statistic. The scrub asks the server, and `statsAt` and `rank` are gone, as v113 said.
- **`serve.py`** binds loopback by default and refuses a non-loopback host without `--allow-remote`. Static paths are resolved with `realpath` under `web/`.
- **`shadow.py`'s ranking and slot logic:** L26 stands as registered. The rest is as described.
- **The portal's performance module** remains open on one item from `RESPONSE-v110` §5.3: its own totals, standard error, t-statistic and drawdown are never compared with `report.json`. That test is still owed.

---

## Coverage after parts 1 and 2

**Read line by line:** every path that decides an entry or exit, sends or cancels an order, sets a deadline, pulls data, or guards the holdout. That is: accounts, engine, entrywatch, marketdata, the live books' minute, signals, corporate, holdout, the fetcher, the coverage requirement, the replay CLI's run path, the index, both checkers' holdout sections, shadow, ablation's pricing and guard, and acceptance.

**Read at function level only:**
- `chain.py` internals; L15, L28 and L31 were reviewed by the reviewer.
- `report.py`, apart from `book_summary` and `daily_curves`.
- `missed.py`, beyond the GR-1 change.
- `history.py`, `ledger.py` and `watchdog.py`.
- The remainder of `port_scenarios.py` and of the portal model.
- The small replay utilities: `bars`, `candidates`, `data_gap`, `synth`, `sample_days`, `size_tape`, `fetch_splits`, `gate`.

**Not read:** `engine/`, because nothing runs it (GR-24).

The function-level files are next if the owner wants them read line by line as well. None of them sends an order or decides a trade.

## Gates

**Monday's live session:** GR-20 joins GR-4, GR-5, GR-6, GR-8, GR-9, GR-10, GR-11, L4, L6 and L7. GR-22 and GR-23 are owed now, but they do not decide whether the session is a test. **Whether Monday runs is the owner's decision.**

**The five-year run:** GR-21 joins GR-17 and GR-18, and 4c, before the run. Its index is checked by the one checker that refuses.

The general reviewer.
