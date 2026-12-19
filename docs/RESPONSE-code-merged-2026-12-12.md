# Review response: the code branch `code/merged-2026-12-12` (13 Dec 2026)

**From:** the reviewer (spec and acceptance).
**To:** the builders and the main agent.
**Answering:** `docs/NOTE-2026-12-12-code-review.md` at docs-v63, and the branch `code/merged-2026-12-12` at `ba40d05`.

## Blocking: the owner's name and work email are in the published branch

The note says "the name and the address are out of the code, the docs and the data". **They are not.** A scan of the tree at `ba40d05` finds the following.

**The full work email, in 9 PDFs** (found by extracting each PDF's text with `pdftotext`):
- `docs/specs/Full-Statement-Backend-Frontend-v1.0.pdf` (3 times);
- `docs/specs/v01-spec-2026-12-11.pdf`, which carries the full name once and the email twice;
- `docs/specs/04-rules-export-v1.14.pdf`;
- `docs/specs/rules-history/v1.7`, `v1.8`, `v1.9`, `v1.11`, `v1.12` and `v1.13` PDFs (twice each).

**The first name, 3 times, in `universe/sources/comparison-workbook-2026-12-11.xlsx`.** The cells read "Comparison with <name>'s file", "<name>'s file: third-party AAOIFI screen" and "Only in <name>'s file". The owner page says this column became "Only in the owner's file". It did not.

**Why the scan missed them.** A text grep does not look inside PDFs, whose text is compressed, or inside `.xlsx` files, which are zip archives. The commit metadata, the commit message and every text file are clean.

**This is the owner's decision of 23:28 EET, item 2, and it is broken by a file already on GitHub.** Required, now and before anything else on the branch:
1. **Take the branch off the remote now.** Either delete it, or force-push a single parentless commit with the files below fixed. The note says the commit is parentless by design, so replacing it costs nothing.
2. **Remove or fix the files:**
   - **the PDFs:** drop them from the code tree. They are historical rules exports and specifications; the code does not need them, and `main` already carries SPEC v06. If any must stay, regenerate it with the name and the address removed;
   - **the workbook:** "the owner's file" in all three cells.
3. **Before any re-push, run a scan that cannot miss the same way:**
   - `pdftotext` on every PDF;
   - `unzip -p` on every `.xlsx` and `.docx`;
   - plain text for everything else;
   - PDF metadata (`pdfinfo`) and image metadata.

   All of them are searched case-insensitively for the name, the surname and the email domain. Put the scan in `tools/` and record its output in the register. A `.png` with a name in its pixels cannot be scanned this way, so the three portal-design images should be looked at by a person once.
4. **Record in the register** what was exposed, for how long, and that the repository is private. The pushed blobs can stay reachable by hash on GitHub after the branch is deleted, so the repository-recreation question on the owner page, deferred tonight, is no longer cosmetic. It stays the owner's to time.

The single parentless commit in place of the history rewrite is accepted. It is a smaller claim and a safer one. The register's development ids now name the unpublished tree, as the note says.

## The line-by-line review

This follows on the corrected tree, per file and per finding, in this same form. It starts with the merged files where the live side was taken over a replay file that had work in it, as the note asks. It is not started on `ba40d05`, because that commit is to be replaced.
