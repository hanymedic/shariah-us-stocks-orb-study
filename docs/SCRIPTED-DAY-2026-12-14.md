# The scripted day, 14 December 2026

This is the half of the Monday condition that has not happened. It is written so that someone who has not read the code can run it and judge the result, and so that "clean" is a list of assertions rather than an impression.

Two layers. Layer 1 can be run tonight with no code change. Layer 2 is the acceptance run the register means by "a full scripted day", and it needs one line in the tree (`L34`) before it can contain a trade. Neither layer replaces the other: Layer 1 exercises orders against a fake broker but leaves no PT_HOME for a monitor to verify; Layer 2 leaves a verifiable PT_HOME but, as the code stands, no orders.

---

## What the scripted day proves

A full session of the live engine — pre-open, one cycle per closed minute from 09:31 to 16:00, the 15:50 close, the 15:52 confirmation — driven from a script instead of the market, with a fake broker instead of Alpaca, and then judged from the records it wrote:

- the seven conditions and the in-play ranking produced a real entry, at a real limit, from a real decision quote;
- the broker filled it, and the exit path closed it (a stop, a target or the flatten) and booked the P&L;
- both accounts are flat and hold nothing working at the close, and the zero check confirms it;
- the chain verifies end to end, and nothing in it says `chain_broken`;
- the backstop has nothing to alert about.

## What it does not prove

- It is not the market. A scripted day cannot show a bad print, a halt that never lifts, a rejected order from Alpaca, or a fill worse than the model. Those are the live risks and they are what the paper sessions are for.
- It does not prove the exit rule's edge. That is the replay's job (`L18`), and it is a modelled number.
- It does not prove the watchdog. The watchdog's signal is a stale heartbeat, and a scripted day never stalls.

---

## Layer 1: the whole-day harness that exists (runnable tonight)

```bash
cd /opt/paper-trading-orb
python3 -m pytest tests/test_day_simulation.py -q
```

73 tests. Each one runs every cycle of a session (390 of them) against a random-walk market and a simulated broker with partial fills, failing order reads, blown-out spreads and dropped quotes, and after **every cycle** checks the engine's behaviour against what the broker actually holds:

| invariant | what it asserts |
|---|---|
| slots | positions held plus buys still working never exceed 2 |
| window | no buy before 09:35 or at/after 15:30 |
| sizing | each buy is at most 20% of equity and keeps 2% of cash in hand |
| deployment | money in positions never exceeds 40% of equity plus a tick |
| cooldown | no buy within 30 minutes of an exit on that symbol |
| no re-entry | no buy after a real stop on that symbol that day |
| seven | every buy follows a decision record with all seven conditions true |
| flat | from 15:50 on, every cycle ends with nothing held and nothing working |
| daily stop | after equity hits the floor, no buy is sent again |
| chain | the log verifies at the end of the day, manifest and all |
| no blind buy | no buy while the name has no quote |
| no crash | `engine.main()` never raises |

**Expected:** `73 passed`. **Runtime:** about twelve minutes on this filesystem, less on the VPS (it is fsync-bound). **Needs:** nothing but the repo and Python 3.10 — no credentials, no network, no PT_HOME, no market.

**Judged by:** the exit code. One failing test names the invariant, the seed and the cycle, and seeds are fixed so it reproduces.

This is the strongest whole-day check that exists today and it is the one to run first, because it is the only one that already includes orders.

---

## Layer 2: the acceptance run (`monday.engine replay`)

### The precondition: the tree now attaches the accounts, the harness must supply the broker

`replay()` used to build its own engine and never call `attach_accounts()`, so the run had **no accounts** and a `close_1550` over nothing looked like a pass. That was `L34`, and it is fixed at `3e46019`: `if not engine.accounts: engine.attach_accounts()`. The accounts now exist, they are left alone when the caller supplies them, and a test proves a scripted day with them actually fills.

What the fix does not do, and what this layer still needs, is make the run hermetic. On the VPS the acceptance path injects no clients, so `attach_accounts()` builds **real paper clients** from `creds_a.json` and `creds_b.json`. With placeholder credentials the run gets 401s and never fills, and reads like an engine failure. With real paper credentials it sends **real paper orders at prices the script invented**. Neither is a scripted day.

So the harness must hand `replay()` an engine that already carries the fake broker, which is exactly what `tests/test_monday_replay_accounts_l34.py` does:

```python
eng = build(home)                       # the harness's engine, fake clients attached
out = E.replay(home, script, engine=eng)   # replay() leaves those accounts alone
```

`build()` is the fixture in `tests/test_monday_engine.py`; its clients are fakes that fill against the script, in the shape of `SimBroker` in `tests/test_day_simulation.py`. No credentials, no network, no money, and — the part that matters — no path by which a scripted price can reach a broker that is pricing from the live market.

This is a harness line and not a tree defect. It belongs in the register beside `L34`, not in the commit that closed it.

### What it runs on

A JSON script. The format is the one `monday.engine.replay` already reads:

```json
{
  "day": "2026-12-14",
  "symbols": ["NVDA", "AMD", "QQQ"],
  "preopen_at": "09:25",
  "minutes": [
    {"at": "09:31", "bars": {"NVDA": [{"t": "2026-12-14T14:31:00Z", "o": 100.00, "h": 100.40, "l": 99.90, "c": 100.30, "v": 52000}]},
     "quotes": {"NVDA": [100.28, 100.32]}},
    {"at": "09:32", "bars": {"NVDA": [{"t": "2026-12-14T14:32:00Z", "o": 100.30, "h": 100.90, "l": 100.20, "c": 100.85, "v": 61000}]},
     "quotes": {"NVDA": [100.83, 100.87]}}
  ],
  "close_at": "15:50",
  "confirm_at": "15:52"
}
```

- `bars` are completed one-minute rows, stamped at the **start** of their minute in UTC (`09:31 ET` = `14:31Z` in December). Every row needs `t`, `o`, `h`, `l`, `c`, `v`.
- `quotes` are `[bid, ask]` or `[bid, ask, ts]`; without a `ts` the engine stamps the minute, which is what the strict quote door then reads. A quote older than five seconds on its own timestamp is refused by design, so a scripted day should pass two values and let the engine stamp them.
- `QQQ` must be present every minute the engine evaluates, because the relative-strength condition compares against it.
- The script must be long enough to reach a decision: the entry window opens at 09:35 and the opening range needs the first five minutes, so the earliest possible entry is 09:39. A useful script is 09:31 to 09:45 with a name that trends up, then a stop, then a quiet run to 15:50 — about 400 minutes if it is written out minute by minute, which is why the fixture should be generated by the same `Market` walk the harness uses rather than typed by hand.

### The pre-open inputs it needs

A script is not enough. `_signals` will not mark anything ready without these, and without them the day runs clean and trades nothing — the vacuous pass this spec exists to prevent:

- `config.json` in the acceptance home, with both accounts declared and the session window as specified;
- the universe pool CSV the config names (`universe.pool_csv`);
- the 14-session volume baseline (`mean_open5_volume` per symbol) that the relative-volume condition and the 09:35 in-play ranking both read;
- `creds_a.json` / `creds_b.json` — for a fake-broker run these are only read to construct a client that is then replaced, so any placeholder works, but they must exist.

The pre-open records prove the inputs arrived: `log/preopen.jsonl` must contain `inplay_declared` with a non-empty `ranked` list and a `pool` greater than zero.

### The command

```bash
# an acceptance home, never the live one
export ACC=/opt/pt-sessions/acceptance
python3 -m monday.engine replay --home "$ACC" --script sessions/scripted-day-2026-12-14.json
```

It takes the one engine lock (`replay` is in `WRITING_COMMANDS`), so no engine may be running against that home. It writes `state.json`, `log/*.jsonl`, `head.json`, `portal_live.json` and the report under `$ACC`, exactly as a live session does.

**Runtime:** seconds for the script itself. **Needs:** the repo, Python 3.10, a writable acceptance home, no network, no market credentials. **Never** point `--home` at `/opt/pt-sessions/current`.

### "Clean" is these twelve assertions

Run them after the command, against `$ACC`. Each one is a single command and a single yes or no.

| # | assertion | check |
|---|---|---|
| A1 | the run finished and printed one result per scripted minute | `test $? -eq 0` and the printed array length equals the number of `minutes` in the script |
| A2 | the pre-open declared the in-play set from a real pool | `jq -r 'select(.kind=="inplay_declared") \| "\(.top_n) \(.pool) \([.ranked[].symbol] \| join(","))"' $ACC/log/preopen.jsonl` — `pool` > 0 and the traded symbol is in the list |
| A3 | each account sent at least one buy, after a decision record with all seven conditions true | `jq -r 'select(.kind=="buy") \| "\(.account) \(.symbol)"' $ACC/log/decisions.jsonl` — at least one `A` and one `B`, and the matching `decision` record has `c1..c7` all true |
| A4 | each buy filled, at or inside its limit | `jq -r 'select(.kind=="fill") \| "\(.symbol) \(.fill) \(.limit_price)"' $ACC/log/decisions.jsonl` — `fill <= limit_price` for a buy |
| A5 | an exit closed the position and booked a P&L | `jq -r 'select(.kind=="exit") \| "\(.symbol) \(.rule) \(.pnl)"' $ACC/log/decisions.jsonl` — at least one row with a non-null `pnl` |
| A6 | the flatten ran and left nothing held | `jq -c 'select(.kind=="close_1550")' $ACC/log/decisions.jsonl` — both accounts' `positions_after` empty and `working_after` empty |
| A7 | the zero check ran and confirmed | `jq -c 'select(.kind=="close_confirmed")' $ACC/log/decisions.jsonl` — one record, no `problems` |
| A8 | nothing reported a broken chain | `grep -c chain_broken $ACC/log/*.jsonl` — zero in every file |
| A9 | the chain verifies | `python3 -m monday.engine verify --home $ACC` prints `chain VERIFIED` and exits 0 |
| A10 | the portal published the day's own record count, not the tail's | `jq '.chain.records, .chain.verified' $ACC/portal_live.json` — `verified` true and `records` equal to the total `verify` prints. **This one fails today**: `L35` has the portal reading the per-cycle tail report, so `records` will be a handful and `in_head_chain` null |
| A11 | the fake broker was never unreadable | `grep -c order_status_unavailable $ACC/log/system.jsonl` — zero |
| A12 | the backstop had nothing to say | `test ! -f $ACC/alert_backstop.json` |

**All twelve pass = the scripted day is clean.** Any one fails = it is not, and the failing assertion names the thing that is wrong. A10 and A12 are the two that test the wiring rather than the engine, which is deliberate: they are the two places where tonight's tree is green in its tests and silent in production.

### Judgement rule for the open

- Layer 1 green **and** Layer 2 clean (all twelve) → the Monday condition is met on the scripted half.
- Layer 1 green and Layer 2 failing only on A10 or A12 → the engine behaves; the portal and the backstop are mis-wired, and that is a decision for the owner, not a silent pass.
- Layer 2 failing on A3 or A4 or A5 → the day did not trade, and the run proves nothing; do not read it as a pass.
- Layer 2 failing on A6 or A7 or A9 → **do not run Monday.** That is the flatten, the confirmation or the log itself.

### Who can run it, and when

Anyone with the repo and Python 3.10: the publisher, the monitor, or the owner in his own shell. No credentials, no money, no market access. Run Layer 1 tonight if there is time; run both at **08:45 ET**, after the code is final and before the 09:20 pre-open, on the acceptance home. Fifteen minutes for Layer 1 on the VPS, two for Layer 2.
