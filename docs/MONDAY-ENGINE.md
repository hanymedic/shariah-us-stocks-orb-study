# The Monday engine

Built beside `engine/` and not inside it. Friday's engine, its log and its verification are
untouched, so the 11 Dec session still verifies and its report still reproduces. The one edit to
`engine/engine.py` is `parse_iso`, which now normalises fractional seconds so Python 3.10 (Ubuntu
22.04) parses the same timestamps 3.11 does; it changes no recorded data and no decision.

```
monday/
  chain.py        one hash chain over every Monday log file, recomputed on verify, sessions linked
  marketdata.py   SIP websocket (stdlib), one-minute candles from trades, quotes, bars pagination,
                  /v2/assets, daily traded value; ReplayMarket for tests
  signals.py      the seven conditions, the four data gates, EMA/ATR/VWAP, volume baseline
  universe.py     190-name pool, top-100 cut by 20-session traded value, both hashes
  accounts.py     accounts A and B: limit entries at ask+1c with bracket legs, B's split and moved stop
  books.py        V0-V4, V5, V6a and V6b virtual books, each a whole account; the post-hoc cut
  ledger.py       the paired per-entry ledger
  shadow.py       the shadow book for ranks 101-190, as delivered by its author, unchanged
  engine.py       the process: pre-open, one cycle per closed minute, 15:50 close, 15:52 confirm
  watchdog.py     stopped process, feed drop over two minutes, broken chain
  portal.py       the portal payload, built from files only
  report.py       the daily report from the logs
  deploy/         systemd units and timers
```

## What a cycle does

1. **Assets and halts.** `/v2/assets` for the universe (`tradable`, `status`; a missing record is
   refused, never assumed tradeable) plus the `statuses` channel of the SIP stream for halts and
   resumptions (`T:"s"`). `/v2/assets` carries no halt state; the status stream does.
2. **Reconcile** both accounts. A failed status read keeps the order pending.
3. **Daily stop** per account at 2% below that session's opening equity (98,000 at a 100,000
   start), independent: cancel working orders, liquidate, no entries. The percent is the only
   source in `config.json`; there is no fixed level key for the code to fall back to.
4. **Signals** for all 190 names on the last completed candle. Four gates keep a score out of 7:
   `data_stale`, `no_quote`, `crossed_quote`, `quote_stale`.
5. **Exits.** A's levels live at the broker as a bracket. B's runner is engine-managed: entry-price
   stop, a one-minute close below EMA9, a close below VWAP, or 15:50.
6. **Shadow book.** Ranks 101-190, recorded live with the seven conditions and their values, the
   slot test, both virtual legs and the same constraints. Never ordered.
7. **Entries.** Top 100 only, day-only LIMIT at ask + 1 cent, bracket legs, stop/target from the
   decision ask. B sends a bracket for the first half and a stop-only order for the second; an odd
   share goes to the second half. A partial buy is cancelled and an OCO carries the levels from the
   average fill.
8. **Books.** V0-V4, V5, V6a and V6b on the same signals, each with its own slots, cash and
   cooldown; buy the ask, sell the bid; every stop triggers on the last trade price the way the
   broker's does, and each exit records which price set it off. V1 and V4 trade only the top twenty
   names by relative volume at 09:35 (today's first five minutes over the mean of the same window on
   the prior fourteen sessions, that mean built only from sessions before the day); V1's declaration
   records that the published replication of that filter lost money before costs. V2's stop is k
   times the five-minute ATR14 with k calibrated on the whole pool, never on the trades. V5 runs the
   5 bps entry offset as a whole account. V6a and V6b are identical except the profit floor, at
   +1.30% and +0.65%: the floor is a resting stop order at the broker, moved up by patching that leg
   as the high-water mark rises, the trail is engine-managed with the quote gate, and neither is free
   because a return to the floor can fill below it through a gap. The missed book follows every
   entry cancelled unfilled, priced at the first ask after the cancel, under both exit rules; after
   ten sessions each mechanism group moves only its own lever, the ran group the entry offset (one
   step to 5 bps, cap 6 bps) and the returned group the entry window (10 s to 20 s, and 20 s is the
   last step). The post-hoc cut is still computed from V0's trades as a diagnostic.
9. **Paired ledger.** One record per real entry, both exit rules evaluated minute by minute from the
   same decision ask, written when both paths are complete.
10. **Measurements.** Every entry writes `entry_fill_measure`: decision ask, limit price, whether it
    filled, seconds to fill, and the distance from the decision ask, so the one-cent offset is
    revisable on numbers. At 09:35 every pool name writes `inplay_measure`: first-five-minute
    volume, the mean of that window over the prior 14 sessions, the ratio, and the gap. The ATR
    multiplier for V2/V4 is calibrated from history before the session as k = 0.65% divided by the
    median five-minute ATR14% over the pool, each name's ATR measured at the previous close over
    the 14 most recent completed bars (spanning into the prior session when the last one is
    short), so that the median stop width is 0.65%. It is logged with the resulting stop-width
    distribution and declared as calibrated, not chosen.
11. **Mark, persist, publish.** `bars.jsonl` gets one row per closed candle (symbol, minute, OHLC,
    volume, trade count). The heartbeat, the portal payload and the chain verification follow.

## The log

One chain across every file in `config.json`'s `log_files`: system, universe, preopen, bars,
decisions, rejections, fills, shadow_book, books, paired, quotes, equity, watchdog. Each record
carries `prev` and `hash = sha256(prev + canonical(record without hash))[:16]`; `head.json` carries
the head and each file's count and last hash; the first record of a session points at the previous
session's last hash.

`bars.jsonl` is 190 names x 390 minutes = 74,100 rows, about 11 MB of JSONL a session, and the
chain covers it like every other file: a deleted candle breaks the manifest count or the next
record's `prev`.

## The historical replay

`monday/history.py` walks five years of SIP history one session at a time, forward only, and calls
the live `MondayEngine.on_minute` for every minute rather than a copy of the rules. Its only door to
data is `GuardedHistory`, which raises `LookaheadError` on any read into the session being played or
past it, and on any baseline window that would include the day itself. The volume baseline, the
universe ranking, the in-play history and the ATR calibration for a session are all computed from
the sessions strictly before it. The sealed holdout is a date boundary the walk refuses to cross
unless `--allow-holdout` is given; a refusal and an opening are both logged (`holdout_blocked`,
`holdout_opened`). Every historical report opens with the survivorship warning: the universe is
today's Sharia membership, so earlier names that have left are missing and every result is measured
on survivors.

## Tests

`tests/test_monday_*.py`: the chain and its tamper cases, the 190/100 split and the hashes, bars
pagination at 190 names, the websocket handshake and reconnection, A and B's orders and the partial
fill and the moved stop, the books and the post-hoc filter, the paired ledger, the shadow book,
assets and halts, the watchdog, the portal with every socket disabled, and the interpreter floor.


## Acceptance runner

`python3 -m monday.acceptance --list` lists every item. Run one part at a time so no command window
is the limit, and let it merge into one file:

    python3 -m monday.acceptance --out acceptance.json --only fast,scenarios,4,5,6,7,8,9,10,11-12,13,14,15,15a,15b,15d,3-15c,feed
    V06_TESTS=/path/to/v06/tests python3 -m monday.acceptance --out acceptance.json --only 16-18-contract
    for s in 1 2 3 5 8 13; do python3 -m monday.acceptance --out acceptance.json --only day-sim-$s; done
    python3 -m monday.acceptance --out acceptance.json --report acceptance.md --only day-sim-forced

Each item runs as its own subprocess and records pass or fail with the number behind it. Items that
cannot run in the sandbox (the VPS run, the replay builder's items, the relay) are written as
"not run" with the reason, never as a pass.

## The one command an outside watcher needs

    python3 -m monday.watchdog state <home> [unit]

One JSON object: the unit's active state, the last heartbeat with its age, the last quote and bar
timestamps, the chain head and whether it verifies, the accounts' positions, the last twenty alerts
and the alert files, and a verdict of `ok` or `attention`. It reads files and runs
`systemctl is-active`; it writes nothing. The unit name defaults to `paper-orb` or `ORB_UNIT`.


## Condition ablation and the entry-window sweep (measurement only)

`monday/ablation.py` answers whether seven conditions beat three. It reads the candidate dump the
replay writes, re-runs the gate with one condition removed (and every two- and three-condition
subset), and prices every trade with the books' own fill model and costs.

THE ENCODING IS THE DUMP'S, NOT THIS DOCUMENT'S. The replay writes gzip JSONL per calendar year:
`candidates-<year>.jsonl.gz`, one row per (day, minute, symbol) where at least one of the seven
conditions is true, all day, in and out of the entry window, and `bars-<year>.jsonl.gz`, one row per
day holding that day's bars. The fields the reader uses, exactly as they are named in the file:

    day            "YYYY-MM-DD"
    minute         integer minute index from 09:30
    hhmm           "HH:MM" — the reader uses this one for the cutoff sweep
    symbol         ticker
    flags          {"c1": true|false|null, ... "c7": ...}
    c1_bar         the bar half of condition 1, on its own
    score          how many conditions are true
    score_known    how many of the seven were decidable
    ask, bid       the quote at that minute, null when there is no recorded path
    rs             the stock's gain from the open minus QQQ's
    close, vol, base_vol, orh, vwap, ema9
    entry_window   boolean flag, not a filter: the sweep needs the out-of-window minutes
    in_play        boolean or null

A flag whose evidence is missing is NULL, never false: condition 1's ask half and condition 7 need a
quote, and a name-minute with no recorded path carries null there. The gate is therefore three-state:
a null kept condition makes the row undecidable, so the trade is not taken and the row is counted in
a separate `undecidable` column, never as a failed condition. A filter that needs all seven must
require `score_known == 7`. Without that rule every ablation row understates the gate.

If this section and the dump ever disagree, the dump wins and this section is the thing to fix. The
reader was written against a real 6,858-row sample: 3 days, 6 symbols, `score_known` 7 on every row
and no null flags in that sample, so the undecidable path is covered by a synthetic test rather than
by the sample.

    python3 -m monday.ablation --candidates candidates-*.jsonl.gz --bars bars-*.jsonl.gz \
        --tape tape/2025-02-01.json --home /var/lib/paper-trading \
        --out ablation.json --report ablation.md

What it guarantees in code:
- the sealed holdout is refused, not filtered: the boundary is read from `HOLDOUT-SEAL.json` in
  `--home` (the seal's 2025-12-12), a run with no seal is refused, and `--holdout-start` only asserts
  the seal's value - it refuses when the two disagree, and it is never a substitute for the seal;
- the gate is the engine's own flags, not recomputed here;
- one fill model for every variant, and it is the run's own: the entry rests at the §6 limit against
  the recorded ask path (`--tape`, required, no fallback) from the decision instant, the stop triggers
  on the bar's low and sells at the bid, the target needs a print a cent through it, the flatten is
  the session's own from `session-overrides.json` (a half day flattens at 12:50), and the costs are
  the books' commission and 2 bps per execution. A candidate whose limit never came back is counted
  as `unfilled`, never priced off a bar's close;
- the books' constraints: two slots, 20% size, 30-minute cooldown, no re-entry after a stop;
- it writes its own files and touches no engine log, and it changes no live rule.

The report is a table: all seven as the baseline, one row per single removal with the change in trades
and in net, the ten best two- and three-condition subsets, and the entry-window cutoff sweep.

The sweep moves the entry cutoff through 10:00, 10:30, 11:00, 11:30, 12:00, 13:00, 14:00 and the
current 15:30, and reports trades, net after costs, win rate, average trade and the change against
15:30. It does not re-run the replay: each candidate already carries its entry time and each trade is
priced from its own forward bars and the recorded path, so a tighter cutoff only removes
later trades. The report carries
the reason it is a sweep and not the single 11:30 variant: 11:30 comes from someone else's search over
about 8,000 combinations, a real effect shows as a smooth gradient, and a spike at one value is noise.
The time-of-day buckets are still available with --with-time-of-day and are off by default.
