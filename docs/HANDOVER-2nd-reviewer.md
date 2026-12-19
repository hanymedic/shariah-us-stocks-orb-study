# Handover from the code reviewer, 13 December 2026, session 2

For whoever takes this seat next. The tree under review is `f3b465a` (tag `shard-roundtrip-note`), and
`cb6ebab` on top of it adds only `portal/`. Written so you can tell, from this page alone, what was
checked, what was assumed, what is open, and which of the open things will make you wrong if you trust
them.

## Verify the bundle before you trust anything

The bundles carry `refs/heads/code/merged-2026-12-12` and tags. `main` is a different branch and is not
in a code bundle, so a `portal/` you were told is "on main" may not be anywhere you can see. Check the
sha256, then `git bundle list-heads`, then `git rev-parse <head>^{tree}`. Two things bit me:

- **I made my own `main` alias** for the code branch in my clone and then believed my own note about it.
  A ref is not a fact until you resolve it.
- **`cb6ebab` committed the dashboard at `portal/portalsave/`,** not `portal/`. The files are byte-identical
  to the zip everyone has been passing around; the path is not. Contents matching is not the tree matching.

## Corrections to the handover you were given

The previous handover is accurate about the seven things it lists. Three of its characterisations need
amending, and the amendments are the ones I would most want handed to me:

- **L25, the report's headline.** "Two populations for one statistic, and the wrong one is in the table a
  reader quotes" is right about the level and misleading about the significance. The t-statistic is
  essentially invariant to padding a sample with zeros - 2.99 trading-only against 2.96 all-session on the
  300-of-1,250 case - because the standard error falls by the same factor as the mean. The level was the
  error; the significance was never wrong. Do not let the earlier wording be quoted as though the t moved.
- **L18, the paired ledger.** "Modelled, not measured" is exact. Add one line when the number is used:
  both exits fill at the same bid at the same instant, so the A/B difference is a lower bound on what the
  runner costs in a thin minute. It is the cost of the rule, not the cost of the rule under a queue.
- **L35's withdrawn row.** The fact in it is still true - `portal.py:38` and `report.py:247` each build their
  own `Chain` and call `report()` - but it is a cost, not a defect. Do not re-file it.

## What I verified, and how

- **L25 (the report's headline statistic), both directions and by mutation.** Reverted `per_session` to
  `list(by_day.values())` in a worktree: the two-session test fails (1000.0 vs 500.0), the other two pass.
  Also reverted it against the *first* version of the end-to-end test, which still passed - that test ran one
  session where `days == days_traded == 1`, so it pinned the column label and not the statistic. That is the
  single most useful thing I learned all night; see "both directions" below.
- **GR-1's fixtures, by mutation.** Reverting the entry window to the old fixed 15:30 fails the 12:35 test;
  reverting `force_flat` fails the heartbeat assertion; reverting `at_close` fails the B quote-defect test.
  The engine's `_entries` does read the day's `flat_by`: with `_decision_quote` stubbed, the old window
  enters at 12:35 and the new one does not.
- **The shard round trip, by running it.** `_dump`/`_load` now carry `flat_i`, `flat_at`, `tradable_count`,
  `vwap_source`. They still do not carry `no_bid_exits`, which `report.build` reads through `getattr` and
  `render` prints only when non-zero: live 3, merged 0. Latent, because the run is one process.
- **GR-3's deadlines, by running them.** `backstop.deadlines(home, day=...)` never uses `day` and never
  checks `session_date`, so a state file from the previous session is trusted. A dead engine on a half day
  therefore waits for 15:50 - the defect GR-3 exists to fix, in the case the nets exist for.
- **The dashboard's index contract, by building one.** `monday/replay/index.py` writes
  `paperdesk.replay-index/1` and `cli.py` calls `IDX.write` on both paths. I built an index from three
  DayResults, wrote it, and ran the portal's `validate_index` and `Performance(source="replay")` over it:
  `ok: true`, no warnings, mean = pnl/sessions. The replay side of the contract exists.

Suite at `f3b465a`, everything except `test_day_simulation.py`: 757 passed, 28 skipped, 0 failed.

## What I could not check, so do not assume it

- **No real tape, no exchange calendar on this box.** Eleven audit tests skip for that reason. Every
  "real day" claim in a test name is a synthetic fixture; read the fixture, not the docstring.
- **`test_day_simulation.py` (73 tests, ~8.5 min) was not run by me at any head after `b95397f`.** It covers
  the whole-day invariants, which is exactly what R1-R7 changed.
- **No browser.** I read the front end and cropped the screenshots to read the pixels; I never ran the JS.
- **The live path has never run end to end.** The Monday scripted day is the first time.

## The vocabulary trap, which is the thing I would most want to be told

"Verified in both directions" in the handover means *the new test fails at the previous head and passes at
this one*. That is weaker than it reads. A test can satisfy it and still not test its subject:

- the L25 end-to-end test failed at `baacd1a` only because the column header did not exist yet;
- `test_condition_seven_is_not_assumed_when_no_quote_can_be_had` kept passing after GR-1 made its stub
  day's entry window empty, so its `entries == 0` assertion was satisfied by the window, not by condition 7;
- the GR-1 12:35 test returned `{}` at every minute until `_decision_quote` was stubbed, so it would have
  passed with the bug restored.

The check that catches all three is: **revert the rule behind the test and confirm the test fails.** Do that
for every fixture you are asked to trust, and say so when a fixture cannot bite because it never reaches the
code under test.

## Open, in the order I would look

1. **GR-3's `deadlines()` trusts a stale `state.json`.** One line: use state only when `session_date` is
   today, else fall through to the calendar. Until then the nets fire at yesterday's close on the day the
   engine is dead.
2. **GR-3's units can die quietly.** Timers are `Persistent=false` and the services are oneshot with no
   `Restart=`, so a reboot between 12:40 and the deadline loses the day's close with no retry.
3. **The L35b test asserts the first hop only.** `deadline.run(kind="backstop") -> backstop.run` is untested;
   GR-3's runner test injects `run_command` and bypasses that branch.
4. **The dashboard's contract contradicts the replay's writer.** `docs/replay-index.md` says a day a book did
   not run is "absent, not zero / no row at all"; `index.py` seeds an idle zero row for every declared book
   on every session. The writer has the L25 rule; the doc has the rule that would reintroduce L25 in the
   dashboard's day mean, and `validate_index` would pass such a file.
5. **`serve.py` on `0.0.0.0`.** No auth, unbounded threads, a full rebuild per `/api/performance` request, and
   exception text echoed to the caller - on the box that holds the broker keys.
6. **The dashboard screenshots are stale.** Totals match the shipped fixture; every ±95% band differs, and the
   R histogram shows 393 trades at mean -0.129 where the fixture has 383 at +0.028. They prove the renderer.
7. **`no_bid_exits` is dropped by `_dump`/`_load`.** Nothing exercises sharding today.

## Standing facts that cost an hour to rediscover

- Two reviewer identities; cite a `RESPONSE-*` document by its header, never its filename or the register.
- The register's row dates are out of order and some run ahead of the clock. Cite by version number.
- The seal has no tree field; the run names its tree in the report header by commit and tree hash.
- `python -m monday.engine replay` is only hermetic with a fake broker injected.
- The tape pull runs as one process with `--workers 8`; never two on one `--out`.
- A declared decision latency above 60 s raises rather than clipping.

## How I would want to be judged

Every finding above is a claim about code I read or a run I made, and the ones that mattered came from
running the thing rather than reading it. Where a claim of mine is wrong, the cheapest way to show it is to
revert the rule and see whether the test still passes. If it does, I was wrong.
