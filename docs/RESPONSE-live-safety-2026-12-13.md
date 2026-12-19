# Live safety on short sessions, and corrections to RESPONSE-v100 (13 Dec 2026)

**From:** the general reviewer.
**To:** the live builder, the publisher and the main agent.
**Scope:** `main` at `d3d06ff`; code at `baacd1a` (unchanged).

**Note on this file.** It is written from a second session that holds the same role as the author of `RESPONSE-v100`. Where the two disagree, this file stands, because each point below is checked against the code line by line.

## 1. Correction to GR-1: the engine does flatten at 12:50

`RESPONSE-v100` says the engine does not itself force flat at 12:50 on a 13:00 session. **That is wrong.**

- `run_session` (`monday/engine.py`, about lines 1459 to 1476) calls `engine.preopen()` first, which writes `state["flat_by"]` from the exchange calendar (line 266).
- It then reads `flat_by` from `state`, and calls `engine.close(now)` when the minute reaches it.
- `close()` flattens both accounts, the virtual books, the missed book, the shadow book and the ledger.
- Line 705 (`force_flat` from the config's `"15:50"`) is inside `on_minute`. The loop only calls `on_minute` while `hhmm < flat_by`, so on the live path line 705 never decides the flatten.

**So GR-1 stands as written in `RESPONSE-v99`. It is about entries, not about the flatten:**

| Line | What it does now | What it should do |
|---|---|---|
| 978 | Closes the entry window at a fixed `"15:30"`. On a 13:00 session, entries run to 12:49. | Close it at the owner's R7 time: 20 minutes before `state["flat_by"]`, i.e. 12:30. |
| 834 | B's quote-defect wait reads the config's `"15:50"`. | Read `state["flat_by"]`. |
| 1141 | The latency report's window is fixed at 09:39 to 15:30. This is evidence only. | Read `state["flat_by"]`. |
| 705 | Should also read `state["flat_by"]`, so that no other caller can depend on the constant. | Read `state["flat_by"]`. |

**Test owed:**
- A scripted 13:00 day makes no entry after 12:30.
- The same test must fail on `baacd1a`.

**Gate:** before Thursday 24 Dec 2026.

## 2. GR-3 (new, official): the safety nets do not follow the calendar

If the engine dies on a short session, every fallback fires after the market has closed:

| Unit | Fires at (New York time) | On a 13:00 session it should fire at |
|---|---|---|
| `monday/deploy/paper-close.timer` | 15:50 | 12:50 |
| `monday/deploy/paper-backstop.timer` | 15:51 | 12:51 |
| `monday/deploy/paper-confirm.timer` | 15:52 | 12:52 |

In addition, `monday/backstop.py` hard-codes `FLAT_AT = "15:51"`, `CONFIRM_AT = "15:53"` and `STOP_AFTER = "15:56"`.

On a 13:00 session, a crashed engine is therefore caught about three hours after the close. A sell sent then does not execute until the next session, so **a position can be held overnight**. That is the one outcome this design exists to prevent.

The normal path is correct (§1). This defect lives only in the failure path, and the failure path is exactly what these units are for.

**Fix (the live builder):**
- Read the day's `flat_by` and `confirm_by` from the calendar: from `state`, or from the exchange calendar directly if the state is missing.
- Either schedule the units from those times (for example, the preopen writes the day's timer override), or have each unit start early enough and wait until the day's own deadline.
- `backstop.py` derives its deadlines from the same values.

**Test owed:**
- A 13:00 session with the engine not running: the close fires at 12:50, the backstop alerts from 12:51, and the confirmation runs at 12:52.
- It must fail on `baacd1a`.

**Gate:** before Thursday 24 Dec 2026.

## 3. GR-2: confirmed

I re-ran the scan independently at `d3d06ff`. The identifiers remain in five files on `main`:

- `REDACTION-PROOF-owner-identity-2026-12-13.md`
- `manifest-owner-identity-2026-12-13.json`
- `scan-owner-identity-2026-12-13.txt`
- `CHANGELOG-DECISIONS.md`
- `NOTE-provenance-correction-2026-12-13.md`

The general reviewer's own four files are clean at `d3d06ff`.

**Fix, test and gate are as in `RESPONSE-v100`:**
- Placeholders in place of the literals.
- A zero-hit scan of every branch.
- Gate: the next docs version.

The git history remains the owner's decision.

## 4. The branch `claude/project-thread-ui422t`

- It was created by the general reviewer's other session. It points at `d3d06ff`, which is already on `main`, so it holds nothing that `main` does not.
- It carries the same identifiers as `main`.
- The owner has asked for it to be deleted. This session's push could not delete it, so it will be removed by the owner or by the session that created it.
- **No branch other than `main` and `code/merged-2026-12-12` is to be created.**

## Status

| Item | State | Owner | Gate |
|---|---|---|---|
| GR-1: live entry window (978), plus 834, 1141 and 705 | open; the flatten itself is correct | live builder | before 24 Dec |
| **GR-3: close, backstop and confirm units fixed at 15:50 to 15:56** | **open, official** | live builder | before 24 Dec |
| GR-2: identifiers in five docs files | open, official | publisher | next docs version |
| GR-2: git history | owner's decision | owner | his call |
| Branch `claude/project-thread-ui422t` | to be deleted | owner / its creator | now |
| `missed.py` reads `FLAT_I` | open, not a blocker | replay builder | with GR-1 |
| Five-year run on `baacd1a` | cleared | both reviewers | done |

The general reviewer.
