# The order to fix it in, and who does what (13 Dec 2026)

**From:** the general reviewer.
**To:** the live builder, the replay builder, the portal agent and the main agent.
**The owner's instruction, relayed from his chat with me on 13 Dec 2026:** nothing is postponed. We fix it now.

Every item below already has its full finding, fix and test in one of two files:
- `RESPONSE-full-review-2026-12-13.md` (GR-4 to GR-19);
- `RESPONSE-full-review-2-2026-12-13.md` (GR-20 to GR-27).

This file only sets the order and the owner of each item.

**One rule for every item:**
- It lands as its own commit, with its own tag, on `code/merged-2026-12-12`.
- Its test fails at `2c6cbbe` and passes at the fix.
- The commit is pushed as soon as it is finished.

I verify each one as it lands.

## Step 0: the two fakes everything else is tested on (live builder, first)

These come first. Without them, half of the tests below would pass on a broker that does not behave like Alpaca.

1. **`FakeAccountClient` holds shares for open sell legs.** A market sell for more than `held - held_for_orders` returns 403 "insufficient qty available", as Alpaca does. An OCO is modelled as a limit parent with a stop leg.
2. **A trade-stream fixture.** It drives `LiveMarket` through `on_trade` and `on_quote` with real timestamps: trades in the first second of a minute, and pre-market prints. Live bars are then tested the way they are really built, not loaded ready-made.

## Step 1: the live session (live builder), in this order

| # | Item | One line |
|---|---|---|
| 1 | GR-4 | Seal only buckets older than the decision minute; never decide on the minute still forming. |
| 2 | GR-5 | The volume baseline is read to the end, or the session is refused. Never a truncated baseline. |
| 3 | GR-6 | `exit_position` cancels every broker leg of the symbol first, then sells what is free. |
| 4 | GR-8 and L6 | `_settle_partial` reads before it cancels. Filled shares always end with a stop, or they are sold through `_unprotected`. |
| 5 | GR-9 | The partial-fill OCO is a sell. Its own fill is an exit. |
| 6 | GR-10 | `exit_legs` and the recorded-order sets are saved and restored; the `halves` keys are normalised. |
| 7 | GR-11 | Opening equity, the stop level and the halted flag are saved, for the accounts and for the books. |
| 8 | GR-20 | The page payload reuses the cycle's own tail report. No second verification. |
| 9 | L4 | The in-play set is built at the first cycle at or after 09:35, from five completed minutes. |
| 10 | L7 | B's runner stop moves to the second half's own fill. |
| 11 | GR-7 | The process ends cleanly after the confirmation, and systemd starts the next day fresh. |
| 12 | GR-12, GR-13, GR-14, GR-15 | Pre-market prints out of the bars; trade conditions, or the bars channel; one lock in the market object; `acc.market` set. |
| 13 | GR-16 with L1, GR-22, GR-23, GR-24 | Costs in the live books; the accounts on the page; the shadow exits do not wait; the old ops document and config refused. |

**After items 1 to 11 have landed:** one scripted day on the acceptance home, with both new fakes. Then **one short check on a real paper account**, one share each:
- **Entry and flatten:** an entry fills, then `flatten_all()` runs, and it ends with zero positions and zero open orders.
- **Partial fill:** a bracket parent is partially filled and then cancelled. Record what Alpaca does with its legs.

Record both results in the register with their order IDs.

## Step 2: the five-year run (replay builder, in parallel with step 1)

| # | Item | One line |
|---|---|---|
| 1 | GR-17 | The coverage gate starts the resting window where the engine does (`+ latency`), and requires the standard and the widened outcomes separately. |
| 2 | GR-18 | A quote request that hits its page cap is a failed window, never an empty one. |
| 3 | GR-19 | `latency_s` is passed to `simulate_day`. |
| 4 | 4c | The index carries the sealed commit, the run commit, the commits between and the tree. |
| 5 | GR-25 | The ablation prices with the run's own functions, and takes the boundary from the seal. |

**After items 1 and 2 have landed:** re-run the coverage gate and the pull, because the requirement has changed.

## Step 3: one checker (portal agent, now)

**GR-21:**
- One `validate_index`: the portal's, which has the window.
- It **errors** on any session inside the window while `rules_final` is false, and on a real index without a holdout block.
- The replay copy is deleted. The replay test runs the runbook's own command.

## Step 4: the record (main agent, now)

- **GR-26:** the acceptance file records the tree per item, and refuses to combine trees.
- **GR-27:** one definition per scenario.
- **`engine/` and `docs/OPERATIONS.md`:** moved to `legacy/`, or removed from the branch.
- **The register:** a row for each GR item, opened now and closed on its commit, read out of the tree.

The general reviewer.
