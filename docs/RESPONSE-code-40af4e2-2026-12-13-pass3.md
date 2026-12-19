# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 3 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, zip sha256 `a29dde18…`, line numbers this tree's.

**Scope:** the market-data path and the deployment units, neither of which passes 1 or 2 read:
- `monday/marketdata.py`: the quote path, the decision-quote series, the feed gate, the stream;
- `monday/deploy/`: the systemd units and timers;
- `monday/chain.py`: the writer, for cross-process behaviour;
- the pre-open inputs in `monday/engine.py`.

Still unread: `shadow.py`, `ledger.py`, `history.py`, `ablation.py`, `acceptance.py`, `report.py`, `watchdog.py`, `portal.py`, `universe.py`, and the replay package beyond pass 1.

---

### L13. The decision quote never sees a streamed quote: the series it reads is fed only by REST snapshots

`_decision_quote` (`engine.py`, 520) asks `quote_at(sym, when)` first (346) and only falls back to the strict door `quote_for` when that returns nothing. `quote_at` reads `quote_hist`, and `quote_hist` is appended in exactly two places: `set_quote` (324), which is the REST snapshot path, and `ReplayMarket.load` (598). `on_quote` (456), the live stream's quote handler, writes `self.quote[sym]` and never calls `_remember_quote`.

So on the live path the series holds one entry per qualifying spell, the snapshot taken the first time the name entered `_ensure_quotes` interest. From the next minute on, `quote_at` returns that snapshot, `quote_for` is never consulted, and `signals.quote_check` measures its age against `now` with `max_quote_age_sec: 5`. The entry is refused as `quote_stale` while a fresh quote sits in `self.quote`.

**Cost.** A name can enter only in the first minute of a qualifying spell. Every later minute of the same spell is refused and the rejection blames the quote. That is a live-versus-replay divergence in the number of entries, and it is invisible in the log because the reason recorded is a quote reason.

**Fix.** Call `_remember_quote` from `on_quote`, and make `quote_at` prefer the newest entry at or before `when` across both sources. Keep the strict door as the fallback.

**Test.** `set_quote` at 09:39:02, `on_quote` fresh at 09:40:01, `_decision_quote` at 09:40:05: assert it is not refused and that its quote is the 09:40 one.

### L14. The SIP gate can refuse a correctly-entitled session, and the unit turns that refusal into a five-second crash loop

`probe_feed` returns on the first quote and calls `tape_of` on the venue codes of that single message (918). `tape_of` returns `iex` when every code is `V`. On SIP, SPY's NBBO is one venue on each side, and before the pre-market venues quote it can be IEX on both. The probe then reports tape `iex`, and `check_feed` (85) raises `FeedRefused`: the session does not start. A probe that receives no quote inside its 20 seconds reports tape `none`, which is refused the same way.

`paper-engine.service` is `WantedBy=multi-user.target` with `Restart=always, RestartSec=5`. A box that boots before the pre-market quotes is up refuses, exits, and is restarted every five seconds, and every refusal writes a `feed_refused` record through `_log_startup` (`engine.py`, 1360).

**Cost.** Either a valid SIP session is refused for the whole day because of one unlucky quote, or the process spends the early morning in a restart loop writing thousands of chain records. The gate is right to refuse a lesser feed; the inference it refuses on is one message wide.

**Fix.** Sample the venue codes over a window (or over N quotes) and refuse only if every code seen is `V`; treat "no quote yet" as "not yet decided" and retry, not as a refusal. Make the refusal exit non-zero only after the window, and have the unit start at the pre-open time rather than at boot.

**Test.** A probe whose single quote has `bx=ax="V"`: assert no refusal. A probe with no quote: assert it retries rather than refusing, and that at most one record is written per attempt window.

### L15. Two processes flatten the accounts at 15:50, and two processes write the chain, with no cross-process lock

`paper-close.timer` fires `monday.engine close` at 15:50 ET, and the engine's own loop also calls `engine.close(now)` at `flat_by` (`engine.py`, 1461). The timer's process takes no lock: `acquire_lock` is called only in `run_session` (1407), not in `main()`'s `preopen`, `close`, `confirm` or `minute` branches (1544 and around). So at 15:50 two processes cancel and flatten the same two accounts, each with its own `refresh()`, in the same seconds.

The chain has the same problem: `Chain.append` serialises with `threading.Lock` (`chain.py`, 52), which does not cross processes. Two writers read the same head and both append, so one record's `prev` points at a head that is no longer the last line. `paper-preopen.service` (09:20) writes universe, session-hours, baseline and preopen records while the engine process may be running its own pre-open at 09:25.

**Cost.** Double sells at the flatten, which is the failure the daily-stop and flatten code was written to prevent; and a forked chain, which is the Friday defect (audit finding 7) reappearing one level up. The verification will fail after the fact and the session's log will be uncertifiable.

**Fix.** Take the same `fcntl` lock in every `main()` command that writes, and have the timer processes exit quietly when the engine holds it (the engine's loop already performs the close). Add an OS-level lock inside `Chain.append` so any writer is serialised whatever process it is in.

**Test.** Start a lock holder; run `monday.engine close`; assert it exits without writing, without cancelling and without selling. Two processes appending 200 records each: assert the chain verifies and the manifest counts match.

### L16. The pre-open runs at whatever time the process starts, and marks the day done

`run_session` calls `engine.preopen()` immediately after the feed check (`engine.py`, 1426), with no time condition. `preopen` sets `preopen_done` and saves state. The 09:20 timer's own preopen process then loads that state and returns at the first line.

**Cost.** On a box that boots at 03:00, or after a crash loop that ends at 04:00 (L14), the universe is locked, the assets snapshot taken and the pre-open measurements written at 04:00. The 09:20 unit does nothing, and the record says the pre-open happened at a time nobody chose.

**Fix.** Refuse to pre-open before `preopen_at`, and have the loop wait; or have the engine not pre-open at all and let the 09:20 unit do it under the lock (with L15's fix).

**Test.** Start the engine at 03:00 with a scripted clock: assert no pre-open record before 09:20, and that the 09:20 call performs it.

### L17. The pre-open measurement has no inputs: `prev_close` is never populated

`LiveMarket.prev_close` is initialised empty (`marketdata.py`, 282) and `snapshot` returns `self.prev_close.get(sym)` (511). Nothing fills it: `engine.prev_close` is loaded from state and saved back (`engine.py`, 125, 190, 208) and never assigned from a daily bar. `preopen_record` therefore receives `prev_close=None` and `day_open=None` (there are no bars before the open), so `gap_pct` is null for every name every day.

The same block sorts the ten cheapest names by `prev_close` (`engine.py`, 319): with every value `None` the sort is a no-op and the ten are the alphabetically first ten, and `below_33_33` is always 0. `_inplay_measure`'s `gap_pct` (896) is null for the same reason, so the in-play threshold's gap input can never be evaluated.

**Cost.** The pre-open evidence the owner asked for, gap and pre-market volume, is null on every row; the lowest-priced-names check that exists to catch the one-cent tick on cheap stocks is meaningless; and the gap half of the in-play filter has no data behind it.

**Fix.** Populate `prev_close` from the daily bars already fetched for the ranking (`daily_dollar_volume` reads them), and pass `open` from the first traded minute once it exists, writing the pre-open record at 09:35 if it needs the open.

**Test.** A session with a known previous close and a gap: assert `preopen.jsonl` carries both and the gap, and that `lowest_priced_names` is ordered by price.

---

## What this means for the run

- **L15 is the one to fix first.** Double-flattening and a forked chain are the two failures the whole log design exists to prevent, and both are one timer away.
- **L14 and L16 decide whether the process is running at 09:25 at all.** A refusal loop or an early pre-open makes the first session's record wrong before the first trade.
- **L13 and L17 change what the engine can decide and what it can show.** L13 costs entries; L17 empties the pre-open evidence.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
