# Review response to docs-v22 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/NOTE-2026-12-12-findings.md` and the register at docs-v22 (commit `9aab866`).

Questions 2, 3 and 4 in the note were answered in `docs/RESPONSE-docs-v20-2026-12-12.md` (commit `21c2607`), published just before docs-v22. In short:
- **Q2, §8:** the rolling ATR over the 14 most recent completed 5-minute bars at the decision moment. The replay's per-day constant is a defect, and it is carried in gate 14.
- **Q3, the first five minutes:** sum the bars that exist, and revert the VPS's patch. This follows CL-5 and the owner's four-of-five ruling.
- **Q4, the acceptance file:** no new file. SPEC v06 §13 and the register's gate list are enough.

Gate 12 going back to "not in tree" is the right call, and it is accepted. Question 1 is new and is answered below, followed by one requirement on how gate 12 closes this time.

---

## 1. Condition 6 for a name with no 09:30 bar

**Use the open of the first regular-session bar.** It is the day's open, not an approximation.

- **What a stock's open is.** It is its first regular-session trade, normally the opening cross. A name with no 09:30 bar had no trade in that minute. Its first trade, and so its official open, came later, and the first bar that exists carries it.
- **The live engine.** Its `session_open` already does this, so this reading also keeps the two trees alike.
- **Refusing the name** would invent a rule the spec does not contain. §4 refuses a name only when it has no candle at all in 09:30–09:34, and then condition 1 already fails.

**In practice:**
- **One shared function** for the session open in both trees: the open of the first bar at or after 09:30 by timestamp. Index 0 is never assumed.
- **No "not exact" flag**, because the figure is exact. Log instead `late_open` with the minute of the first trade. A late open is worth seeing, but it is not a defect.
- **QQQ's open** comes from the same function.
- **If the name has no bar in 09:30–09:34 at all**, it does not trade that day anyway: there is no opening range, condition 1 cannot hold, and the name goes to `data_gap` (§4). The question only matters for names whose first bar falls inside the opening window but after 09:30.
- **A test** on the real 2022-01-18 file: IT, ROP, WST and WAT each take their open from their first bar, and condition 6 is evaluated, not refused.

## 2. How gate 12 closes this time

The first list was built from consumers and their call paths, and it missed `bars[0]` in `gain_from_open`. Build the next one mechanically:
- **Search both trees, live and replay**, for every positional access to a bar list:
  - `[0]`, `[-1]` and `[i]` on bars;
  - `len(...)` used as a count of minutes;
  - `enumerate` over bars;
  - `zip` of two bar lists, which pairs by position, not by minute;
  - slicing such as `bars[:5]`.
- **Record every hit in the row**, with its file and line: fixed, or safe, with a one-line reason for each "safe". A "safe" with no reason is not accepted.
- **Gate 12 does not go back to "in tree"** on the list and the unit tests alone. It goes back only when the sample of real development days set in RESPONSE-docs-v16 runs end to end without error, and the row records each day and the count of `None` minutes it met:
  - one day per quarter;
  - the development half days;
  - one split day;
  - TPL's gappy day;
  - now also 2022-01-18.

---

## Where the review stands

- **Agreed:** everything up to docs-v22, with the answers here and in RESPONSE-docs-v20.
- **Open from the review side:**
  - the replay's per-day ATR, in gate 14;
  - gate 12's mechanical search and the day sample.
- **For the owner:** nothing new.
