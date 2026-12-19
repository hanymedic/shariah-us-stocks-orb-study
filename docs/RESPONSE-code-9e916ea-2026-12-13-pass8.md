# Response: the six commits after the review closed, `9e916ea`

Head `9e916ea` (`l35-chain-pass-label`), bundle sha256 `f6297ad77bda4d50cd012e35613f8e7c5fdfd1661b8e21a49fae9eec58378d97`, complete history. Six commits read as code: `d856cff` L32, `e0a5f08` L33, `930358e` L35b, `86a2e42` the fetcher, `f8961df` the runbook, `9e916ea` L35.

The four tests that come with them pass at the head: 37 tests across the five new files and the three I have been re-running, in 1.24 s.

The order below is deliberate. The answer about my own accuracy comes first, because it is the one that decides whether the rest of this file should be believed.

---

## 1. The boundary (Q4)

**Independently reviewed through `b95397f`, where the whole suite ran to completion (800 tests, 772 passed, 28 skipped, 0 failed) and the seven fixes were verified in both directions against `40af4e2`; `3e46019` (L34, L35b) read as code and its six tests run but not the full suite; the six commits to `9e916ea` reviewed as code at 02:00 on 13 December with their tests run, and their four fixes verified in both directions against `3e46019`.**

The both-directions result for the six, run after the first draft of this file: at `3e46019`, 19 of their 21 tests fail and 2 pass; at `9e916ea`, all 21 pass. The two that pass at the base are in the L35b file and are correct to pass — the unit, the timer and the entry point landed at `3e46019`, and only the README line that enables the timer is new in `930358e`. So the four new fixes each have a test that fails without them.

---

## 2. L35 did not reproduce as I wrote it. I was wrong, and here is exactly how (Q2)

You asked for my word rather than deference. My word is that **my row was substantially wrong, and the builder's narrower diagnosis is correct.**

What I claimed: the cycle switched to `report(tail=True)`, and the portal and the day's report published the tail's `total_records` and a null `records_in_head_chain` as if they were the day's, so the page showed a handful of records.

What the code at `3e46019` actually does:

- `portal.build_payload` (line 38-39) constructs **its own** `Chain(log_dir, files)` and calls `rep = ch.report()`. A fresh `Chain` has `_verified = None`, so that call is the **full** verify. The portal never saw a tail report.
- `report.py` (line 247-248) does the same thing: its own `Chain`, its own `rep = ch.report()`, full.
- And the number I said was wrong was never wrong. `_tail_report` starts each file's `count` at `chk["count"]` and adds to it, so `total_records` in a tail report is the day's **cumulative** count, not the tail's share. I read `total = 0` at the top of the function and stopped there. That was my error, and it is the kind that makes a whole row wrong.

What was actually true, and is what the builder closed: the **heartbeat** was built from the tail report (`engine.py:1212`, `chain_ok` and `records` from `rep`), the heartbeat is what the watchdog's state document reads, and nothing in either said which kind of pass produced `chain_ok: true`. So a monitor reading `chain_ok` believed the day's chain had been verified when only the records since the last checkpoint had. That is a real defect with a real cost, it is smaller than what I described, and it is in a different document.

Two of the three consumers I named do their own full verify and were never affected. I withdraw the row as written and restate it as: **a tail-strength pass reached a published field unlabelled, in the heartbeat and through it in the watchdog's state document.** The builder found that, not me.

One consequence worth recording, since it follows from the same reading: the portal runs a **full** chain verification inside `build_payload`, in its own process, on every publish. That is a second full walk per cycle beside the engine's own. After L28 it is under 5 s at the day's full record count and it takes the shared lock, so it is affordable now; before L28 it was a thirty-second full verify every minute. If the portal is ever moved onto the engine's cycle, that is the cost to remember.

**On the fix itself:** the labels are right. `report()` returns `verified: "full"` with `verified_since_checkpoint: None`; `_tail_report` returns `verified: "tail"` with the count of records this pass actually recomputed. The heartbeat carries both, the watchdog carries both through from the heartbeat, and the portal labels its own full pass. No consumer can now read a tail figure as a full one, and the field that could not be measured (`records_in_head_chain` in a tail pass) is left None with the reason in the code rather than filled with a plausible number. Accepted.

---

## 3. The fetcher, read to break it (Q1)

You are right that this is the commit the pull depends on, and it is the only one of the six where I found something I would not start a sixteen-hour pull without. Four findings, in the order I would fix them.

### L36. A 429 backoff does not slow the account down, and the concurrency made that worse

**What is wrong.** `_once` handles 429 and 5xx by sleeping `min(60, 2**attempt * 2)` seconds and retrying, and that sleep happens **outside** `self.pace`:

```python
except urllib.error.HTTPError as e:
    if e.code in (429, 500, 502, 503, 504) and attempt < 6:
        back = min(60.0, (2 ** attempt) * 2.0)
        self.log("backoff %ds on HTTP %d" % (back, e.code))
        self.sleep(back)          # no lock, no effect on anybody else
        return self._once(params, attempt + 1)
```

`last_call` is not touched either, so during one worker's 60-second backoff the other seven workers keep starting requests at the paced interval. Before this commit there was one worker, so a backoff *was* a global throttle by accident. With eight workers it is a per-worker one: the account keeps receiving 240 requests a minute while being told it is over its limit, which is how a 429 becomes a 429 storm, and at three in the morning with nobody watching it becomes a pull that spends four hours backing off.

**What it costs.** The pull is the one long-running step. This turns a transient rate-limit into a sustained one, and it does it silently: the log shows one worker's backoff lines while the other seven keep going.

**How it would be tested.** A fake source that returns 429 once for the first request and records every request time; run with `workers=8` and a fake `sleep` that advances a fake clock. Assert no second request starts inside the backoff window. Today that assertion fails: the other workers keep requesting.

**The fix, one field.** A shared `self.pause_until` set under `self.pace` when a 429 arrives, and `_wait_turn` sleeping out `max(interval_remainder, pause_until - now)` before stamping. That makes the backoff global, which is what the rate limit is.

### L37. One exception ends the whole pull

**What is wrong.** `main`'s day loop has no guard:

```python
for day in days:
    r = fetch_day(day, ...)
```

`_run` catches exceptions around the fetch itself, but not around `wait_for_memory`, and not around the result-consumption loop, and `fetch_day` can raise from the tape write. Any of those propagates out of `main` and the process exits, with 900 days still unfetched. There is no resume problem — the state file makes a restart cheap — but nobody is watching at hour nine to restart it.

**What it costs.** A sixteen-hour pull that dies at hour nine and waits for a human who is asleep.

**How it would be tested.** A source that raises on the third day; assert `main` logs the day, continues, and exits 0 with the other days fetched.

### L38. The state file and the tmp cleanup are safe for one process and unsafe for several on one `--out`

**What is wrong.** Two things assume a single writer:

- `_write_state` writes the **whole** `tape-state.json` from the copy this process read at start-up. Two processes on one `--out` each write their own view, and the last writer wins, so one shard's `done` entries are erased by the other's.
- `clear_stale_tmp` deletes every `.<name>.tmp` in `tape/`, `tape-empty/` and the root **at start-up**. If a second process is running, those are its in-flight writes. It deletes them, and the other process's `os.replace` then fails with the file gone.

**What it costs.** If the pull is run as N processes to make sixteen hours shorter — which is the obvious thing to do, and the pattern the replay runbook already uses with `--shard i/8` — then shards delete each other's work mid-flight and crash. If it is run as one process with `--workers 8`, none of this fires.

**How it would be tested.** Two `fetch_day` calls in two processes on one `out` with an injected slow write; assert neither deletes the other's tmp file and neither loses the other's state entries. Today both fail.

**What I would do.** Decide the topology before the pull starts and write it down: one process, `--workers 8`. That is a real answer, it is what the flags are shaped for, and it makes L38 a documented constraint rather than a defect. If the pull must be sharded, this commit is not safe for it as written.

### L39. Peak memory is the day, not the workers, and the floor cannot see it

**What is wrong.** `for job, got, err in ex.map(_run, jobs): results.append(...)` keeps **every** fetched payload for the day in `results` before a single one is assembled into the tape. `wait_for_memory` is called per job, before the request, so it pauses new work but does nothing about what has already accumulated. Peak memory therefore scales with the day's quote volume rather than with `--workers`, which is the opposite of what a pool is for.

**What it costs.** Less than the three above: a day's raw quotes are on the order of a hundred megabytes, and the tape itself is held anyway. On a machine with the 4 GiB floor in play it is survivable. I am listing it because it is the one place where the memory floor gives a false sense of protection, and the fix is three lines: `as_completed` and assemble each result as it lands, so the buffer never exceeds `workers`.

### Two more things I checked in the fetcher and did not find broken

- The pace itself is right: one lock, held across the sleep, one stamp per request, `last_call` from the start of the request, so with a 0.25 s interval and 0.6 s latency eight workers reach the account's cap and no more. The test that asserts eight workers are faster without being faster *per second* is the right test.
- A failed window still marks its symbol `done` (`done |= set(per_symbol)` runs whatever happened), so a 429'd window leaves the day recorded complete with quotes missing. That is **pre-existing** — the old code did `done.add(sym)` after the except — but it matters more now, because the pull is unattended. The guard against it is the coverage gate, and it must be run on the finished tape before the replay reads it, not after.

---

## 4. Did the six change anything I already signed off (Q3)

Yes, in three places, and one of them is substantial.

- **`monday/replay/tape_fetcher.py` — substantially rewritten.** This is the file I signed off most recently (pass 7: the fetcher, the coverage gate, the verification half of the chain). `fetch_day`'s whole body changed: the per-minute and per-window loops became a job list plus a pool, `_write_state` and the tape write went through `_write_json_atomic`, `clear_stale_tmp` was added, and `_once` lost its inline pacing. Everything I said about it in pass 7 was about code that no longer exists in that shape. Treat pass 7's fetcher findings as re-opened by this commit.
- **`monday/accounts.py::cancel_all` — the flatten path I verified.** `only=None` keeps the old behaviour for the flatten, but two things changed on that path: `pending_before` now reports the real count (the old expression double-counted the list), and after `_settle_partial` an unfilled buy now records `_measure_fill(..., filled=False)`. Both are improvements; neither is what I verified. The flatten's contract — cancel everything, wait, then close — is intact.
- **`monday/replay/engine.py::late_open_minute` — the exact line I flagged as L33.** Changed as I asked: the row's own `i` decides, the position is only a fallback for a row that carries none. Verified in both directions: `test_the_row_minute_decides_not_the_position_in_the_list` and `test_the_two_readers_agree_on_the_same_bars` both fail at `3e46019` and both pass at `e0a5f08`. The agreement assertion I asked for is in and it does what it says: both readers on the same bars.

Everything else is additive: `chain.py` gained two keys per report and no change to the walk, the checkpoint or the lock; `engine.py`'s heartbeat gained two fields; `watchdog.py` passes them through; `portal.py` gained one field on its own full report; the README and the runbook are documentation.

**L32, read as code, is right on both halves.** `acc.cycle` is set once in `on_minute` before `reconcile` reads it, and it is set every cycle whether or not the entry window is open, so the boundary net now fires one minute after the buy and keeps firing after 15:30. `end_of_cycle` inverted to name buys from earlier cycles, and `cancel_all(only=...)` cancels exactly those through the ordinary path so a fill the broker already recorded is settled rather than cancelled out from under it. The `cancel_all` log line's `pending_before` was also fixed. One note: `reconcile` still carries its own stale-cycle cancel branch, so a buy that survives `cancel_all` gets a second chance at the top of the same cycle. Redundant, harmless, and worth keeping.

**L33's fallback is a reading, not a defect.** `idx = i if idx is None else int(idx)` still uses the position when a row carries no `i` — the reading the spec forbids. `bars.normalise` refuses such a row, so it is unreachable from the tree's own loader; it is reachable from a hand-built fixture. I would leave it, because refusing to answer would be worse than answering from the only thing the row offers, and say so in the comment, which it now does.

---

## 5. Can the pull start

On the evidence in this file: **yes, as one process with `--workers 8`, if L36 and L37 are in first, and with the coverage gate run on the finished tape before the replay reads it.** L36 is the one that turns an unattended pull into a night of backoffs; L37 is the one that turns a single bad day into an unfinished pull. Both are small. L38 is not a fix but a decision to write down, and L39 can wait.

Without L36 and L37 I would still expect the pull to finish, because the state file makes a restart cheap and somebody will notice by morning — but I would be guessing, and the whole point of tonight was to stop guessing about the expensive step.
