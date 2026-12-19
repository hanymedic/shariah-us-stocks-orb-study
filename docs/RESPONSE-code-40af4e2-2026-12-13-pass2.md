# Code review of `code/merged-2026-12-12` at `40af4e2`, pass 2 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Tree read:** `40af4e2`, `git archive`, zip sha256 `a29dde18080cfb49a09c4600d90f717d0a30cd24243bfde07d0b2a0aecc30ae1`, 202 files. Line numbers are this tree's.

**Scope of this pass:** the live path, which pass 1 did not read:
- `monday/engine.py`: the cycle order, the pre-open, the in-play filter, entries, the close;
- `monday/accounts.py`: order construction, reconciliation, the partial fill, the exit paths, the daily stop, the flatten;
- `monday/entrywatch.py`: the ten-second window and what it records.

Not yet read: `marketdata.py`, `chain.py`, `shadow.py`, `ledger.py`, `history.py`, `ablation.py`, `acceptance.py`, `report.py`, `watchdog.py`, `portal.py`, `universe.py`, and the replay package beyond pass 1's scope. They follow.

**What holds up.**
- `limit_quote` matches §6: the one-cent floor, 2 bps, the 3 bps cap, whole-cent quantisation below $33.33, ceiling to the cent, and the effective offset recorded in cents, bps and as a fraction of R.
- `split_qty`: an odd share goes to the second half, as the rule says; a one-share entry is held whole and logged.
- The daily stop reads one source, `session.daily_stop_pct`, computed once from the session's opening equity, and raises rather than falling back to a fixed level. The two accounts stop independently.
- `_relevel_from_fill`: the legs are moved to the fill's levels, retried once, the rejection is logged with stop, bid, ask and last, and the trade is flagged. The ask-based leg stays in force, which is the right failure.
- `_leg_filled`: a broker leg that fills is recorded once, starts the cooldown, and a stop bans re-entry; a breakeven runner stop does not ban. The OCO sibling is dropped.
- `_record_fill` records one order once, so a repeated reconcile cannot double a fill.
- `cancel` waits for a terminal status and logs an unconfirmed cancel instead of assuming it.
- `exit_position` cancels the bracket's legs before selling, so a stop cannot fire after the engine has sold.
- `size_for` applies the 20% size, the 40% deployed cap and the 98% cash guard in one place.

---

## The findings

### L4. The stocks-in-play filter is frozen before the opening auction, so V1 and V4 trade the wrong names

`engine.py` `_inplay_fn` (930) builds the set once and caches it (`if self._inplay_top is None`, 939). It is called from the cycle at `inplay=self._inplay_fn()` (709), and the cycle runs from 09:25 (`run_session`, 1467: `if "09:25" <= hhmm < flat_by`). At 09:25 no name has a bar, so every ratio is 0 and the ranking falls through to the symbol name: the top twenty become the twenty alphabetically first names with a prior-session mean. If `open5_history` is empty the set is empty and V1 and V4 silently take no entries at all.

I ran it on this tree, with a pool whose true volume leaders are TSLA and NVDA:

```
set at first call (09:25, no bars): ['AAPL','AMD','AVGO','GOOGL','META','MSFT','MU','NFLX','NVDA','TSLA','ZZZ1','ZZZ2']
set at 09:35 after five minutes of volume: (identical)
would TSLA be tradeable in V1? True   ZZZ1? True
```

The set never recomputes, so the 09:35 `inplay_measure` rows (`_inplay_measure`, 895) record the true ratios for names the filter has already excluded. The log and the filter disagree, and the log is the one that looks right.

**Cost.** V1 and V4 are the two books that exist to test the stocks-in-play filter. As built they test the alphabet. Every V1 and V4 number in the five-year run is a number about the wrong twenty names, and the comparison against V0 that the books exist for is void.

**Fix.** Compute the set at 09:35 from the five completed minutes, and only then; before 09:35 the filter has no candidates because the entry window has not opened. Build it from the bars that exist at the first cycle at or after 09:35, and if it cannot be formed, V1 and V4 take no entries that day and write `data_gap` with the reason (the same requirement as R6 on the replay side).

**Test.** A pool where the 09:30 ranking and the 09:30-09:34 ranking differ; assert the declared set equals the 09:35 ranking from `inplay_measure`, and that a name outside it takes no V1 entry.

### L5. The per-cycle cancel net never fires: the field it keys on is never written

`accounts.py` `end_of_cycle` (766) returns buys whose `p.get("cycle")` equals the account's current cycle, and `reconcile` (370) cancels a buy from an earlier cycle on the same test. No pending record ever carries `cycle`: it is written into the `entry_sent` log record (265), not into the order record `p` built by `_after_post` or by the second-half branch. `grep '"cycle"'` over `monday/` finds 265, 370, 447, 775 and nothing that writes it to `p`.

So the second safety net is dead code. The only thing that cancels an unfilled entry is the entry watcher's thread (`entrywatch.py`), which dies with the process and does nothing if its `cancel` call fails.

**Cost.** An entry that escapes the watcher, through a restart between send and watch, an exception in the thread, or a cancel the broker refuses, rests with `time_in_force: day` and can fill hours later at a limit built from a 09:39 ask. That is exactly the failure the second-half comment at 1043 says was fixed for B's second half, and it is unfixed for every order.

**Fix.** Write `p["cycle"] = getattr(self, "cycle", None)` in `_after_post` and in the second-half pending record; then both the reconcile cancel and `end_of_cycle` work as written.

**Test.** Send a buy with a watcher that never cancels; run the next minute's reconcile; assert the order was cancelled and recorded, and that a buy still working from an earlier cycle is not left in `pending` after two cycles.

### L6. A partial fill whose OCO is rejected leaves the position with no stop, no target and no alert

`_settle_partial` (496) cancels the remainder and posts an OCO for what filled (512). If the OCO is rejected, the branch `if code in (200, 201)` (520) is skipped and the function returns `{"cancelled": True, ...}`: no `_unprotected` sale, no alert file, no retry. The rejection is visible only as `oco_http` in a `decisions.jsonl` line.

The body itself is suspect. `oco_body` (170) sends `"type": "limit"` with a parent `limit_price` alongside `order_class: "oco"` and both legs. Alpaca's OCO is defined by its two legs; a parent type and limit price are not part of that request. The code's own `bracket_body` shows the correct shape for a bracket, and this one looks hand-built.

**Cost.** A partial fill is the normal case the code was written for, and a rejected OCO turns it into an unprotected position held into the close, with nothing in the alert path. If the body is wrong, every partial fill does this.

**Fix.** Send the documented OCO shape (side, symbol, qty, time_in_force, order_class, take_profit, stop_loss, no parent type or limit price). On any non-2xx, sell the filled quantity at once through `_unprotected`, which already exists for exactly this, and write the alert file.

**Test.** A fake client that returns 422 to the OCO: assert the position is sold and an alert file is written. Separately, post the body once to paper-api before Monday and assert 200.

### L7. B's runner stop moves to the blended entry, not to the second half's own fill

When the first half hits its target, `_leg_filled` (700) calls `self.move_stop(h2, e["entry"])`. `e["entry"]` is the weighted average of both halves (`_record_fill`, 470); `h2["entry"]` is the second half's own fill.

**Cost.** The two halves are separate limit orders and can fill at different prices. If the second half filled lower than the blend, the stop is placed above the runner's own entry and above the market; Alpaca rejects a stop at or above the market (422), `move_stop` calls `_unprotected`, and the runner is sold at market the moment the target is hit. That is a forced exit of the book's whole premise, produced by an accounting choice.

**Fix.** `self.move_stop(h2, h2["entry"])`, which is what §7 says and what the half's own record already holds.

**Test.** Two halves filled at different prices; assert the moved stop equals the second half's fill, and that no 422 path is taken.

### L8. An exit sell that does not fill within the wait is dropped: no pending record, no retry, no cooldown

`exit_position` (798) posts the market sell and waits (`await_fill`, 850). If the order is not `filled` when the wait ends, the code logs a `fills.jsonl` row with its status and returns; the order is never added to `self.pending`, so `reconcile` never reads it again, and `blocked` and `stopped` are not set because both sit inside `if o.get("status") == "filled"`.

**Cost.** The position stays open while the engine believes it has exited. The next cycle exits again, which is a second sell against the same shares; the broker rejects or sells short. The 15:52 confirmation only writes an alert. This is the same class as the Friday defect where a cancel that returned `filled` was not recorded, and it is open on the live path.

**Fix.** Append the sell to `pending` with its rule code, so `reconcile` completes it, and set the cooldown and the stop ban when it fills, not when it is sent.

**Test.** A client whose market sell returns `accepted` and fills on the second read: assert the order is in `pending` after the cycle, that reconcile records the fill, and that the cooldown starts from the fill.

### L9. `cancel_all` logs the wrong count

`cancel_all` (777) reassigns `self.pending = left` and then logs `"pending_before": len(self.pending) + (len(list(self.pending)) - len(left))` (794), which is `len(left) + 0`. The before count always equals the after count.

**Cost.** The record that proves "every working order was cancelled and confirmed before the liquidation" reports that nothing was cancelled. On the daily stop and the flatten this is the evidence line, and it is wrong in the direction that hides a failed cancel.

**Fix.** Capture `before = len(self.pending)` at the top.

**Test.** Two pending orders, both cancelled: assert `pending_before == 2` and `still_pending == 0`.

### L10. The pre-open measurement is rewritten on every asset refresh

`_refresh_assets` (378) repeats the whole `lowest_priced_names` block from `preopen` (323): it recomputes the ten cheapest names and appends another `preopen.jsonl` row every time the asset snapshot is refreshed, which is every 60 seconds (`assets_refresh_sec`).

**Cost.** About 390 duplicate rows a session, each carrying a pre-open measurement at a later minute, in a file the report reads as pre-open facts. The chain covers them like any other row, so they cannot be dropped later without breaking it.

**Fix.** Delete the block from `_refresh_assets`; the pre-open record is written once in `preopen`.

**Test.** Run a day with several asset refreshes; assert exactly one `lowest_priced_names` row per session.

### L11. A refused session writes its state where nothing reads it

`preopen` (263) writes the refusal marker to `os.path.join(self.log_dir, "state.json")`. `load_state` reads `<home>/state.json`, and the watchdog reads the same. The refusal is therefore recorded in a file no reader opens.

**Cost.** After a failed calendar read, the next start re-runs the pre-open from scratch and the refusal never reaches the watchdog's view. The alert file is written, so the event is not lost, but the state the process is in is.

**Fix.** `save_json(os.path.join(self.home, "state.json"), self.state)`.

**Test.** A calendar client that raises; assert `<home>/state.json` carries `session_refused` and `preopen_done: false`.

### L12. The entry-window record is labelled with the previous order's minute

`engine.py` (1039) sets `self.watcher.records[-1]["minute"] = now.strftime("%H:%M")` immediately after `watch()` starts a thread. The thread appends its record only when it finishes, ten seconds of window plus sixty seconds of post-window later (`entrywatch.py`, 140). So `records[-1]` is the previous order's record, and `entrywatch.py` itself writes `"minute": self.cfg.get("_minute") or None` (126), a key nothing sets.

**Cost.** The `entry_window` records, which are the measurement that decides whether the one-cent offset and the ten-second window are right, carry the wrong minute or none, and the overwrite corrupts the previous order's label. Any analysis bucketed by minute is wrong, and the first order of a session has no minute at all.

**Fix.** Pass `minute=now.strftime("%H:%M")` into `watch()` and write it into the record; delete the `records[-1]` assignment and the `_minute` read.

**Test.** Two entries in consecutive minutes; assert each record's minute is its own, and that the first record has one.

---

## What this means for the run

- **L4 changes numbers**: V1 and V4 are not testing their filter. It does not block the replay, which does not use this code, but it blocks any live reading of V1 and V4 from the first session, and the report must not compare them until it is fixed.
- **L5, L6, L7, L8 are live-money defects** and are owed before Monday's session. Each is a path where the engine's picture of an order or a position can be wrong while it keeps trading.
- **L9, L10, L11, L12 are evidence defects**: they make the record say something that is not true. They are cheap to fix and they matter because the record is what he reads.

**Every fix lands with its named test.** The existing suites pass with every finding above present, so their passing is not evidence for these points.
