# Monday engine: build report, 12 December 2026

Built beside Friday's engine, in `monday/`. Nothing in `engine/engine.py` changed except `parse_iso`
(normalises fractional seconds so Python 3.10 parses what 3.11 parsed; no data and no decision
changes). Friday's log still verifies: head `4130e7c91465397c`, 282 records in the head chain, 1,032
across all files, and its report still reproduces final equity 100,263.11.

## Built

1. **SIP, one connection, no polling.** `marketdata.SipStream` authenticates, subscribes trades and
   quotes for all 190 names, and reconnects with backoff. Trades build the candles, so volume counts
   odd lots; `LiveMarket.seal_all()` seals each minute and the engine evaluates only sealed candles.
   Historical bars use `fetch_bars`, which follows `next_page_token` to the end.
2. **The universe.** `universe.lock()` ranks the 190 approved names on SIP by 20-session average
   daily traded value, cuts at 100, and writes both lists and both hashes to `universe.jsonl` before
   the open. Ranks 101-190 are scored and recorded by `shadow.py` and never ordered.
3. **Two accounts.** `accounts.Account` per account: day-only LIMIT entry at the decision ask plus 1
   cent, bracket legs for A, bracket plus stop-only for B, an odd share to the second half, the
   second half's stop moved to the entry when the first half hits the target, a partial buy
   cancelled and replaced by an OCO on what filled, and a 98,000 daily stop per account.
4. **Five virtual books.** `books.py`: V0 base, V2 ATR stop, V3 no target, V4 all changes, each with
   its own slots, cash and cooldown, buying the ask and selling the bid. V1 is measured post hoc from
   V0's trades, as instructed, because a filter that only removes trades would otherwise mix its
   effect with path dependence.
5. **The paired ledger.** `ledger.py`: one record per real entry, A's path and B's path evaluated
   minute by minute from the same decision ask, written when both paths are complete, with the
   actual fills of both accounts beside the evaluation.
6. **The audit fixes.** `/v2/assets` check at the start of every cycle (tradable, active, and a halt
   veto when a halt state is present); `pyproject.toml` declares `requires-python = ">=3.10"`; the
   Friday parser was fixed so the suite is green on 3.10.
7. **The existing guarantees.** One chain over every log file including the new ones, verified by
   recomputing each hash; the single-instance lock (a second instance writes `lock_skips.log`, not
   the chain); the code-freeze window checked every cycle by fingerprint; the 15:50 close and 15:52
   confirmation as systemd units and timers; the watchdog on a stopped process, a feed drop over two
   minutes and a broken chain; the portal payload built from files only.
8. **Persisted bars.** `bars.jsonl`: one row per closed candle with symbol, minute, open, high, low,
   close, volume and trade count, written at the seal and chained. 190 x 390 = 74,100 rows, about
   16 MB of JSONL a session.

## Tested

- 246 fast tests pass on Python 3.10 (the one existing test that failed on 3.10 now passes). The
  feed gate, both V6 variants, the trade-price stop trigger and the V1 ranking are covered.
- The whole-day simulation passes for every seed checked one seed at a time (1, 2, 3, 5: twelve
  tests each). Run as one pytest process the whole file takes longer than a single command window,
  so it is run per seed.
- Friday's replay gate: 20/20 scenarios.
- Friday's log verifies and its report reproduces 100,263.11.
- New tests cover: chain tamper cases and session linking; the 190/100 split and both hashes; bars
  pagination at 190 names; the websocket handshake, frames and reconnection; A and B's order bodies;
  the partial fill and its OCO; the moved runner stop; an engine exit cancelling the bracket legs
  first; the daily stop per account; the books; the post-hoc filter; the paired ledger; the shadow
  book's five behaviours; assets and halts; the watchdog; the portal with every socket disabled; the
  interpreter floor; an offline replay of a whole session; the daily report from files only.

## The 12 December rulings, applied

- Entry offset stays at one cent. Every entry now logs `entry_fill_measure`: decision ask, limit
  price, filled or not, seconds to fill, and the difference between the decision ask and the fill.
  An unfilled entry is recorded as unfilled with the reason.
- Stocks-in-play stays undecided (thresholds 0.0, `decided: false`). At 09:35 every name in the pool
  writes `inplay_measure`: first-five-minute volume, the mean of that window over the prior 14
  sessions, the ratio, and the gap percentage. The measurement is the decision input.
- V2's ATR multiplier is now calibrated: `signals.calibrate_atr` takes the median over the pool of
  (0.65% of price) / five-minute ATR14 from the prior 14 sessions, logs the resulting stop-width
  distribution, and sets V2 and V4 to that k: both books carry `atr_mult: null`, and `atr_mult_source`
  records the pool in V2 and, in V4, names SPEC v06 line 281, V4 being V1 + V2 + V3. V2 keeps the
  fixed +1.30% target, so its only difference from V0 is the stop.
- `shadow.py`: account A's virtual leg no longer exits below VWAP (v01 2.8 removed it from A); B's
  runner keeps it. The change is noted at the top of the file with its date and reason, and the five
  shadow tests were re-run and pass.
- A conformance test now fails if any book exits by a rule its declaration does not contain, and a
  second test fails if a declared book's hash differs from the variant that runs.
- Halts: `/v2/assets` carries no halt state. Alpaca publishes halts, pauses and resumptions on the
  market-data stream's `statuses` channel (`T:"s"`, codes H/P/T1-T12/LUDP...), and the engine now
  subscribes to it for all 190 names; a halt refuses the entry and a resumption lifts it.

## The offset and the missed set, 12 December (second ruling)

- Limit price: decision ask plus max(one cent, 0.02% of price), capped at 0.03% of price. The cap is
  configured in basis points (`entry_limit_cap_bps: 3`), not cents. Each entry logs which term bound
  the offset (`cent_floor`, `percent`, `cap`), with `offset_cents` and `offset_bps`. On a $12 name
  the cap binds and the offset is under a cent, so the rounded limit equals the ask; that is the
  arithmetic, not a bug.
- Cancellation: every entry is cancelled at the end of the cycle that sent it, and any buy still
  open when the next cycle starts is cancelled before that cycle decides. The end-of-cycle cancel
  fires within milliseconds of submission, so the ten-second bound never binds in practice; no entry
  can rest into the next cycle.
- The missed set is measured, not counted. Every entry cancelled unfilled opens in `MissedBook`
  (`book: "M"` in books.jsonl) at its limit price with the stop and target the real order carried,
  and is followed to its exit under account A's rules (stop, target, 15:50, sell the bid). The daily
  report carries `missed_entries`: how many, their virtual result, wins, and the filled entries'
  result beside them, with the reading stated: if the missed set did better, the offset is too
  tight; if the two are alike, it is not. Test: an unfilled entry followed to a target exit and
  reported with a result.

## The missed book, final specification (12 December, third ruling)

The missed book now follows his definition, which supersedes the earlier version:

- **Entry price**: the first ask observed after the cancellation, never the limit price the market
  did not reach.
- **Exits**: identical to the real book, under both sets of rules. A's path (stop, target, 15:50) and
  B's path (half at the target, runner at the entry stop, a close below EMA9, a close below VWAP,
  15:50), with the same spread gate, the same bid marks and the same costs.
- **Comparison**: mean percent of notional per trade after costs, never dollars. A wider limit would
  have taken a slot, so the trade that took it is displaced; its result is recorded against the
  missed trade and subtracted in the portfolio comparison.
- **Ask path and candidates**: the ask path after each cancellation is recorded, and for offsets of
  3, 5 and 10 basis points the book records whether the order would have filled and at what price.
- **Decision rule, verbatim and fixed before any result is seen**:

  > DECLARED BEFORE THE FIRST SESSION, NOT TO BE EDITED ONCE RESULTS EXIST. After ten sessions,
  > compare the mean percent return per trade after costs of the missed set against the filled set.
  > Widen the entry offset one step only if the missed set's mean is higher by more than one
  > standard error and the missed set holds at least twenty trades. Otherwise leave the offset
  > unchanged.

  The rule is written into `books.jsonl` at the missed book's declaration and into every daily
  report, labelled as declared before the first session.

## The ten-second window and the quote record (12 December, fourth ruling)

- An entry now rests for up to `entry_window_sec` (10). A watcher thread per order polls its status
  and samples the quote every `entry_sample_sec` (0.5), cancels at the deadline or on fill, and keeps
  sampling for `entry_post_window_sec` (60) after the cancellation. The cycle never waits on it; if
  the next minute arrives first, reconcile cancels the order.
- Per order, `entry_window` in decisions.jsonl records: send time, fill or cancel time, limit price,
  the ask at the send, the highest and lowest ask while it rested, the number of quote updates, the
  last trade beside the ask throughout, and, for a cancelled order, whether the ask returned to the
  limit within the post window and at what second. `spread_widening_suspected` is set when the ask
  moved and the last trade did not.
- Mechanism and verdict are kept apart. `mechanism_classification` (cancel_too_early, limit_too_tight,
  both, unclear, filled_within_window) is a reading of the quote. The verdict is the missed book's
  result on the same order, joined by order_id in the report; every row carries
  `missed_result_pct` beside the mechanism figures and the report states that "it came back" is not
  "we should have waited".

## Missed groups, tick recording, V5 and latency (12 December, fifth ruling)

- The missed set is split by mechanism and each group is judged on its own: `returned` (the ask came
  back to the limit) is priced at the limit and its lever is the window; `ran` (the ask never
  approached) is priced at the first ask after the cancellation and its lever is the offset. Each
  group needs at least twenty trades of its own and must beat the filled set by more than one
  standard error. The groups are never combined into one number. `unclear` is carried and has no
  lever.
- The tick record is now persisted rather than sampled: every quote and trade for a symbol with a
  resting order, from the send through sixty seconds after the cancellation, is written to
  `window.jsonl` in one record per flush, bounded to those symbols.
- V5: the approved rules with the entry offset at 5 bps (cap 6 bps), run as a whole virtual account
  with its own slots, cash and cooldown. The report gives V5's result, the overlapping entries' fill
  price difference in cents and bps, and states that fill time is not observable in a virtual book.
- Corrected reasoning, recorded here so it is not repeated wrongly: every signal sends an order, so
  the missed set already contains every unfilled order, winners and losers alike. V5 is needed
  because slot occupancy, cash, cooldown and the ordering of later trades are only visible in a whole
  portfolio, and because the missed entry price is estimated while a wider limit fills inside the
  window at its own price.
- The honest limit, in the report beside V5: V5 is virtual and priced from the same ticks, so it adds
  no information about real execution quality; only a real session with the wider offset in the real
  account measures that.
- Latency: every stream message records the gap between its exchange timestamp and its receipt.
  `system.jsonl` gets one latency record per cycle (p50, p95, max, count for the minute), the report
  gives per-minute figures, the worst minute and the minutes over the warning threshold, and a
  window's figures are marked not trustworthy when its minute's p95 exceeded the threshold, with a
  warning line in the report rather than a silent number.

## The historical replay (12 December, sixth ruling)

- Forward walk: `history.run_years` plays the sessions in order. Each session's volume baseline,
  universe ranking, in-play history and ATR calibration come only from the sessions strictly before
  it, and the day's bars are read one minute at a time as the session unfolds.
- Enforcement is structural: `GuardedHistory` is the only data door, it knows the current day, and
  it raises `LookaheadError` on any read past it or on a baseline window that includes it. A
  statistic computed in one pass over the whole file cannot pass through it. A refused read is
  logged as `lookahead_refused`.
- The replay calls the live decision path: `session_runner` builds a `MondayEngine` with a
  `ReplayMarket` and `SimBrokerClient` virtual accounts and calls `on_minute` for every minute. The
  test patches `MondayEngine.on_minute` and asserts it ran, so a rule cannot drift into a copy.
- Holdout: a date boundary the walk refuses to cross without `allow_holdout`. Refusal raises
  `HoldoutError` and logs `holdout_blocked`; opening logs `holdout_opened` with the boundary and
  time. Tests cover both.
- Every historical report opens with the survivorship warning, verbatim: the universe is today's
  Sharia membership, names that left are missing, and every result is measured on survivors.
- CLI: `python3 -m monday.engine history --home DIR --history FILE --start D --end D --holdout D
  [--allow-holdout]`, writing `reports/history.md`.

## Condition seven, the pool restriction and the report (12 December, seventh and eighth rulings)

- **How condition seven was evaluated, plainly.** In the first replay build it was not: snapshots
  came from the minute close with a fixed 2 bps spread, so every historical signal passed c7 and the
  five-year run would have been the seven-condition strategy with six conditions.
- **What it is now.** The walk runs on bars; for every name where the other six conditions hold on a
  minute, the replay fetches the NBBO for that symbol and minute from Alpaca's historical quotes
  (`/v2/stocks/quotes`, feed `sip`), evaluates c7 and the entry limit price against it, and continues.
  A quote at minute t is data at t, so the walk stays forward. The number of requests is bounded by
  candidate minutes, not by the tape. If no quote can be had, or the quote is missing a side or
  crossed, the signal is written as `unquotable_signal` and is not taken; the count is reported per
  session. The synthetic close-plus-spread prices are used only for virtual fills, never for c7.
- **Pool restriction.** A name is in a session's pool only if it has bars for that session. It is a
  hard condition of the replay: names with no bars are removed before the universe lock, logged as
  `pool_restricted` with the missing names, and the per-year count of names actually in the pool is
  written at the top of the historical report (sessions, mean, min, max per year).
- **The warning** now states what remains: today's Sharia membership, restricted on each session to
  the names trading that day; a name that left the index before today is still missing; read the
  result as an upper bound. It is still the first line of every historical report.
- **Execution assumption**, immediately after the warning and before any number: c7 and the limit
  price use the fetched NBBO; fills are modelled at the minute close with a fixed 2 bps spread
  because the bars carry no intra-minute trade or quote path, which makes absolute returns
  optimistic, while comparisons between books inside one replay stay fair.

## The stop trigger, V1, V2 and V6 (12 December, ninth ruling)

- **Every book triggers on the last trade price**, the way the broker does; the bid is only the sale
  price once a trigger has fired. Each exit logs `trigger_price`, `trigger_source` and
  `exit_source`, and the report counts triggers by source. A book compared against the real account
  on a bid trigger would measure stop mechanics instead of execution.
- **V1 is declared, not post-hoc**: the top twenty names by relative volume at 09:35, where relative
  volume is today's first-five-minute volume over the mean of the same window on the prior fourteen
  sessions and that mean is built only from sessions before the day. The ranking is computed once
  over the whole pool and logged as `inplay_declared`, so membership does not depend on which name
  a book asks about first. Its declaration carries the note that the published replication of this
  filter lost money before costs. The post-hoc cut is still computed from V0's log as a diagnostic.
- **V2's stop is k x five-minute ATR14**, with k calibrated on the whole pool and never on the
  trades: k = 0.65% of price / median five-minute ATR14. The calibration logs k, the stop-width
  distribution and how many names end up with a stop wider than the daily stop allows, and it is
  declared as calibrated rather than chosen. Until k exists the book logs `book_parameter_missing`
  and takes no entries.
- **V6a and V6b** carry no target. The floor moves to +1.30% (V6a) or +0.65% (V6b) once profit
  reaches it, then a 40% giveback trail runs from the high-water mark, flat at 15:50. The floor is a
  resting stop order at the broker, moved up by patching that leg as the high-water mark rises, so it
  survives the engine dying; the trail is engine-managed because a 40% giveback is a fraction of the
  profit rather than a fixed distance, and every engine-decided exit goes through the quote gate (a
  stale quote defers it and logs `trail_deferred_stale_quote`). The declarations state the honest
  asymmetry: a return to the floor can fill below it through a gap, so each is A plus a small
  downside, not A plus free upside. The two differ in nothing else, so their comparison is exactly
  how much room the runner gets against how much of the gain is protected.

## The feed gate (12 December, tenth ruling)

- The SIP subscription has no readable REST surface, so the socket is the only place the entitlement
  is observable. On startup the engine probes with `feed=sip`, reads the first quote, and prints one
  line before anything else: the feed requested, the tape observed, the timestamp of the first quote
  and whether auth was refused. The tape is inferred from the exchange codes on the messages, since
  an IEX-only feed carries IEX (venue V) and nothing else; that inference is stated in the code next
  to the refusal.
- **Hard refusal, not a warning.** If SIP was requested and auth fails, or the URL selects another
  feed, or the first quote arrives on a tape that is not SIP, the engine logs `feed_refused`, prints
  the reason to stderr and exits 2 without reaching the open. A session on IEX while the declarations
  say SIP would invalidate every number in the report, so it is made impossible rather than logged.
  The stream reader re-raises the refusal instead of entering its reconnect loop.
- Tested with scripted frames: an IEX-only tape, a refused auth, a genuine SIP tape, a URL that
  selects IEX, and a live-run refusal that never reaches pre-open.

## Not tested until the subscription and the VPS exist

- The real SIP stream: entitlement, 190 subscriptions on one connection, sustained throughput.
- The two paper accounts' real bracket/OTO/OCO behaviour and PATCH of a stop leg.
- The 20-session SIP volume baseline build (about 1.5 million one-minute bars) and its run time.
- The universe ranking on SIP (the approved ranking is provisional, built on consolidated bars).
- systemd, the mail relay and the chat summary.

## Decisions taken, and what is still his

Settled by his rulings, and built: the entry is a day-only limit at ask + max(1 cent, 0.02%) with a
0.03% cap; the offset question is decided by the declared ten-session rule and V5; V1 and V4 use the
top twenty by relative volume at 09:35; V2's k is calibrated on the pool; V6a and V6b are declared;
the shadow book's A leg does not exit below VWAP; the stop triggers on the last trade price in every
book.

Still his, and not chosen here:

1. `inplay.decided` and its thresholds stay false and zero. V1 and V4 do not wait on them, but if he
   wants a threshold on top of the top-twenty cut, that is his number to set.
2. Whether any V6 variant is promoted to a real account after the comparison. The books are virtual
   and decide nothing on their own.
3. The VPS purchase and its SSH details, and the mail or chat alert channel on the server.
4. Whether the first session's entry may be a limit at all: v1.14 section 2.7 says market orders,
   his commissioning instruction says the limit. The build follows his instruction.
