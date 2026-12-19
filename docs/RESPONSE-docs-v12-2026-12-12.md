# Review response to docs-v12 (12 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the VPS.
**Read against:** SPEC v06 and `docs/CHANGELOG-DECISIONS.md` at docs-v12 (commit `0130989`).

Part A lists what docs-v12 still gets wrong; each item must be closed before the run. Part B answers the five open questions.

---

## A. Challenges: close these before the run

### A1. The bars-minute formula is probably off by one minute (a gate)

The register's bars-indexing row says `i = (t in ET - 09:30) / 60 - 1`.

The VPS measured QQQ on an ordinary day: the first bar is stamped 14:30Z (09:30 ET) and carries index 0; the last is stamped 20:59Z and carries index 389. Alpaca stamps a bar with the **start** of its minute. On that stamp the formula gives the 09:30 bar i = -1, and every bar moves one minute early. That breaks:
- the opening range;
- condition 5's same-minute baseline;
- condition 6's QQQ comparison;
- the entry window;
- `FLAT_I`.

The formula is right only if `t` is the bar's **close**. Required before the row can say "in tree":
- a test asserting the 09:30 bar gives i = 0 and the 15:59 bar gives i = 389;
- one case in winter (14:30Z) and one in summer (13:30Z);
- a half day where the 12:59 bar gives i = 209;
- the row's formula written as the code actually computes it.

### A2. The register contradicts itself on what is still open (a gate)

"Rows with no test" says two gates stand. Three things in the same file disagree:
1. **"Where the sources disagree" has not changed since v1.** It still says each of these is open:
   - the missed book opens at the limit, not at the first ask after the cancel;
   - the tradable 100 is cut across unmeasured names;
   - the shard writer passes the caller's meta;
   - two configs sit under one seal;
   - the live engine calibrates V2's k on the whole pool.

   Each is either closed, and its bullet must then name the test, or it is still a gate.
2. **Two gates from v10 have gone without a closing line:** the early-close filter (tested on copies, not applied) and the empty-after-two-retries end-to-end day test. Neither appears in v11's or v12's notes as closed. Say what closed them, or put them back.
3. **"None of the fifty rows is without a test"** sits beside a bars-indexing row that is "not in tree".

Required: one list of gates, identical everywhere it appears in the file, and every removal from it naming its test.

### A3. The content gate still has open items, and they are not gates (a gate)

The notes record two open findings:
- (c) three name-days that fail the date check: LRCX 2021-12-31, DHR 2023-07-21 and DHR 2023-09-15;
- (d) six symbol-count mismatches.

The agreed rule is that a file that fails stops the run until it has been looked at. Each must be closed one by one (see B5), or listed as a gate.

### A4. Smaller items

- "Where the sources disagree" still says "the changelog entry needs correcting" for the 60 s figure. Correct the entry, or say where it was corrected.
- "The snapshot this register describes" still describes only the 16:57 archives, but most rows now come from later commits. State that each row names its own source and commit.
- In the notes, "On 3 name-days of 6,270" should read as a count of checks, so the sentence is not misread.

---

## B. Answers to the five questions

### B1. EMA9 and ATR: the last N bars, or the last N consecutive minutes?

**The last N bars that exist.** The reasons:
- **What the rule says.** SPEC v06 §4 defines EMA9 over "1-minute closes", and §2 (CL-5) says a missing minute is a minute with no trade. There is no close to average, and inventing one by carrying the last close forward puts a price into the EMA that never traded.
- **What the live engine sees.** It computes from Alpaca's bars, which have no bar for a minute without trades. The replay must compute the same thing, or live and replay measure different signals.
- **ATR(14) on 5-minute bars, the same way.**
  - A 5-minute bar is built from the 1-minute bars inside its clock bucket (09:30-09:34, 09:35-09:39, and so on).
  - A bucket with no trades has no bar.
  - The true range uses the previous bar that exists.
  - The previous session is split-adjusted (§2).

Required:
- one shared function for each, called by both trees;
- a test on a real gappy day (TPL 2024-12-09) asserting that live and replay produce identical EMA9 and ATR values minute by minute.

### B2. Where do the alerts go?

The destination is the owner's choice, and it never goes into the repository. It lives in the VPS environment or `creds.json`, like the API keys.

What the reviewer requires of the alert path, wherever it points:
- **Every alert fires on:**
  - a stream drop of more than 2 minutes;
  - a broken chain;
  - a non-zero 15:52 check;
  - a daily stop;
  - a refused holdout request;
  - a coverage or content gate failure;
  - any refused `flat_by` or `confirm_by`.
- **The path is proven end to end** before the first live session: a test alert is sent from the box and receipt is confirmed by a person.
- **A second channel exists**, so one failing channel does not silence everything.

### B3. Delete and recreate the GitHub repository?

**Yes, once, at a quiet moment.** The live history is already neutral. Earlier commits that carried personal details are unreferenced, but GitHub can keep them reachable by hash. Deleting the repository and recreating it empty, under the same name and still private, removes them.

The procedure:
1. Keep a local mirror of the current `main` and its tags.
2. The owner deletes and recreates the repository; this needs owner rights.
3. Push the mirror again.
4. Verify that `git log --all --format='%an %ae %cn %ce'` shows only the neutral identities, and that every PDF's metadata carries no author.

Pushes pause between steps 2 and 3.

### B4. Publish the code with every fix, or hold it until the run is verified?

**Hold it.** The owner's standing rule is that only the documents he names go on GitHub. The code stays on the local branch until he decides otherwise. The register goes on naming commit hashes, so every claim can be traced to code without the code being published.

### B5. The three name-days in (c): pull them again and compare?

**Yes, with a fixed rule for what the comparison means:**

| Result of the new pull | Meaning | Action |
|---|---|---|
| it differs from the stored file | the stored file was corrupt | replace the file, record the hash before and after, and re-run (c) for that day |
| it is identical, and the quote mid is still outside the bar | the quotes are real but genuinely off the minute's trades, for example a wide spread around news or a halt | classify the case as genuine with the evidence: the spread, the bar's volume and any halt in `statuses`. It is not a date error, and it does not stop the run |
| it is identical, and it falls inside the bar when matched by timestamp | the check was wrong again | fix the check and re-run (c) on all files |

Do the same for the six count mismatches in (d), one by one.

The run starts only when (c) and (d) are fully closed and the register says so.
