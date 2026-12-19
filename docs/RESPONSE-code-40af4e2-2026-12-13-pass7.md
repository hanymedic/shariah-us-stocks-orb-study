# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 7 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, zip sha256 `a29dde18…`, line numbers this tree's.

**Scope, time-boxed:** the tape fetcher (`monday/replay/tape_fetcher.py`, 462), the coverage gate (`tape_coverage.py`, 555, read to the entry requirement) and the verification half of `monday/chain.py` (120-282). Two findings.

**What holds up in these three.**
- The coverage gate computes its requirement with the replay's own functions on the replay's own inputs, and refuses to invent a quote: a minute it cannot fetch stays absent and the replay refuses the entry. That is the right shape, and the two-pass pending counter is honest about what it has not yet computed.
- The fetcher decides nothing: the pull list is the gate's. Its rate limit, backoff on 429 and 5xx, and per-day resume state are all there.
- `chain.verify` recomputes every hash, rejects duplicates, checks the manifest count and last hash per file, allows a genesis restart only at a logged boundary, accepts the session carry, and walks reachability and in-file order. Friday's chain defects are all covered.

---

### L28. Chain verification is quadratic, and it runs on every cycle

`Chain.verify` (`chain.py`, 132) walks the head chain in `walk` (258). The loop tests `if cur in seen` where `seen` is a **list** (264) and appends to it (266), so the walk is O(n²) in the number of records. `report()` (271) calls `verify()`, then re-reads every file again to count records.

`engine._mark_and_publish` calls `self.chain.report()` on every cycle, and `close()` calls it too. The chain covers `bars.jsonl`, which is 190 names x 390 minutes = 74,100 records by the close.

Measured on this tree, a single-file chain built with the module's own `recompute_hash`:

| records | verify() |
|---|---|
| 2,000 | 0.04 s |
| 5,000 | 0.16 s |
| 10,000 | 0.57 s |
| 74,700 | 29.2 s |

`report()` on the 74,700-record chain took 30.3 s.

**Cost.** By mid-afternoon each cycle spends seconds re-verifying the whole day, and at the close it spends about thirty seconds on this machine. A 1-vCPU VPS is two to four times slower, which puts the cycle past its own minute: `run_session` sleeps to the next boundary after the cycle ends, so minutes are skipped, and the 15:50 close is taken on the first iteration after the cycle that overran. A flatten that lands at 15:51 or later is the one thing the session must not do, and the 15:52 confirmation would then find positions and alert rather than prevent.

**Fix.** Two lines and a cache: `seen` becomes a set (or a dict keyed by hash) in `walk`, and the cycle verifies the tail since the last head it saw rather than the whole day. A full verify stays for the close and for `engine verify`.

**Test.** Build a 74,700-record chain as above and assert `verify()` completes in under two seconds; and a cycle at 74,000 records finishes inside its minute on the target box.

### L29. `--dry-run` writes the resume state and marks every symbol done

`tape_fetcher.fetch_day` (212), dry-run branch (260): it writes `state[day] = {"done": sorted(done | set(per_symbol)), ...}` and calls `_write_state(out, state)`. The CLI's own help for the flag (403) says "one day, counts only, no writes".

A real run afterwards reads that state (`done = set((state.get(day) or {}).get("done") or [])`, 229) and skips every symbol: no calls are made, no tape file is written for the day, and the day is recorded as done with zero quotes. The coverage gate will then report the day's minutes as never pulled, which is true but hides why.

**Cost.** A dry run is the natural first thing to do on a new day, and doing it costs the day's fetch. On a five-year pull that is a silent hole in the tape, and the tape is the input every figure depends on.

**Fix.** In the dry-run branch, write nothing to the state file, or write it to a separate `tape-dryrun.json`.

**Test.** Dry-run a day with one qualifying symbol, then run it for real against a fake source: assert the real run issues at least one call and writes a tape file.

---

## What this means for the run

L28 is a live-path defect and it is cheap: one line in `walk` removes the quadratic term, and a tail check removes the per-cycle cost. Left as it is, the risk is not a wrong number but a late flatten on the box, which is the failure the session is designed around.

L29 is a replay-input defect: it costs a day's tape, not a trade.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
