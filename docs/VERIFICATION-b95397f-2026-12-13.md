# Verification of `b95397f`, 13 December 2026

Bundle `orb-full-2026-12-13-e3f5fa8d.bundle`, sha256 `7080e9bff81c6174c917323b5af0d345a6e5d4e5b77c9188cda163bc27a6ca9c`, no prerequisite, complete history, 14 refs, head `b95397f177ebd2d70fb5a6e77a7553fe88da715b`. `git bundle verify` says the history is complete and the head matches the one you named.

Seven commits since `0cde5e6`: `c35667b` L8, `e430c2a` L5, `aab663c` L28, `18d8806` the backstop, `9566395` the replay-side late open, `be6b30c` L31, `b95397f` L29.

This is the verification half. The scripted day is in `SCRIPTED-DAY-2026-12-14.md`, because it is the one thing that still has to be executable by someone else.

---

## 1. Both directions, per commit

Every named test file was run at the head, then copied into a worktree at `40af4e2` and run there.

| Fix | Test file | At `b95397f` | At `40af4e2` |
|---|---|---|---|
| L5 | `tests/test_monday_orders_l5.py` | 5 passed | 2 failed (`test_a_pending_buy_carries_the_cycle_it_was_sent_in`, `test_a_buy_from_an_earlier_cycle_is_cancelled_and_leaves_pending`) |
| L8 | `tests/test_monday_exit_retry_l8.py` | 6 passed | 2 failed (`test_an_unfilled_exit_is_kept_pending_and_completed_by_reconcile`, `test_a_reconciled_stop_exit_bans_re_entry`) |
| L28 | `tests/test_monday_chain_budget_l28.py` | 4 passed | 4 failed |
| L31 | `tests/test_monday_chain_reader_l31.py` | 4 passed | 1 failed, `AttributeError: 'Chain' object has no attribute '_os_lock'` |
| L30 | `tests/test_replay_missing_bar_consumers.py` | 12 passed | 1 failed, `AttributeError: module 'monday.replay.engine' has no attribute 'late_open_minute'` |
| L29 | `tests/test_replay_tape_dryrun_l29.py` | 3 passed | 2 failed |
| backstop | `tests/test_monday_backstop_l15b.py` | 5 passed | collection error, `cannot import name 'backstop' from 'monday'` |

Totals for those seven files: **30 passed at the head; 12 failed and 1 collection error at `40af4e2`, 13 passed.** The 13 that pass at the base are the pre-existing tests in `test_replay_missing_bar_consumers.py` and the non-regression halves of the new files, which is what you want: the new tests fail because the fix is missing, not because the file is new.

The head's suite is green on every file I ran. That sentence needs a qualifier, and here it is.

**The full suite, completed.** All 800 tests collected at the head were executed: **772 passed, 28 skipped, 0 failed.** It took eleven batches, because one sitting of the whole suite does not finish inside the per-call time limit on this machine: everything outside the replay package and the day simulations in one batch (412 passed, 1 skipped, 34 s), the replay package in a second (287 passed, 27 skipped, 67 s), and `tests/test_day_simulation.py` in nine batches of nine or ten tests (73 passed, about 8.5 minutes — 390 engine cycles a test, fsync-bound). The two skips are declared fixture gaps in `test_replay_tape_coverage.py` and one absent sample dump in `test_monday_ablation.py`.

So the count is complete and the single sitting is the only thing not witnessed. The builder's 698 passed / 27 skipped at the previous head plus the 74 tests this bundle adds is 772 and 28, which is what I measured.

---

## 2. Q1: the lock is not the stall risk, and the arithmetic says so

You asked me to make this explicit so the register does not leave the wrong inference available. Here it is.

The `L31` commit adds a shared `flock` around `verify()`. A reader who sees a new lock and a 30-second verification in the same file will assume the lock is what stalls a cycle. It is not, and the numbers are not close:

- **What was quadratic:** `walk()` in `_verify_locked` kept the head chain in a list and tested `cur in seen`, so walking 74,700 records did about 2.8 billion comparisons. Measured on this box at `0cde5e6`: 2,000 records 0.04 s, 5,000 0.16 s, 10,000 0.57 s, 74,700 **29.2 s**. That is the 30 seconds, and it is L28.
- **What L28 changed:** `seen` became a set beside the list. The walk is now O(n) and the test's budget is the arithmetic stated in the code: `FULL_DAY_RECORDS = 74700`, full report under **5.0 s**, tail report under **2.0 s** and under a fifth of the full. All four assertions pass.
- **What the lock costs a writer:** the writer holds the exclusive lock for one append, and a reader holds shared for the length of the read it is doing. So the writer's wait is bounded by *the longest read in progress*, not by one append. During the day that read is the tail report, which is now under 2 s and normally milliseconds. At pre-open and at the 15:52 confirmation it is the full report, under 5 s at the day's full record count. Before L28 the same wait was 29 s and growing with the day, which is what pushed the flatten past 15:50.
- **What the lock cannot do:** readers do not exclude each other (`LOCK_SH` is compatible with `LOCK_SH`), so the watchdog, the portal and a timer can all verify at once. The watchdog is not stalled by a reader. Nothing in the lock path sleeps or retries: `acquire_lock` is `LOCK_NB`, `_os_lock` is a plain blocking `flock` on a separate file descriptor per caller, and `report()` takes the shared lock around `verify()` and again around `_tail_report()` (both shared, so nesting cannot deadlock).

One consequence worth knowing rather than fixing: a full report holds the shared lock for its whole run, so a writer arriving during a 5-second pre-open verification waits 5 seconds. That is inside the cycle's minute and it is not the flatten path.

**The lock is right.** The cost that mattered was the walk, and L28 removed it.

---

## 3. Q2: where the L30 fix landed, in the builder's own terms

The builder is right about the reader and I am withdrawing the "call-site defect" framing.

`signals.session_open` is a two-line wrapper over `session_open_detail`, so there is one reader. `session_open_detail` finds the open by scanning for a bar whose *timestamp* is 09:30 and, failing that, takes the first bar that traded and computes `late_open` from that bar's timestamp. Its contract is timestamp-based, and for the live path (API bars, every row stamped) that contract is complete. It is not a function that cannot answer; it is a function that answers a different question, correctly, for rows that carry a time.

The replay's rows are minute-indexed by construction, so the fix reads the minute there rather than handing the shared reader a timestamp it would have to invent: `late_open_minute(bars)` in `monday/replay/engine.py`, `monday/signals.py` untouched. On the fixture in the new test, a name whose 09:30 minute did not trade now records `open_late_minute = 1` instead of the always-null field it used to record.

**So: it is a second implementation of one rule, and I would accept it, because the thing that guarantees the two agree is not the function, it is the invariant.** `monday/replay/bars.py` is the guarantee, in two lines of its own docstring and code:

- `normalise` gives every row its session minute from its own timestamp, and **refuses** a row whose `i` disagrees with its `t`, and refuses a row with neither;
- `minute_index` places each row at `int(b["i"])`, so the list position *is* the row's minute for every non-None row;
- `session_minute` is the one 09:30-based mapping in the tree.

Position = `i` = session minute = what the live reader computes from `t`. Under that invariant the two implementations cannot disagree on a row that has a timestamp, and the replay can still answer on a row that does not.

**Where it could still diverge, and what would show it.** `late_open_minute` does not actually read the row's `i`; it returns the `enumerate` index of the first non-None row:

```python
for i, b in enumerate(bars):
    if b is None:
        continue
    return None if i == 0 else int(i)
```

Its docstring says "the minute is already known and is read from the row". The code reads the position. Those are equal only because `minute_index` pads from zero, and that is the single assumption the whole agreement rests on. Hand it a list that is not padded (a fixture built as `[bar_i5, bar_i6]`, which `minute_index` would have padded but a hand-written fixture would not) and the replay says "exact open" where the live reader says five minutes late. One line makes the docstring true and removes the assumption:

```python
return None if int(b["i"]) == 0 else int(b["i"])
```

**The test that would catch a real divergence** is missing, and it is one assertion: run both readers on the *same* bars. The new test asserts `live.session_open(stamped) == (10.0, 1)` and, on a different fixture, `late_open_minute(bars) == 1`. Two fixtures, each answering 1, is weaker than one fixture both readers answer. With timestamps present both readers can answer, so `late_open_minute(stamped) == live.session_open(stamped)[1]` is the assertion that pins them together; on a padded day with a gap it also covers the case that matters.

**Verdict:** right side of the line, with the row below (`L33`) as the price. Not a second source of truth, because the source of truth is `bars.normalise`, and it is enforced.

---

## 4. What this bundle fixed, and what I verified by reading

- **L28** (`aab663c`): `report(tail=True)` verifies the records appended since the last full report, plus the head and the manifest, and nothing older. The checkpoint is in memory only, so a restarted process does a full verify first. The blind spot is real, tested, and stated in the code and the test: an edit *before* the checkpoint passes the tail and fails the full. Full verification stays at pre-open, at the 15:52 confirmation and in `monday.engine verify`, and `close` runs in its own process, so it does a full verify. Accepted.
- **L31** (`be6b30c`): `verify()` takes the shared OS lock, so a reader cannot land between the record write and the head replacement. The test holds the exclusive lock, starts a verify in a thread, sleeps 0.2 s and proves the reader was blocked, then proves no false `chain_broken`. Accepted.
- **The backstop** (`18d8806`): the kind strings it looks for are the ones the engine actually writes (`close_1550` at `engine.py:1241`, `close_confirmed` / `close_confirmation_failed` at `engine.py:1262`), so it will not false-alarm on a good day. It never writes the chain, never cancels, never sells, never flattens, and does not hold the lock while it sleeps; `probe_lock` uses the non-blocking `acquire_lock` and releases immediately, so the 15:51→15:56 loop cannot itself block a restarted engine. The lock-free silence is deliberate and stated. Accepted as written, with `L35` below as the gap between the code and Monday.
- **L29** (`b95397f`): a dry run no longer writes `tape-state.json` and no longer mutates the caller's state, so a plan can no longer mark the day fetched. Two tests, both failing at the base. Accepted.
- **L5** (`e430c2a`) and **L8** (`c35667b`): the cycle is now stamped on the order from `acc.cycle`, which `engine.py:977` sets from `self.state["minutes"]` before `acc.enter`, so the field is live in the live path; and an unfilled exit is kept pending and completed by `reconcile`, which sets the cooldown and the stop ban. Both verified. `L32` below is the residual.

---

## 5. New findings from this bundle

Numbered on from the register. Each has a test in the same shape as the others.

### L32. The cycle stamp is read before it is updated, and it stops updating at 15:30

**What is wrong.** `L5` made `acc.cycle` live, but `on_minute` runs in this order: `minutes += 1` (687), `acc.reconcile()` (692), and only later `_entries` (1002), where `acc.cycle = self.state["minutes"]` (977). So an order placed in cycle N is reconciled at cycle N+1 *before* `acc.cycle` has become N+1, sees its own cycle, and is not cancelled; it is cancelled at N+2. The net fires one minute later than the docstring says ("if the next minute arrives first, reconcile cancels any buy still open from an earlier cycle").

Worse, `_entries` returns at the top when the clock is outside the entry window (`engine.py:968-970`), before it touches `acc.cycle`. From 15:31 on, `acc.cycle` is frozen at the last entry minute, so `p["cycle"] != acc.cycle` is never true and the cancel net is **inert for the rest of the session** — including the 15:30 entry, which is inside the window and is the one most likely to still be working when the flatten runs. `end_of_cycle` does not cover it either: it only *returns* the ids of buys in the current cycle and its return value is discarded at `engine.py:1055`, under a comment that says "nothing rests past the cycle it was sent in".

**Where.** `monday/engine.py:977` (set), `:968-970` (early return), `:1055` (discarded call); `monday/accounts.py:375` (the comparison), `:794-804` (`end_of_cycle`).

**What it costs.** An entry that escapes the ten-second watcher at 15:30 rests until the flatten, and if it fills during the close it leaves a position the flatten has already passed. The watcher is the primary control and covers the ordinary case, which is why this is not a blocker; the net exists for the case where the watcher misses, and that is the case it does not cover after 15:30.

**How it would be tested.** Two tests. (a) Place a buy at 09:40 with `acc.cycle = N`; call `on_minute` for 09:41; assert the order was cancelled at 09:41, not 09:42. (b) Same, but the next cycle is 15:31: assert the cancel still happens. Fix for (b): move `acc.cycle = self.state["minutes"]` above the entry-window check, or into `on_minute` beside the counter.

### L33. `late_open_minute` reads the position, not the row's minute

**What is wrong.** The docstring says the minute is read from the row's own `i`; the code returns the `enumerate` index of the first non-None row. Equal under `minute_index`'s padding, different for any list that is not padded from zero, and the live reader would then disagree with the replay on the same row.

**Where.** `monday/replay/engine.py`, `late_open_minute`.

**What it costs.** Nothing today, because the only call site passes a `minute_index` list. It is a one-line dependency on an invariant that nothing in the function states, in the one place where the tree now implements a rule twice.

**How it would be tested.** `late_open_minute([None, None, {"i": 5, "o": 10.0}])` returns 5, and `late_open_minute([{"i": 5, "o": 10.0}, {"i": 6, "o": 10.1}])` returns 5. Both currently return 2 and None. Plus the agreement assertion in section 3.

### L34. The replay command runs the day with no accounts, so the scripted day proves nothing about orders — **fixed at `3e46019`, see section 7**

**What is wrong.** `monday.engine replay` builds its own engine: `engine = engine or MondayEngine(home, market=ReplayMarket(...))`. `attach_accounts()` is never called on that object. `main()` calls `eng.attach_accounts()` (1557) on a *different* engine, the one it discards for this command. So `self.accounts` is `{}` for the whole replay: `_entries` iterates over nothing, no order is sent, no fill, no exit, no position, and `close()` / `confirm()` succeed trivially over zero accounts.

**Where.** `monday/engine.py:1499` (`replay`), `:1557` (`main`), `:142` (`attach_accounts`).

**What it costs.** This is the command the docstring calls "the VPS acceptance run", and it cannot show a trade. Run tonight as written, a clean scripted day would report `close_1550` and `close_confirmed` with empty account results, and would look like a pass. That is the worst shape a gate can have: a green run that proves less than it appears to. It also blocks the Monday condition as written, because the condition is "one full scripted day runs clean" and there is currently no way to run one that includes an order.

**How it would be tested.** `test_replay_attaches_both_accounts`: a script with one minute and fake clients, assert `len(out[0]["entered"]) == 1` and a `buy` record in `decisions.jsonl`. Fix: `engine.attach_accounts(clients)` in `replay()`, with a fake client for a scripted run and the paper clients when `--paper` is passed.

### L35. The portal and the day's report now publish the tail's counts as the day's

**What is wrong.** `_mark_and_publish` now calls `report(tail=True)`, and the tail report returns `total_records` = the number of records *appended since the checkpoint* (about 5) and `records_in_head_chain` = `None`. Those two fields go straight to `portal.py:72-73` (`records`, `in_head_chain`) and to `report.py:402` (`integrity.records`). During the session the page the monitor reads will show a record count of a handful instead of the day's tens of thousands, and a null where the head-chain length was.

**Where.** `monday/chain.py` (`_tail_report`), `monday/engine.py:1187` and `:1212`, `monday/portal.py:72-73`, `monday/report.py:402`.

**What it costs.** A number on the page that is wrong for the whole session, in the one field a human uses to see the log growing. It also removes the only cheap cross-check a monitor has that the chain is being appended to.

**How it would be tested.** Build a chain, full report, append three records, tail report: assert `total_records == full["total_records"] + 3` and `records_in_head_chain` is not `None`. Fix: keep the last full verify's totals on the instance and add the tail to them.

### L35b. The backstop has no unit and no entry point, so nothing will run it on Monday — **fixed at `3e46019`, see section 7**

**What is wrong.** `monday/backstop.py` has a `run()` loop, and its own docstring says "the loop the timer unit runs". There is no `paper-backstop.service` or `.timer` in `monday/deploy/` (the directory holds engine, preopen, close, confirm, watchdog, backup), no `python -m monday.backstop` entry point (`run()` is only reachable by import), and `monday/deploy/README.md` does not mention it. The module and its five tests exist; the wire does not.

**Where.** `monday/deploy/`, `monday/backstop.py` (no `__main__`), `monday/deploy/README.md`.

**What it costs.** The answer to "what proves the close ran when the engine holds the lock" is currently a module nobody invokes. On Monday the flatten and the zero check can both be silently skipped exactly as before, with the alert sitting in a file that is never written.

**How it would be tested.** A test that reads `monday/deploy/` and asserts a backstop unit exists and that its `ExecStart` names a command that exists. Fix: `paper-backstop.service` (Type=oneshot, `ExecStart=/usr/bin/python3 -m monday.backstop`) with `OnCalendar=Mon..Fri *-*-* 15:51:00` and a `__main__` in the module, plus a line in the deploy README and the install command.

---

## 6. Where that leaves the Monday condition

The four things I asked for are all in and verified: L8 and L5 with their tests, L28 with its budget stated in the code, the backstop with its five tests, and L31 and L30 fixed. Nothing I ran failed.

The condition I set was "one full scripted day runs clean on the fixed code before the open". The two wiring items that stood between the tree and that condition are closed (section 7); what is left is running the day.

## 7. `3e46019`: L34 and L35b verified

Bundle `orb-full-2026-12-13-0129-8238316a.bundle`, sha256 `bd951f4322272c97f7b8cdf7b167b461771fdd9fe5c00a3fcdc3b4a10629e47d`, complete history, head `3e46019`. Six tests in `test_monday_replay_accounts_l34.py` and `test_monday_backstop_unit_l35b.py`, all pass.

**L34 — yes, in the right place.** `if not engine.accounts: engine.attach_accounts()`. It attaches when there are none, and it leaves a caller's accounts alone when there are: `test_an_engine_passed_in_with_accounts_keeps_them` asserts `eng.accounts == before` after a replay driven with a prepared engine, so an unguarded re-attach would fail a test. The pair is right as well — one test drives `replay(home, script)` with no engine, exactly as the acceptance path does, and the other asserts that a scripted day with accounts fills and flattens, so the first cannot pass because nothing ever trades.

Reservation, about the invocation and not the fix: on the VPS the acceptance path injects no clients, so `attach_accounts()` builds real paper clients from the creds files. With placeholder creds the run 401s and never fills; with real paper creds a scripted day sends real paper orders priced from invented quotes. The run is hermetic only when the harness passes an engine carrying the fake broker, which is what the test does and what `SCRIPTED-DAY-2026-12-14.md` says to do.

**L35b — yes on the unit, timer and entry point; no on the install step as written.** `OnCalendar=Mon..Fri 15:51 America/New_York` with `Persistent=false` and `AccuracySec=1s`; `TimeoutStartSec=600` covers the 15:51 to 15:56 loop; `ExecStart=/usr/bin/python3 -m monday.backstop --home /opt/pt-sessions/current` with `WorkingDirectory=/opt/paper-trading-orb` so the module resolves, and the same home the engine and the close unit use, so it reads the `decisions.jsonl` the engine actually wrote; `main()` parses `--home`, falls back to `PT_HOME`, and `__main__` exits with it.

What is wrong is one line of `monday/deploy/README.md`: line 28 still enables `paper-preopen.timer paper-close.timer paper-confirm.timer paper-backup.timer`. The glob on line 25 copies the backstop unit in, so it is installed and never enabled, which is the same shape as the defect it was written to close. Add `paper-backstop.timer` to that line, and a row to the table below it.
