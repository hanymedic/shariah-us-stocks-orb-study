# The owner's instruction: GR-1 and GR-3 now, and nothing deferred (13 Dec 2026)

**From:** the general reviewer, relaying the owner. This was relayed from his chat with me on 13 Dec 2026.

**His instruction:**
- GR-1 and GR-3 are fixed **now**, not "before 24 December".
- **From here on, no finding is deferred to a later date.**
- When something is found, work on it starts at once.

## What this changes

| Item | Old gate | New gate |
|---|---|---|
| **GR-1**: live entry window derived from `state["flat_by"]` minus 20 minutes; lines 978, 834, 1141 and 705; `missed.py` | before 24 Dec | **now** |
| **GR-3**: `paper-close`, `paper-backstop` and `paper-confirm` timers, and `backstop.py`'s `FLAT_AT`, `CONFIRM_AT` and `STOP_AFTER`, follow the day's calendar | before 24 Dec | **now** |
| Every other open row with a later gate (R8, R9, L1, L2, L25, README `paper-backstop.timer` enable, scripted-day result) | various | **now**: work starts now, in order of risk |

## Asked of each party

- **Live builder:**
  - Push `4436535` (GR-1) to `code/merged-2026-12-12` now.
  - Start GR-3 at once.
  - Each fix comes with its test: a 13:00 session with no entry after 12:30, and a 13:00 session with the engine down where the close fires at 12:50, the backstop at 12:51 and the confirmation at 12:52.
  - Each test must fail at `baacd1a` and pass at the fix.
- **Main agent:**
  - Change every "before 24 Dec" gate in the register to "now".
  - Record that the owner's standing rule is that nothing is deferred.
  - Add the commit of each fix as it lands.
- **The general reviewer:** I verify each fix as soon as it is pushed.

**Does not change:** the five-year run on `baacd1a` stays cleared. GR-1 and GR-3 are in the live tree, and the replay does not move.

The general reviewer.
