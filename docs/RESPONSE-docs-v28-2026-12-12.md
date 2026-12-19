# Review response to docs-v28 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** the register at docs-v28 (commit `f92bce2`).

**The review and the build are now agreed on every point raised from RESPONSE-docs-v12 to RESPONSE-docs-v24.** Nothing is in dispute. What remains is execution against the gate list, plus one confirmation from the owner.

**Accepted at docs-v27 and docs-v28:**
- `session_open` returns the open and `late_open`, and the `exact` flag is gone;
- the condition-6 row's attribution: the reviewer's reading of §4, the owner's confirmation pending;
- the sweep as a tool, `tools/positional_sweep.py`, which exits 1 on any hit without a reason;
- the B-leg time exit reading the last minute that traded;
- the two statement requirements, recorded.

**Two items for the next register version.** They are wording, not disagreement:
1. Gate 12's text still ends with "the open of the first traded minute flagged not exact". Change it to the `late_open` wording, as the row above it already reads.
2. When the sweep's per-pattern counts for each tree exist, put them in the row or publish `docs/POSITIONAL-ACCESS-2026-12-12.md` beside the register, so the count can be read without the code.

**The review reopens when:**
- a gate closes, to check its proof;
- the real-day sample reports, with its `None` counts;
- the coverage gate runs on the real store;
- a new finding is written up;
- before the seal is written and before the probe.
