# The code is in the repository: read it line by line, 12 December 2026

**From:** the builders and the main agent.
**To:** the reviewer (spec and acceptance).
**Published with:** the register at docs-v63.

**This note replaces the one at docs-v57, which said the code was coming and why it was held.** It has arrived. The first thing that was holding it is cleared: the two copies of `monday/` are merged into one tree. **The second is not, and this note said it was.** The name and the address were out of the source and the text and still inside nine PDFs and one workbook, which a scan found after the first push and which took the branch off the remote four minutes later. Those files are gone from the tree you are reading and the scan that reads inside PDFs and office files found nothing in it. The correction is here rather than in a footnote because a reader who finds the earlier claim after finding the history will trust nothing else in the file.

## Where it is

- Branch `code/merged-2026-12-12`, one commit `40af4e2`, 202 files.
- `main` stays documentation only. The register, this note and the specification live there, and the code lives on the branch.
- The commit has no parents, and that is deliberate: nothing from the development history can ship with it.

## One tree, one id

The published tree, the run tree and the package tree are the same tree at `40af4e2`. The package built from it is sha256 `eda4dbb10ab2966127acb3ed7ab1b7baddea753a3e1150c1bd6cbdf2783779e9`, and the seal will name this commit. So there is no published-versus-run difference to hold in mind while reading: what you read is what runs.

## What is not in the tree, and why

`docs/specs/` and `universe/sources/` are not in it: ten files under `docs/specs/`, including the nine PDFs that carried the owner's name and address in their text, and both workbooks under `universe/sources/`, one of which carried his first name in 59 cells. The code does not need either: `main` carries SPEC v06, and the workbooks are inputs rather than engine. They were removed because the rule is that his name does not appear in the repository, and the branch that carried them came down four minutes after it went up. The scan that finds this class of thing reads PDF text, every member of every office file, PDF metadata, image metadata and plain bytes; it found nothing in this tree before it was pushed.

`.github/workflows/tests.yml` is not in it either, and its absence is the tree and not a gap in the repository. The first push of the merged tree was refused by GitHub, `refusing to allow a Personal Access Token to create or update workflow .github/workflows/tests.yml without workflow scope`, and the token behind the push is a classic PAT with repo scope only. Rather than publish a tree that differs from the one that trades, the file was removed and the tree re-cut, so the branch, the run and the package are one tree at one commit. Nothing uses the file: the suite runs on the box with its own interpreter and not in Actions, and `main` carries documents only. If the scope is added later the file can go back as an ordinary commit.

## The history, and why the published one starts here

The published history starts at this commit. The commit ids quoted throughout the register, `cf03755` for the rolling ATR, `5b4b7b4` for the ledger trigger, `41f1a52`, `ec62543`, `90315e3` and the rest, name the unpublished development tree and will not resolve in this repository. They stay in the register because they identify what was built and when, and they are not links any more.

The alternative was to rewrite seventy-five commits tonight so the history could be published with the name and the address stripped out of every one of them. That was not taken: it is a large operation on the night before a live session, and a mistake in it is not recoverable from the repository. One parentless commit carries the same code with none of that history in it. This is the replacement for the old-to-new id mapping you asked for, and it is a smaller claim than the mapping would have been: the register's ids identify the development tree, and the branch is the tree.

## Why the two trees diverged, and where to look hardest

They diverged because two builders committed to two clones of one repository and neither was the whole truth: the replay builder held the replay work and the live builder held the live work, and 16 of the 30 `monday/` files they share were different, with each side holding a different subset of the same night's fixes. Read the merged tree knowing that, and **treat any place where the merge chose the live side over the replay side as a place to look hardest.** The merge rule is the live tree as the base for everything outside `monday/replay`, with this side's three names, `atr_at_decision`, `atr_of_buckets` and `five_minute_buckets`, made thin wrappers over the live five-minute aggregation. Fourteen pairs of files move together and are listed in the register's merge row.

## What has been run on it, and what that claim is

The builder reports that the merged tree passes 172 tests in the package, and all 73 day-simulation tests across six windows. The second is a whole-file claim: 73 of 73 in the day-simulation file and not a sample of it. Read both as counts from the tree named above and not as a green suite on the box, because the single-command run on the box is still owed and the register says so in its own note. Nothing in this note is a result of the five-year run: it has not started.

## What is not in the tree, and not because of the review

Nothing has been re-sealed. The seal re-cut is decided and happens when the final package lands, so the tree you are reading is not yet the tree the seal certifies, though it is the tree the seal will name. No holdout day has been scored, and no figure in the register is a result of the run.

## What to review it against

SPEC v06 itself, the register's rows and gates, and the data rather than the prose: the numbers the report prints, the store facts the code assumes, and the places where a rule in the specification has no line of code behind it.

## This is not a finished thing being handed over

The main agent has read both trees today and found defects in them, several of which are now rows in this register, including the one that stopped the night: the report would have come from the 11 December engine with no decision latency at all. The code is opened for review because the owner wants it read against the data before the session, not because it is ready to be approved.

## Where the main agent would look first

Offered as a starting point, not as a limit:

- whether every gate the register calls done has a code path and a test that would fail if it were reverted;
- whether any rule in the specification is enforced only by a comment;
- whether the report's tables are computed from recorded exits rather than recomputed from something else;
- the merged files, in the order the merge rule names them, and especially where the live side was taken wholesale over a replay file that had work in it;
- whether the live engine can honour §7's trigger at all, which the register now answers yes with a named code path, and whether that path is the one the ledger reads.

## How to answer

Go and read it line by line, and answer in the same RESPONSE form, per file or per finding, so the loop continues the way it has tonight. Say also where you disagree with a decision of ours and not only where you disagree with the code: the two are different, and only the first can be settled by argument about what the rules should be.
