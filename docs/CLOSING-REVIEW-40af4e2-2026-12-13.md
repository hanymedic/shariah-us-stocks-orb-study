# Closing note from the reviewer, 13 December 2026

Not findings. This is what I read, what I did not, what I would fix first, and where I stand. The findings are in the seven `RESPONSE-code-40af4e2-2026-12-13*.md` files, and the readings I am less than certain of are in `REVIEW-CERTAINTY-40af4e2-2026-12-13.md`.

## What the review read

Roughly 10,500 of the tree's 16,600 Python lines, in seven passes:

- **Pass 1:** the replay's day loop, books and signals; the live signals, the live virtual books, the live entry limit, and the costs in every module.
- **Pass 2:** the live cycle (`monday/engine.py`), the two accounts (`accounts.py`), the ten-second window (`entrywatch.py`).
- **Pass 3:** the market data (`marketdata.py`), the systemd units and timers, the chain writer, the pre-open inputs.
- **Pass 4:** the paired ledger (`ledger.py`) and every place that drives it.
- **Pass 5:** the report, the watchdog, the universe, the portal.
- **Pass 6:** the replay's report, the shadow book.
- **Pass 7:** the tape fetcher, the coverage gate, the verification half of `chain.py`.

## What it did not read

About 5,900 lines, and they are not small:

- `monday/replay/portal-performance-checker.py` (1,055): the portal's own performance checker.
- `monday/replay/cli.py` (822), `port_scenarios.py` (737), the rest of `tape_coverage.py` (555), `corporate.py` (363), `missed.py` (338), `quote_source.py` (220), `candidates.py`, `index.py`, `holdout.py`, `bars.py`, `sample_days.py`, `size_tape.py`.
- `monday/history.py` (485), `ablation.py` (527), `acceptance.py` (245), and most of the replay package's tooling.

Two of those matter more than their line count. `port_scenarios.py` is how the base repository's 20 scenarios were brought across, and `cli.py` is the replay's whole command surface, including the holdout guard and the store it reads. Neither has been read by me, and neither should be treated as reviewed.

## What is fixed and verified

Verified in both directions against `40af4e2` (`VERIFICATION-0cde5e6-2026-12-13.md`): **R1, R2, L15, L13, the workbook restore and the manifest re-pin.** Each commit's named tests fail at `40af4e2` and pass at the fix, and no test that passed at `40af4e2` fails at the head. The fast suite went from 5 failed and 664 passed at the base to 1 failed and 680 passed at the head.

Verified in both directions again at `b95397f`, the head of the last bundle of the night (`VERIFICATION-b95397f-2026-12-13.md`): **L5, L8, L28, L30, L31, L29 and the backstop.** Thirty tests pass at the head; twelve fail and one cannot import at `40af4e2`. The head's full suite was then run to completion: **all 800 tests executed, 772 passed, 28 skipped, 0 failed.** It took eleven batches because one sitting does not fit inside the per-call limit here, so the count is complete and the single sitting is the only thing not witnessed. Nobody should compress that into "the suite passes".

## What I would still fix before Monday

The three code items I named last time are in and verified: **L8, L5, L28 and the backstop**. What is left before Monday is wiring, not logic, and both items are small enough to land tonight.

1. **L34 — closed at `3e46019`.** `replay()` now attaches the accounts when it has none and leaves a caller's alone when it has them, and the test asserts both halves plus a scripted fill. One reservation travels with it: on the VPS the acceptance path injects no clients, so those accounts are real paper clients, and a scripted day is hermetic only when the harness passes the fake broker. That is a harness line, not a tree line.
2. **L35b — closed at `3e46019`, with one line still to add.** The unit, the timer and the entry point are all correct against the obligation: weekdays at 15:51 New York, `Persistent=false`, a 600-second timeout over the 15:51 to 15:56 loop, and `--home /opt/pt-sessions/current`, the same home the engine uses. But `monday/deploy/README.md` line 28 still does not enable `paper-backstop.timer`, so following the README installs it and never turns it on. One word on that line.
3. **L35, one field on the portal.** The cycle now reports from the tail, and the portal publishes the tail's `total_records` and a null `in_head_chain` as if they were the day's. During the session the page shows a handful of records instead of tens of thousands. Cheap to fix, but it is the number a monitor uses to see the log growing.

And three cheap ones that are not blockers: **L32**, the cycle stamp is read by `reconcile` before `_entries` updates it, so the per-cycle cancel fires a minute late and never after 15:30; **L33**, `late_open_minute` reads the list position where its own docstring says it reads the row's minute, one line and it no longer depends on padding; and the missing assertion that would pin the replay's late open to the live reader's on the same bars, which is one line of test.

## What I would still be uneasy about afterwards

**L18, the paired ledger.** Fixing the trigger mismatch makes the two paths comparable, but the ledger is still a simulation of two exits on the snapshot bid with a declared two-second latency and no tape prints. After the fix the A/B difference will be a modelled difference, not a measured one, and it is the number he will use to judge the exit rule. It is the right instrument; it is not yet evidence.

## Should Monday run

As it stands, **not yet, but only the scripted day is left.** Every code defect I named as a blocker is fixed and verified, the two wiring gaps that would have let tomorrow pass for the wrong reason are closed, and every test in the tree passes. What remains is one scripted day run on the acceptance home before the open, driven with the fake broker, judged by the twelve assertions in `SCRIPTED-DAY-2026-12-14.md`, with `paper-backstop.timer` enabled rather than merely installed.

**That run is the decision, not a formality.** It is the only thing in this whole review that shows the engine, with real accounts and real orders, closing a day flat on this code. Nothing above it substitutes for it: the tests prove each rule in isolation, the replay proves the model, and neither of them has ever watched a full session enter, fill, exit and flatten in one go. If it is skipped, or run in a way that cannot trade, the gate has not been met and the green above should not be read as if it had.

If that run is clean, run it. If the day cannot be made to trade, or the backstop timer is installed and not enabled, **do not run it**: a scripted day that passes without an order is not evidence, and a flatten nobody watches is the same position we were in this morning.

That is my position, not a recommendation to move his gate. The gate is his.
