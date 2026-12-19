# Verification of the six commits, head `0cde5e6` (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.

**Method.** Full bundle, sha256 `c0d32b98…`, fetched into a clean repository; `40af4e2` present as a commit; a worktree at `40af4e2` with each commit's test files copied in. For every commit the named tests were run twice: at the fix, where they must pass, and at `40af4e2`, where they must fail. The full fast suite (every test except the whole-day simulation) was run at both ends for regressions.

**Result: all six commits do what they claim, and nothing that passed at `40af4e2` fails at the head.** One test fails at the head, and it fails at `40af4e2` too: it is pre-existing, not a regression, and it is reported below as L30.

| commit | named test(s) | at the fix | at 40af4e2 |
|---|---|---|---|
| `427617e` R1 | `test_replay_r1_exit_timing.py` (1) | pass | fail: "an exit was booked on or before the signal bar 14, before the order existed" |
| `3504635` R2 | `test_replay_r2_fill_minute.py` (3) | pass | 3 fail: target on the first full bar not taken; a high on the fill bar books a target; a low on the fill bar stops without `ambiguous` |
| `4c75f76` L15 | `test_monday_lock_l15.py` (3) | pass | 2 fail: the timer command built the engine and wrote the log; two processes forked the chain. The third (the engine's own lock) passes on both, as it should |
| `151e7d5` workbook | the four `test_universe` tests | pass | 4 fail: manifest hash, membership, `--check`, byte-for-byte rebuild |
| `b3078f5` manifest | `test_universe.py::test_manifest_hashes_match_the_files` | pass | fail |
| `0cde5e6` L13 | `test_monday_quote_series_l13.py` (3) | pass | 2 fail: the decision quote refused while a streamed quote was on the wire; the series held only the snapshot. The third passes on both (see below) |

**Suite, both directions.**
- `40af4e2` without the new tests: **5 failed, 664 passed, 28 skipped.**
- Head `0cde5e6`: **1 failed, 680 passed, 28 skipped.**
- No test that passed at `40af4e2` fails at the head. The four universe failures and the manifest failure are gone, which is what the workbook and manifest commits are for.

---

### L30. The head is not green: `session_open` loses `late_open` for a bar that carries only its minute index

`tests/test_replay_missing_bar_consumers.py::test_a_name_with_no_0930_bar_takes_its_open_from_its_first_bar_and_says_which_minute` fails at the head and at `40af4e2`:

```
assert live.session_open(bars) == (10.0, 1)
E  assert (10.0, None) == (10.0, 1)
```

`signals.session_open_detail` (`signals.py`, 278) finds the late open's minute with `bar_dt(first)`, which needs `t`. The tree's own bar contract (`replay/bars.py`, 3-8 and `normalise`) says a row with an explicit `i` and no timestamp is a fixture and "the index is taken as the minute". So the shared function does not honour the shape the tree defines, and `late_open` is None for every index-only bar.

**Cost.** In the replay the pull stamps every bar, so the figure survives there; but the test that pins the owner's answer on the late open cannot pass, the suite is red at the head, and the acceptance record's "fast suite passed 288" predates this test. A red suite at the head is also the state in which every later fix will be judged.

**Fix.** In `session_open_detail`, when `bar_dt` returns None, take the minute from `b["i"]`.

**Test.** The existing test is the test; it must go green without changing its fixture.

### L31. The L15 lock serialises writers and not readers, so the watchdog can see a torn chain

`Chain._os_lock` is taken in `append` and `start_session` only. `verify` and `report` read without it. `_append_locked` writes the record line first and replaces `head.json` second, so a reader that arrives between the two sees a record that the head does not cover: `head not in tips`, and `verify` returns "head is not the last record of any log file".

`monday.watchdog state` runs `verify` against the live session while the engine appends, and the heartbeat's `chain_ok` is written by the engine itself after `report()` in the same process.

**Cost.** A false `chain_broken` alert, on a box where the alert channel is a file someone has to read, is the fastest way to teach the reader that the chain alert means nothing. The probability per check is small and the checks are frequent.

**Fix.** Take a shared lock (`flock(LOCK_SH)`) in `verify`/`report`, or verify twice and only report a break when two consecutive verifies agree.

**Test.** A writer appending in a loop while a reader verifies in another process: assert no verify reports broken.

---

## The two questions

**L13's third test.** It is a real guard, not a test that proves nothing, and it should stay. The old code failed in the direction of over-refusal, so a test of "a stale snapshot with nothing fresher is still refused" can only pass on both trees; that is what a guard is, and its value is prospective: it pins the boundary this fix could have crossed by turning the age gate off. But it guards the old behaviour and not the new risk. The fix added a second source to `quote_at`, the current quote, and nothing tests that a quote **newer** than the decision moment is ignored. Add one case: a current quote stamped after `when`, and assert `quote_at` does not return it. That is the path where a look-ahead would enter, and today it is untested.

**L15's lock paths.** No half-written state on the quiet exit: it happens before `MondayEngine` is constructed, so nothing opens the state file, the log or the broker; the only write is `lock_skips.log`, which is outside the chain, and the test proves it by spying on the constructor and checking the log directory is empty. No lock taken and not released: `flock` is released by the kernel when the process exits, including a crash, and every blocking call inside a locked command is bounded (HTTP 20 s, `cancel` 8 x 0.25 s, `await_fill` 6 x 0.5 s), so the worst case is a long hold, not a permanent one. `run` is correctly outside `WRITING_COMMANDS` because `run_session` takes the lock itself; putting it in both would deadlock on its own lock. Two residual risks: the engine holds the lock all day, so the 15:52 confirm timer can never run and the zero-position check depends on the engine process, which is the backstop decision; and L31 above, the unlocked reader.
