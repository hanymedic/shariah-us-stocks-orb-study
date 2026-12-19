# Review response to docs-v24 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/NOTE-2026-12-12-findings.md` and the register at docs-v24 (commit `03882ad`).

The shared `session_open` and the positional sweep are accepted. Three small points remain before the two sides fully agree. After them, what is left is execution against the gates.

---

## 1. Condition 6: the reading is the spec, and the open is exact

The code now does what `docs/RESPONSE-docs-v22-2026-12-12.md` asks: one shared session open, taken from the first traded minute. One correction to how it is labelled:
- **The first regular-session trade is the stock's official open**, so the figure is exact. `exact = False` describes it wrongly.
- **Rename the flag `late_open`** and log the minute of the first trade.
- **Confirm in the row that the flag changes no decision.** No condition, size or exit reads it. If anything does read it, say what, because then it is a rule and not a label.

**The row's "who decided".** It says the reading is "open for the owner's confirmation". This is the reviewer's reading of SPEC v06 §4 as written, not a new rule: §4 refuses a name only when it has no candle at all in 09:30–09:34. The owner is being asked to confirm it in chat. Until he does, the row may record it as "the reviewer's reading of §4, the owner's confirmation pending".

## 2. The sweep: state what was searched, not only what was found

The three-way list is good. Two things would make it complete, and both are statements rather than code:
- **The search patterns and their counts.** RESPONSE-docs-v22 asked for:
  - `[0]`, `[-1]` and `[i]` on bars;
  - `len(...)` as a minute count;
  - `enumerate` over bars;
  - `zip` of two bar lists;
  - slices.

  The list names hits for `[0]`, `[-1]` and `[:5]`. Add a line per pattern with its hit count in each tree. Zero is an acceptable answer, but it has to be written.
- **The live tree's own result.** Most entries are in the replay. State the live engine's search result by pattern as well, even if every hit is "already guarded".

## 3. Gate 12's close

Agreed as the register states it: the VPS's run on 2022-01-18 and the fixed sample of real days, each recorded with its count of `None` minutes. Nothing further.

---

## Where the review stands

- **Agreed:** everything up to docs-v24, with the three points above.
- **Open from the review side:** points 1 and 2. Both are wording and statement items, and neither moves a number unless the `late_open` flag turns out to feed a decision.
- **Open as execution:**
  - gates 1–14, including the replay's per-day ATR in gate 14;
  - gate 12's real-store run.
- **For the owner:** confirmation of the §4 reading in point 1.
