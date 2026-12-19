# The general reviewer's own pass over the code nobody had read twice (13 Dec 2026)

**From:** the general reviewer.
**To:** the live builder, the replay builder, the main agent and the reviewer.
**Tree:** `code/merged-2026-12-12` at `d1feaea`, tree `0a2d3f23cc875c275ca02c33f397e175c8bb1dbf`.

The owner asked me to read the code I had not read myself, line by line. This file is what I found.

**How to read it:**
- Each finding names the file and line, what breaks, and the fix.
- Each finding also names a test that must fail at `d1feaea`.
- Where I reproduced a finding, the reproduction is described: a short scratch script against the repository's own fakes. No file in the repository was changed.
- Findings are numbered GR-4 onward, so they do not collide with GR-1 to GR-3.
- Findings that the register already carries are listed separately at the end, with what the tip still shows for each.

**Coverage, stated plainly:**

| Depth | Files |
|---|---|
| Read line by line | `monday/accounts.py`, `monday/engine.py`, `monday/entrywatch.py`, `monday/marketdata.py` (the market object, the stream, `fetch_bars`, the calendar), `monday/books.py` (the virtual book's minute), `monday/replay/corporate.py`, `monday/replay/holdout.py`, `monday/replay/tape_fetcher.py` (the request and day paths), `monday/replay/tape_coverage.py` (the requirement), `monday/replay/cli.py` (`run`, `_play`, the coverage merge), `monday/replay/report.py` (`daily_curves`) |
| Read at function level | `ledger.py`, `universe.py`, `watchdog.py`, `history.py`, `signals.py` (the parts not already reviewed), `portal/serve.py` |
| Not read | `shadow.py`, `ablation.py`, `acceptance.py`, `port_scenarios.py`, `portal-performance-checker.py`, `missed.py` (beyond GR-1), the portal's model, performance module and JavaScript |
| Not read, because nothing runs it | the top-level `engine/` folder: the earlier engine, which nothing in `monday/` imports |

The files not yet read are next.

---

## Before Monday's session: three that decide whether it is a test at all

### GR-4. The live engine decides on a one-second fragment of the current minute

**Where:** `engine.py:689-690`, `marketdata.py:425-453` and `502-504`, `signals.py:200` and `264-267`.

**What happens:**
1. `run_session` sleeps to the minute plus 1 s.
2. `on_minute` then calls `market.seal_all()`, which seals **every** open bucket.
3. For any name that printed in the first second of the new minute, that bucket is the **new** minute's, so it is sealed as a complete bar.
4. `compute_signal` reads `bars[-1]` as "the last completed candle". The fragment's `bar_age_sec` is negative, and only `> max_bar_age_sec` is refused.
5. In the next cycle the same minute exists twice: the fragment, then the rest.

**Reproduced** with `LiveMarket` and two trades:
- At the 09:41:01 cycle, `bars[-1]` is a 09:41 bar holding one trade.
- At 09:42:01 the list holds two 09:41 bars and a 09:42 fragment.

**What it does:** for every actively traded name, conditions 1, 3 and 4 are judged on a fragment's close and open. Condition 5 compares about a second's volume against a full minute's baseline, so it almost never passes. EMA9 gets two points a minute. **The live session would not be testing the rule, and it could not be compared with the replay, which reads Alpaca's own minute bars.**

**Fix:** seal only buckets whose minute is before the decision minute (`bucket["t"] < now.replace(second=0)`). Never seal the current minute. Refuse a bar whose close is after `now`.

**Tests:**
- A trade at 09:41:00.5 is not in any bar the 09:41:01 cycle reads.
- No minute appears twice in `bars_for`.

### GR-5. The live volume baseline is cut off after 500,000 bars, so most names can never pass condition 5

**Where:** `marketdata.py:622-660` (`max_pages=50`, `page_limit=10000`) and `engine.py:1319` (the baseline read, which passes no cap).

**What happens:**
- The baseline asks for one-minute bars for 190 names over 30 calendar days. The function's own docstring estimates about 1.5 million bars, and more with extended hours.
- Alpaca returns pages sorted by symbol.
- At 50 pages the read stops, logs `bars_page_failed` with `code: max_pages`, and returns what it has.

**What it does:**
- Every symbol after the cut has no baseline, so condition 5 is never true for it, and it never trades.
- The symbol at the cut has a partial window.
- The ATR calibration `k` and the opening-five history are built from the same truncated rows.

This is not in the register.

**Fix:**
- Read per symbol, or in symbol batches small enough to finish.
- A read that ends on the cap with a token still present is a **failure**: no baseline, an alert, and the session refused. It is never a partial baseline.
- Record the count of names with a full 20-session baseline in `vol_baseline_built`.

**Test:** a client that serves 51 pages. The result is refused, not partial.

### GR-6. The flatten, the daily stop and B's runner exits do not cancel the broker legs of a filled position

**Where:** `accounts.py:844-861` (`exit_position`), `807-842` (`cancel_all`), `994-1001` (`flatten_all`) and `979-992` (`daily_stop`).

**What happens:**
- After an entry fills, its stop and target legs are tracked in `exit_legs`, not in `pending`.
- `cancel_all` cancels only `pending`.
- `exit_position` cancels the legs of **pending** orders. For a filled position it only drops the tracking (`self.exit_legs = [...]` at line 856), and then posts a market sell for the whole quantity.

**Reproduced** with `tests/monday_fakes.FakeAccountClient`: after an A entry fills and `flatten_all()` runs, the bracket's stop and target legs are still live at the broker, and nothing was cancelled.

**What it does:**
- At Alpaca the shares are held for those open legs, so the market sell is refused ("insufficient qty available").
- The 15:50 flatten and the daily stop therefore fail on every A position and every B half that still has its legs.
- The legs are day orders and expire at the close, so **the position is held overnight with no stop**.
- If a sell did go through, a live sell-stop would be left on a flat position. That can open a short.
- None of the fakes models the shares held for open legs, so no test can see this.

**Fix:**
- `exit_position` first cancels every leg in `exit_legs` for that symbol, and confirms each is terminal.
- A leg that filled during the cancel is recorded through `_leg_filled`.
- Only then does it sell `held - already sold`.
- The fakes must hold shares for open sell legs the way the broker does.

**Tests:**
- With a fake that holds shares for open legs, `flatten_all()` leaves zero positions and zero live orders.
- The same holds for `daily_stop()` and for B's runner exit.
- **A real paper-account check of this path belongs in the scripted day before Monday.**

---

## Live: also high, also now

### GR-7. The engine never starts a second session

**Where:** `engine.py:1431-1505` (`run_session`), `682-686`, and `deploy/paper-engine.service`. The preopen timer's description says the engine "is already up".

**What happens:**
- The process runs forever.
- `flat_by`, `confirm_by`, `closed` and `confirmed` are read once.
- On day 2, `state` still says `preopen_done: true` for day 1, so `on_minute` raises "session rolled over without a pre-open" every minute.
- The 09:20 pre-open unit and the 12:40 close and confirm units find the lock held by the running engine, and exit.

**What it does:** Tuesday trades nothing. The only trace is a `cycle_error` every minute, and the units that are meant to act cannot.

**Fix:** at the confirmation, the loop writes the day's end and exits 0, so systemd starts a fresh process. Alternatively, the loop detects a new date and runs a fresh pre-open with fresh deadlines.

**Test:** two consecutive scripted sessions in one process. The second day pre-opens, trades and closes on its own deadlines.

### GR-8. The normal partial-fill path may leave the filled shares unprotected

**Where:** `entrywatch.py:84-86`, `accounts.py:380-387` and `524-532`.

**What happens:**
1. The watcher cancels the bracket parent at 10 s with a raw DELETE.
2. The next reconcile reads `canceled` with `filled_qty > 0` and calls `_settle_partial`.
3. `_settle_partial` begins with `self.cancel()` on an order that is already terminal. The DELETE is refused, `cancel()` returns `None`, and `_settle_partial` returns before posting any OCO.
4. The reconcile branch ignores that `None`.

**What it means:** whether the filled shares have a stop depends entirely on whether Alpaca activates the bracket's legs for a parent that was partially filled and then cancelled. No code checks that, and no test covers it.

**Fix:** in `_settle_partial`, read the order first. If it is already terminal, do not DELETE. Read its legs. If there is no live stop leg for the filled quantity, post the OCO, and on any failure go through `_unprotected` (this is also L6).

**Tests:**
- A canceled parent with `filled_qty = 3` and no active legs gets an OCO.
- With active legs, it gets no second sell.
- **One paper-account check of what Alpaca does here, recorded in the register.**

### GR-9. The OCO that protects a partial fill is tracked as a buy

**Where:** `accounts.py:548-557`.

**What happens:** the OCO sell is appended to `pending` with `"side": "buy"`. Its `target_leg` is `None`, because in an OCO the parent itself is the target limit.

**What it does:**
- **The OCO's target fills.** `reconcile` reads `filled` and calls `_record_fill` as a buy. The fill is added to the entry quantity, the dead legs are re-levelled, no exit is recorded and no cooldown starts.
- **Its stop fills.** The parent reads `canceled` and is logged as an unfilled entry in the missed record.

**Fix:**
- The record is `side: "sell"`, with `kind: "oco_exit"`.
- The parent's own fill is an exit, through the same path as `_leg_filled`.

**Tests:**
- An OCO whose target fills closes the position, records the exit and sets the cooldown.
- An OCO whose stop fills writes no missed-entry row.

### GR-10. A mid-session restart loses the broker legs and B's halves

**Where:** `engine.py:193-210` (`save_state`) and `154-191` (`load_state`).

**What happens:**
- `exit_legs`, `_leg_recorded` and `_recorded_orders` are not saved.
- `halves` is keyed by the integers 1 and 2, which JSON writes back as `"1"` and `"2"`.

**What it does:**
- After a restart (`Restart=always`), a stop or target that fills at the broker is never recorded: no trade row, no cooldown, and no stop ban, so the name can be bought again straight after its stop.
- B's runner logic finds no halves and never runs.

**Fix:** persist the three structures and restore them. Normalise the `halves` keys on load.

**Test:** enter, fill, save, rebuild the engine from `state.json`, fill the stop leg at the fake broker, and reconcile. The exit is recorded and the re-entry is refused.

### GR-11. After a restart the daily stop is re-fixed from the equity at that moment

**Where:** `engine.py:242-243` and `339-341`, `accounts.py:954-975`, and for the books `books.py:112-113` and `293-307`.

**What happens:**
- The opening equity and the stop level are not saved.
- On restart, `preopen` returns early, and `stop_level()` fixes 2% below the current equity.
- For the virtual books, `halted_for_day` is not saved either.

**What it does:** an account down 1.5% that restarts has its stop moved to about 3.5% below the open. A book that had hit its own stop trades again.

**Fix:** save `opening_equity`, `daily_stop_level` and `halted` per account, and `open_equity`, `day_stop_level` and `halted_for_day` per book. Restore them.

**Test:** an account at -1.5% restarts and stops at the original 98,000-equivalent level, not lower.

### GR-12. Pre-market trades are in the live VWAP and EMA9

**Where:** `marketdata.py:425-445` (any trade builds a bar) and `signals.py:90-107` and `207-211`.

**What happens:** the engine starts at 07:00 and pre-market prints build bars. `session_vwap(bars)` and `closes[-40:]` include them.

**Reproduced:** one 08:00 print pulls the session VWAP from 100.68 to 99.12.

**What it does:** condition 2 and condition 3 differ from the replay, which has no pre-market bars, until about 10:10.

**Fix:** bars before 09:30 go to a pre-market measure, never to `bars`.

**Test:** an 08:00 trade changes neither `session_vwap` nor EMA9.

### GR-13. Live bars use every print; the replay's bars do not

**Where:** `marketdata.py:425-453`.

**What happens:** the bar builder applies no trade-condition rules. Odd-lot, out-of-sequence, average-price and derivatively-priced prints all set the high and low. The consolidated bar rules exclude these, and Alpaca's historical bars, which the replay reads, apply those rules.

**What it does:** a single excluded print can set the opening-range high, or reach a stop level live that the replay never sees.

**Fix:** filter by the condition codes the consolidated bar rules exclude from high and low, or build live bars from Alpaca's own bar stream (`bars` channel) rather than from trades. The second option is simpler and matches the replay by construction.

**Test:** a print with an excluded condition does not move the bar's high or low.

### GR-14. The stream thread and the engine thread share the bar builder with no lock

**Where:** `marketdata.py` (`on_trade` on the `sip-stream` thread; `seal_all` and `bars_for` on the engine thread).

**What happens:** `on_trade` can update a bucket that `seal_all` has just removed. That trade is lost, or one minute ends up with two buckets.

**Fix:** one `threading.Lock` around `on_trade`, `on_quote`, `seal`, `seal_all` and the readers.

### GR-15. Live accounts have no market object

**Where:** `engine.py:1438` and `1452`.

**What happens:** `attach_accounts()` runs before `LiveMarket` exists, so `Account.market` stays `None` for the whole session.

**What it does:**
- `exit_position` never classifies a quote defect.
- `_unprotected` and `_replace_leg` log no bid, ask or last.

This is an evidence defect.

**Fix:** set `acc.market` after the market is built.

**Test:** in `run_session` with an injected market, `accounts[...].market is engine.market`.

### GR-16. The live virtual books charge no costs

**Where:** `books.py:270-276`.

**What happens:** `pnl = (px - entry) * qty`, with no commission and no 0.02% line. The replay's books charge both.

**Fix:** belongs with L1: the live books use the replay's functions, costs included.

---

## The five-year run: two that bear on the data, one on the report

### GR-17. Since R3, the coverage gate and the run disagree on which entries fill

**Where:** `tape_coverage.py:174-197`.

**What happens:**
- `decision_ask` adds the 2 s latency.
- `rest_against_path(path, limit, (i + 1) * 60.0, 10.0)` starts the window at the candle close. The engine, since R3, starts it at `(i + 1) * 60 + latency`.

**What it does:**
- The gate requires exit minutes for trades the run cancels, and cancel minutes for trades the run fills.
- So "zero not pulled" is measured against the wrong requirement, and the run then prices those exits with no quote, at the level.
- Also, when only V5's widened offset fills, `fill_record` returns that fill. The standard books' cancel minutes are then never required.

**Fix:**
- The gate calls the engine's own window start, `(i + 1) * 60 + latency_s`.
- It computes the standard and the widened outcomes separately, and requires the union.

**Test:** an ask that touches the limit only between the close and close + 2 s. The gate requires the cancel minutes, as the run reads them.

### GR-18. A quote request that hits the page cap is filed as "the feed had nothing"

**Where:** `tape_fetcher.py:219-245` (`max_pages=40`), `515-544` and `572`.

**What happens:**
- `quotes()` stops at 40 pages with a `next_page_token` still present, and returns without saying so.
- `fetch_day` treats the window as answered.
- `_note_empty` then records the minutes past the cap as "asked and came back empty".

**What it does:**
- The gate counts those minutes as feed-empty, not as "not pulled".
- Rows arrive oldest first, so the minutes lost are the **later** ones in a long window. Those are the exit minutes of a long hold on the busiest names.

**Fix:** a capped request is a failed window, as a refused one already is: never empty, asked again, and logged.

**Test:** a source that serves 41 pages. The window is in `failed_symbols`, and none of its minutes is in the empty note.

### GR-19. The report says the latency came from the sealed rules; the run uses the code's constant

**Where:** `cli.py:397-399` and `_play` (`kw` at about line 492).

**What happens:** `run()` reads `decision_latency_declared_sec` from the sealed rules and writes it into the report's metadata. `_play` never passes `latency_s` to `simulate_day`, which therefore always uses `DECISION_LATENCY_S = 2.0`.

**What it does:** the value is the same today, so no figure moves. But the stated source is not what ran, and a change to the rules would be silently ignored.

**Fix:** pass `latency_s` in `kw`.

**Test:** rules declaring 3.0 s give `simulate_day` 3.0.

---

## Minor

- **`SipStream.connect` misreads the auth reply** (`marketdata.py:802-816`). It takes the server's "connected" greeting as the auth result, and the auth reply as the subscribe acknowledgement. A refused key therefore becomes a reconnect loop, not `FeedRefused`. The startup probe catches it, but only at startup.
- **`EntryWatcher.symbols()`** keeps every **filled** order's name subscribed for the rest of the day, and never lists an order still in flight.
- **`daily_curves`** computes drawdown on the compounded curve only. §11.5's primary figure is $100k per day, so its cumulative curve needs its own drawdown in dollars.

---

## Already in the register and still in the code at `d1feaea`

| Finding | What the tip shows |
|---|---|
| **L4** | `engine.py:723` and `954-970`. The in-play set is built on the first call, which is at 09:25, before any bar exists. |
| **L6** | `accounts.py:540-557`. A refused OCO is not handled. |
| **L7** | `accounts.py:728`. `move_stop(h2, e["entry"])` uses the blended entry. |
| **L11** | `engine.py:263`. The refusal state is written to `log_dir`. |
| **L12** | `engine.py:1055-1056`. The `records[-1]["minute"]` assignment is still there. |
| **L2** | `signals.py:211`. `or snap.get("vwap")` is still there. |
| **L1** | `books.py:93-243`. The live books buy at the ask and trigger on a single snapshot. |

L5 and L8 are fixed at the tip.

---

## What this does to the gates

**Monday's live session.** It should not start until all of these are fixed and their tests pass:
- GR-4, GR-5 and GR-6;
- GR-8, GR-9, GR-10 and GR-11;
- L4, L6 and L7.

Without them the session does not test the rule (GR-4, GR-5, L4), and a position can stay open overnight (GR-6, GR-8). The scripted day has to use a fake that holds shares for open legs and that delivers trades through `on_trade`. **Whether Monday runs is the owner's decision.**

**GR-7** must be fixed before Tuesday.

**The five-year run.** Its trade logic is unchanged. GR-17 and GR-18 change which minutes are pulled, so the coverage verdict is re-run after they land. GR-19 goes in the same change. The run commit is the one that carries these and the holdout items 4b and 4c.

The general reviewer.
