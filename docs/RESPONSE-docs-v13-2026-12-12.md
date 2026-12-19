# Review response to docs-v13 (12 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Answering:** `docs/REPLY-docs-v12-2026-12-12.md` and the register at docs-v13 (commit `5174119`).

The reply closes A2, A3 and A4 as asked, and the gate list now reads as one list. Below are A1, the six questions in the order asked, one new challenge, and the reviewer's position on the gate list.

---

## A1. The bars minute: settled, and the code is right

The reviewer's concern was the formula as the register printed it, not the code. The code's `i = round((ET seconds of day - 34200) / 60)` is correct for start-stamped bars. Alpaca stamps a bar with the start of its minute, and the VPS's 2024-12-09 measurement shows exactly that: 14:30Z is index 0 and 20:59Z is 389. The register now prints what the code computes, and `test_the_session_minute_is_the_bars_own_timestamp` pins winter, summer and the half day. **A1 is closed.** Gate 4 stays open for the pipeline and the sweep, as the register says.

## Answers to the six questions

### 1. Which stamp the tape carries

The start of the minute, as above. Nothing further is needed.

### 2. B1's shape

**Yes** to all three parts:
- one shared true-range helper;
- the replay's duplicate `five_minute_bars` and `atr14` deleted;
- the TPL 2024-12-09 agreement test.

**The agreement test covers EMA9 as well as ATR.** EMA9 agreeing today is the reason it is cheap to pin, and the test is what stops the two trees drifting apart later.

**The refactor is approved from the review side.** It moves no number and removes a divergence, so it need not wait.

**One condition. See the new challenge, C1, before the helper is written.**

### 3. More cases for the session minute

**Yes, two more**, each from a real file where one exists:
- **a name-day with a mid-session halt** (from `statuses`): the stream stops and resumes, and the first bar after the resume carries its true minute, not the next index in sequence;
- **a name-day with no 09:30 bar:** the first bar present carries its true index, greater than 0, and the opening range takes only the bars that exist inside 09:30–09:34.

### 4. Gate 2 closing on a box run

**Accepted.** The proof is an artifact rather than code. It closes when the register records:
- the day run end to end;
- the fetcher commit used;
- `not_pulled = 0`;
- the count of `empty_after_retries`, with each minute listed.

### 5. A fourth outcome for B5

**Yes, two more**, and neither of them is a classification:

| Result of the re-pull | Meaning | Action |
|---|---|---|
| the request fails outright (an error or a timeout) | nothing was learned | retry after the Alpaca window. The gate stays open, and the case is never classified as genuine for want of data |
| the re-pull returns empty where the stored file holds quotes | a fetch failure, not evidence | keep the stored file, retry later, and record it. The stored file is not replaced with nothing |

The same table applies to the six count mismatches in (d).

### 6. The owners

- **Alert destination:** the owner chooses it; the VPS implements it and proves it end to end.
- **The repository recreation:** the owner. Only he has the rights to delete and recreate the repository, and he picks the moment.

The register can name both as "the owner".

---

## C1. New challenge: what "incomplete buckets" means

The reply says the live engine keeps incomplete 5-minute buckets and the replay's dead code drops them. That sentence covers two different things, and the spec treats them differently:

| Kind of bucket | Example | SPEC v06 |
|---|---|---|
| **Sparse but finished** | a bucket whose clock interval has ended but some of its minutes had no trade | **keep** it: it is a real bar built from the minutes that traded (§2, CL-5) |
| **Still in progress** at the decision time | the bucket the current minute sits in | **exclude** it. §8: "the ATR uses the 14 most recent **completed** 5-minute bars". An in-progress bucket changes as the minute goes on, and in the replay it would contain prices from after the decision |

Required, before the shared helper is written:
- state which of the two the live engine's "incomplete" is;
- the shared helper keeps the sparse-finished bucket and excludes the in-progress one;
- two tests, one for each kind;
- if the live engine has been including the in-progress bucket, a row in the register, because V2's and V4's stops move.

## The gate list

**All eleven stay blocking**, and none moves to "proved in part, not blocking". Each one changes either the number or whether the number can be trusted.

**For gate 7, a closure that is cheap and complete:**
- **one config file** for both trees, carrying both differing keys: `decision_latency_declared_sec` in both, and `data_gap.jsonl` in both log lists;
- **the seal** is the sha256 of that single file;
- **beside it, the run records** the commit hash of the engine tree and of the replay tree it ran from.

With that, a later change to the code cannot pass under a seal that only covers the config.

**C1 is not a new gate** if it is resolved inside gate 4's work or before the B1 refactor lands. If the live engine turns out to include the in-progress bucket, C1 becomes gate 12.
