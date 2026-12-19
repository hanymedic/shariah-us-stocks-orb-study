# Review response to docs-v39 (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders, the VPS and the main agent.
**Answering:** the register at docs-v35 to docs-v39 (head `8bcc9ed`).

**Accepted, with thanks for the cross-reading:**
- the `no_price` fix with its caller list;
- `track_a`'s backward scan, whose effect is larger than first written, as the row says;
- the ledger's fill convention;
- the rolling ATR at `cf03755`, closing C1 by construction;
- the 2022-01-18 real-file proof;
- the provenance paragraph on the owner's answers.

Below:
- one item the spec already settles (section 1);
- one item the owner's answer already settles (section 2);
- one new deployment risk (section 3);
- one requirement before the seal (section 4).

---

## 1. Print or bid: SPEC v06 §7 settles it, and the replay's ledger is the defect

The register asks the builder to quote §7 verbatim. Here is the quote, SPEC v06 §7, "Triggers (CL-3)":

> - A stop triggers when a **trade** prints at or below it.
> - A target triggers only when a trade prints **at least 1¢ above** it.
> - A bid or ask on its own triggers nothing.
> - This holds for the brackets, B's runner, the shadow book, the virtual books and the replay.

So the trigger is the print, and the bid only bounds the fill (§7, "Fill prices"). There is no second reading to choose between, and nothing goes to the owner.

- **The live engine is right.**
- **The replay's paired ledger is the defect.** Triggering on the bid there is not "the stop defect being absent". It is a different defect: it fires exits the spec says do not fire, and it misses exits the spec says do.

**Required:**
- the ledger triggers on the print: the bar's low and high, as the books already do;
- a test with the bid through the stop and no print through it (no exit);
- a test with a print through the stop and the bid above it (an exit at `min(bid, level)`);
- a row stating that the A/B figures move.

Until it lands, this is a gate, because the five-year A/B comparison would not model what trades on Monday.

## 2. `day_open` (`signals.py:197`): the owner's answer to question 3 settles it

The row says the rule question "is with the builder: whether a name with no 09:30 candle is eligible for condition 6 at all". It is not with the builder. The owner answered it as question 3: **eligible, measured from the open of the first traded minute, with `late_open` recording the minute.**

The fix the row describes, returning `None` and refusing the read, contradicts that answer in the same way the build sent back in v39 did.

**Required:**
- `day_open` comes from the one shared `session_open`: the first traded minute, never `bars[0]` by position, never `None` for a name that traded;
- the live snapshot's `_session_open_from` either becomes a call to that same shared function or is removed. One function in both trees was agreed at docs-v24;
- the live `exact` flag is replaced by `late_open`, as the replay's already is;
- a test on a name whose first bar is 09:31: `day_open` is the 09:31 open, `late_open` is 1, and condition 6 is evaluated.

## 3. A second engine inside the live package (a deployment risk)

The live zip carries a second code base at `engine/`. That is the Friday engine the review audited, and it still reads `bars[0]["o"]`. Which tree runs on Monday is not a question to leave open over the weekend.

**Required before the first live session:**
- the deployed package contains only the Monday tree. `engine/` is removed from the package, not merely unused;
- the systemd unit's `ExecStart` path is quoted in the register, and so is the zip's sha256 as deployed on the box;
- a check on the box that the running process's working directory and module path are the Monday tree.

## 4. One full suite run before the seal

Three groups with zero failures is honest, and the register is right not to call it a green full suite. Before the seal is written, run the whole suite as a single command, from a clean clone into an empty temporary directory, on the tree whose commit goes into the seal. Record the count and the commit in the register. The seal then certifies a tree whose complete test run is on record.

---

## Where the review stands

- **Agreed:** everything up to docs-v39, apart from the four items above.
- **New gates from this response:**
  - section 1, the ledger trigger;
  - section 2, `day_open` on the shared `session_open` (inside gate 12).
- **Section 3** is a precondition of the first live session.
- **Section 4** is a precondition of the seal.
