# Handover: running the five-year replay sharded

Written 2026-12-13 03:25 EET, at the end of the session that proved the merge. For whoever runs
the five-year replay in the next few hours. Read this before starting the run, not during it.

Branch `code/merged-2026-12-12`, head `d33b967`, 49 annotated tags. Nothing is deployed, nothing is
pushed, Friday's engine tree is untouched.

---

## 1. The command, and what it needs

One process per shard, all against the same store and the same output directory:

```
python3 -m monday.replay.cli --store <store> --out <out> --days <days.json> --shard i/n
```

then, once every shard has exited 0:

```
python3 -m monday.replay.cli --store <store> --out <out> --merge n
```

- `--merge` reads `shard-0.json .. shard-(n-1).json` and writes `report.md`, `report.json`,
  `index.json`, `data_gap.jsonl`, `splits_applied.jsonl`.
- There is no lock in the replay CLI (the single-instance lock is the live engine's), so the
  shards can run concurrently.
- Each shard writes only its own files: `shard-i.json`, `data_gap-shard-i.jsonl`,
  `splits_applied-shard-i.jsonl`. They do not collide.
- `--no-coverage-gate` and `--no-session-calendar` are fixture flags. Do not use them on the real
  store: the coverage gate and the session calendar are the run's evidence.
- Do not run any shard from a dirty tree. See the watch list.

## 1a. The two flags the run cannot start without

**The holdout boundary.** A run with no seal in its output directory and no `--holdout-start`
refuses before it replays anything: it would otherwise replay the sealed days and only afterwards
write an index saying it had no boundary. Name it with `--holdout-start <YYYY-MM-DD>`. A scratch run
on a fixture store passes `--no-holdout`; the index it writes declares itself unbounded and is not a
result.

**The coverage gate.** The gate clears the tape under the run, and it runs in shards because one
process over the finished tape projects at about six hours. `--coverage` takes several documents -
repeat the flag or pass a comma-separated list. Every part must have verdict `pass`, and the union
of their days must cover every day the replay runs; a missing day is refused by name. Pass all the
parts to every replay invocation: each one only needs its own days covered, so the union covers
them. With more than one part the run writes `<out>/coverage.json` - the union of days, the summed
counts, `verdict: pass` only because every part's was, with its `files` listed - and the report
names that one file.

The union rule exists because a union that silently drops a day is a day the gate never read. A
combined verdict that said pass because most of the parts did would put a number on tape nobody
cleared, and nothing in the report would show it.

**The sequence, in order:**

1. **Pull** the tape for the run's window (the pull list from the gate's earlier pass).
2. **Four gate shards, in parallel**, over the finished tape, each writing its own document and its
   own pull list - `coverage-shard-0.json` .. `coverage-shard-3.json`.
3. **Replay**, passing all four parts as `--coverage` to every replay invocation (one process, or
   four shards followed by `--merge n`). The run refuses if any part failed or if the union misses a
   day, and it writes the merged `coverage.json` the register records.
4. **Merge** the replay shards if the replay was sharded, then read the report.

## 1b. Two operational facts the reviewer raised

- **`Restart=` on a `Type=oneshot` unit** needs systemd 244 or later. Record `systemctl --version`
  and the output of `systemd-analyze verify` on the three units before the run, so the unit
  definitions are known to be accepted by the systemd actually installed rather than by the one in
  the author's head.
- **`Persistent=true` on the timer** means a boot after the deadline runs the missed unit at once.
  That is correct for a safety net - the net should fire after a reboot - but it is written down
  here so that an after-hours close followed by a unit run reads as the net doing its job, not as a
  fault.

## 2. What was proven, and how

A sharded run equals a single-process run through the real path - separate `--shard` invocations
and a separate `--merge` invocation against the same store, never a call to `merge()` in a test.

Compared on a 28-session store with four shards, and again on an 8-session store with two shards:

| artifact | result |
|---|---|
| `report.json` | full recursive walk of every key and list element: 0 differences |
| `report.md` | byte-identical |
| `data_gap.jsonl` | byte-identical |
| `splits_applied.jsonl` | byte-identical |
| `index.json` | identical except its own `generated_at` timestamp |

The 28-session comparison was run twice: once with `--no-session-calendar`, and once with a
`session-overrides.json` declaring one 13:00 half day. Both matched, including the
`meta.qqq_coverage` block, which only exists when a session end is known.

That covers the per-book rows, the day counts, `no_bid_exits`, `no_quote_exits`,
`quote_defect_exits`, the QQQ block, `deployment`, `qqq_daily_returns`, `warmup_sessions`, the §9
missed block, `splits_applied`, and the index the replay writes.

It did **not** equal before the fixes below. The merged run took from shard 0 every block `run()`
computes from the whole results list. Those blocks were wrong in a way that looked plausible:
`sessions_seen` 4 of 8 with the §9 gate line reading "closed: 4 of 10 sessions", `warmup_sessions`
5 where the run's own answer was 20, `data_gap.file` naming a shard's file while no merged
`data_gap.jsonl` existed at all.

## 3. The fixes this rests on

Each is one commit, one annotated tag, and where there is a test it fails on the parent commit.

| commit | tag | what it fixes |
|---|---|---|
| `6add57e` | m-merge-run-blocks | merged §9 missed book rebuilt from per-day rows carried on each DayResult; gap rows concatenated, counted, and written as the run's `data_gap.jsonl`; run's `development_last_day`; `qqq_coverage` no longer invented as zeros |
| `daa27a4` | m-shard-no-calendar | `--shard` silently ignored `--no-session-calendar`; the shard branch never passed it to `run()` |
| `59aa9bf` | m-merge-warmup | `warmup_sessions` counted over the merged run against the earliest `first_tradable_day` any shard found |
| `ea44302` | m-merge-gap-order | merged gap log sorted into day order, so the file is byte-identical to the single-process one |
| `d33b967` | m-shard-splits-isolation | each shard writes `splits_applied-shard-i.jsonl` instead of all of them writing the run's file concurrently; the merged meta names `splits_applied.jsonl`, which merge writes |
| `7bfd004` | m-index-holdout-boundary | the index carries `holdout {start, rules_final}`; `validate_index` refuses a development index whose days reach the boundary |
| `5edbf08` | m-backstop-tests-pinned | the five backstop loop tests pin their instants, so they no longer pass by failing a broker call |
| `c841390` | m-deadline-docstring | the holiday behaviour in `deadline.py`'s docstring matches the code |
| `83f4e48` | m-holdout-required | no seal and no `--holdout-start` refuses **before** the replay; `--no-holdout` is the typed scratch case and marks the index unbounded |
| `8f0c8b8` | m-coverage-merge | `--coverage` takes shard documents; every part must pass, the union must cover the run's days, and the run writes one merged `coverage.json` |
| `f6eec48` | m-handover-3 | the run's sequence and the union rule's reason |
| (next) | m-rules-final-derived | `rules_final` is derived from the seal - unsealed **and** the run's rules hash equals the seal's - never set by a flag; `--rules-final` is an assertion the run refuses when the seal disagrees |

Suite at `d33b967`: 764 passed, 27 skipped, 0 failed - one `pytest -q --ignore=tests/test_day_simulation.py`,
empty TMPDIR, on the build box. `tests/test_day_simulation.py` (73) was green at `3e46019` and its
seeds 1, 3, 5 were re-run green after later changes; it is not part of that 764.

## 4. What was not exercised, and must not be assumed

- **190 symbols, the top-100 cut, the pool hash.** Every comparison above used a 3-symbol store.
  The ranking path ran in its trivial case. It is covered by its own tests, not by this comparison.
- **The tape fetcher and the coverage gate.** Not part of the comparison; the fixture store is
  fully covered and the runs used `--no-coverage-gate`. The multi-document coverage merge is
  covered by `tests/test_replay_coverage_merge.py`, not by an end-to-end sharded gate run: the
  first real use of it is the five-year run itself, so read its verdict before trusting the day
  coverage.
- **Five shards.** Two and four were compared. If you run five, that specific split is unrun -
  the arithmetic is the same, but say so in the report rather than implying it was tested.
- **Real-store memory.** See §5. This is the one number that decides four shards against five and
  it does not exist yet.

## 5. Peak RSS: do not extrapolate what was measured here

Measured on the 28-session, 3-symbol store: single process 6.9 s and 59 MB peak; four shards
1.7-1.8 s each and **49 MB max** per shard; merge 0.1 s and 20 MB. Per session: 0.246 s single,
0.257 s per shard.

Those are a synthetic store's numbers. 49 MB is mostly interpreter and code with a few MB of tape
on top; the real store is 190 symbols of real tape at roughly 48.5 s/session. What transfers is
the ratio - a shard costs about what the single process costs per session, plus a merge of about a
tenth of a second - not the absolute figures.

**A shard's peak RSS on the real store must be measured before choosing four shards or five.** One
invocation over a real slice under `/usr/bin/time -v`, or a wrapper that reports
`ru_maxrss`, is enough. Do not decide four-versus-five on an extrapolation from this store; a
wrong number there kills the run at hour two.

## 6. Watch list while the run is going

- **Max peak RSS across the shards**, as each one finishes, not the average, against the ceiling
  set by the real-store probe.
- **Wall time per shard.** A shard that lags is a store-read or tape problem, not a merge one.
- **`meta.trees.replay.dirty` must be 0** in the merged report, and `meta.trees.replay.commit` must
  be the tagged commit. A shard run from a dirty tree taints the whole report. This bit twice
  during the build, from editing between runs.
- **`meta.sessions_run`** in the merged report equals the number of sessions you meant to run, and
  the §9 gate line's numerator equals it too. That was the visible symptom of the original defect.
- **`meta.warmup_sessions`** matches what the single-process expectation says it should be.
- **`data_gap.jsonl` row count** equals `meta.data_gap.rows` and the sum of the shard counts.
- **No shard restarted mid-run** without being re-run whole: a partial `shard-i.json` merges as if
  it were complete.

## 7. Standing constraints, unchanged

- Do not deploy to the VPS.
- Leave Friday's artifact alone.
- Do not commit or push to the remote without authorization. Local commits and annotated tags are
  authorized and are what the tags above are.
- The Monday 20:00 ET live paper session gate is the owner's to move, not the runner's.
- Nothing in this handover is a claim that the five-year run has happened. It has not.

## 8. Known limitation to state in the report, not to fix

L18, the paired per-entry ledger, is a limitation to describe in the build report, not a defect to
close. The owner's instruction: do not try to make it measured tonight.
