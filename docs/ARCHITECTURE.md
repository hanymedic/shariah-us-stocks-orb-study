# Architecture

The engine is one Python file with no third-party dependencies. It is meant to be started once per cycle by a scheduler (cron, systemd timer, or a loop). Each start does one complete cycle and exits. Everything that must survive between cycles is either in `state.json` or at the broker.

```
                 ┌──────────────── scheduler: one start per cycle ────────────────┐
                 ▼                                                                 │
 ┌─────────────────────────┐   lock held by another instance → note in lock_skips.log, exit
 │ acquire engine.lock     │───────────────────────────────────────────────────────┘
 └───────────┬─────────────┘
             ▼
 load config.json, state.json (a new session date starts a fresh state)
             ▼
 broker: clock, account, positions
             ▼
 1  reconcile orders left working by the previous cycle
      filled            → fills.jsonl, blotter, closed list, cooldown
      canceled/expired  → fills.jsonl
      status unreadable → keep pending, system.jsonl
      still working buy → cancel + confirm, settle on what filled (levels from the average fill)
             ▼
 2  daily stop       equity ≤ start × (1 − 2%) → halt; cancel all working; liquidate
             ▼
 3  market data      snapshots (quote, last trade, daily bar) for all names + QQQ
                     1-minute bars since 09:30 ET, every page
                     same-minute 20-session volume baseline (cached per day in vol_base.json)
             ▼
 4  signals          compute_signal per name → seven conditions, score, data_stale gate
             ▼
 5  flat time        at flat_by (15:50): cancel all working, then every exit below is a time exit
             ▼
 6  exits            per held position: quote validity → mark → stop / target / VWAP trend → sell_all
             ▼
 7  shadow book      open shadows exit by the same rules (quote gate included)
             ▼
 8  entries          09:39 ≤ t < 15:30, not halted:
                     not held, not working, not stopped today, 7/7, not in cooldown,
                     a valid quote (both sides, not crossed, ≤ 60 s old),
                     a free slot (held + working buys < 2), else → shadow;
                     size = min(20% equity, 40% equity − deployed, 98% cash) / ask; market buy
             ▼
 9  mark to market   state.json, equity.jsonl, curve.json, portal_live.json
```

## Files and what they own

| File | Role |
|---|---|
| `engine/engine.py` | the cycle above, the broker client, the log chain and its verifier, the `verify` command |
| `engine/exits.py` | one classification per exit: target, stop, invalid-quote, time, trend, daily-stop. Used by the blotter, the CSV and the report |
| `engine/logcounts.py` | rejection counts derived from the log (not from `state.json`), and their reconciliation with the state |
| `engine/report.py` | end-of-day report: `trades.csv`, `summary.json`, `shadow.csv`, `report.md` |
| `engine/config.json` | every parameter. `watchlist` lists the names to score; `data_feed` is `iex` or `sip` |
| `engine/harness/` | a fake Alpaca broker and the replay scenarios: the gate for any new code path |

## The data directory

`engine.py` keeps its data beside itself unless `PT_HOME` points elsewhere. The repository keeps each session in its own directory under `sessions/<date>/`.

```
<PT_HOME>/
  config.json  creds.json (never committed)  state.json  vol_base.json
  engine.lock  lock_skips.log  portal_live.json  portal_blotter.json
  log/
    decisions.jsonl   entries, exits, settlements, daily stop, cancel-all
    rejections.jsonl  every scored name that was not bought, and why
    fills.jsonl       every order result: filled qty, planned qty, prices
    shadow.jsonl      signals with no free slot, tracked to their own exit
    system.jsonl      baselines, errors, code changes, chain boundary
    equity.jsonl      one mark per cycle
    quotes.jsonl      quotes refused by the validity gate (none were written on 11 Dec)
    head.json         the chain head and each file's count and last hash
    curve.json        the intraday equity curve
```

## The log chain

Every record in the seven chained files (the six above plus quotes.jsonl) carries `prev` (the hash of the record written just before it, in any file) and `hash = sha256(prev + canonical_json(record_without_hash))[:16]`. There is **one** chain across all of them: no file can be edited, shortened or reordered on its own. `head.json` names the newest record and, for each file, its record count and last hash.

`engine.py verify --log <dir>` recomputes every hash and checks:
- every record's content matches its hash;
- no hash appears twice;
- the head is the last record of some file;
- within each file, every record follows the line above it or a record in another file, and records rise in chain order;
- a record starts again at `genesis` only at a logged boundary (`chain_unified`);
- each file still has the count and last hash that `head.json` recorded;
- the chain boundary's per-file heads and counts are still present;
- every record is reachable from the head, except the per-file chains that predate the boundary.

The 11 Dec session ran on per-file chains until 13:29:40 ET and on one chain after that. The `chain_unified` record in `system.jsonl` is the boundary. It names each file's head at that moment, so the morning's records are protected too.

## Orders

All orders are `market`, `day`, with a `client_order_id` of `pt-<SYMBOL>-<ms>`. The engine does not place bracket orders: it watches stop and target itself, each cycle, against a validated quote. That is why the quote-validity gate and the cycle frequency matter.

- **Partial buy:** a buy not complete by the next cycle is cancelled. What filled is kept, and its stop and target are recomputed from the average fill (the owner's decision, 11 Dec 13:21 ET).
- **Cancel confirmation:** every cancel waits for the broker to confirm a terminal status. A cancel that returns `filled` is recorded as an execution.

## What the specification adds (not built)

See `docs/specs/v01-spec-2026-12-11.pdf`:
- SIP one-minute data;
- the 190-name universe scored with the top 100 traded;
- two paper accounts (A and B) driven by one engine and one data connection;
- the 2.5A shadow book for names 101–190 with A and B virtual outcomes;
- a server deployment;
- the portal.

The red-team review adds one more requirement for the A/B design: a paired per-entry ledger (`docs/review/RED-TEAM-ASSESSMENT.md`).
