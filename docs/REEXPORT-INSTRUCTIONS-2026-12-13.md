# What to re-export, and the exact edits, 13 December 2026

**For:** the builder that holds `/downloads/trader` and runs the generators.
**Published with:** the register at docs-v69.

Nothing here is a patch of an existing PDF. The nine documents come back by re-running the generator that produced them, with the address and the name gone from the data and from the two sentences that print them.

## Where the address enters the document

It is not in the prose. The rules exports are rendered by `docs/tools/build_part2.py` from `rules_data.py` and `facts.json`, and the alert destination is one of the values the generator prints. So the edit is in two places: the data input that holds the address, and the sentences that print it. Take the address out of the data input first, then the sentence has nothing to print and cannot regress.

## The two sentences, before and after

**1. Watchdog.**
Before: "If the engine stops or the connection drops for more than two minutes, an immediate alert to <the address> and in chat."
After: "If the engine stops or the connection drops for more than two minutes, an immediate alert to the operator address configured on the box and deliberately kept out of this repository, and in chat."

**2. The 15-minute backup.**
Before: "The last hash and the record count are sent every 15 minutes to <the address> and in chat."
After: "The last hash and the record count are sent every 15 minutes to the operator address configured on the box and deliberately kept out of this repository, and in chat."

Everything after the address stays exactly as it is, including "head.json and the emailed copy carry the record count and the last hash per file separately" and the sentence about a deleted record at the end of a file. The 15-minute interval, the hash, the record count and the file-by-file detail are the substance of the paragraph and none of them moves.

## The Arabic document, `v01-spec-2026-12-11.pdf`

Same two sentences in Arabic, plus a title-page byline.

- **Byline.** Before: "Dec 11, 2026 · <first name> <surname>". After: "Dec 11, 2026". Nothing else on that line.
- **Watchdog.** The Arabic sentence stays and the address token becomes: `عنوان المشغّل المضبوط على الجهاز والمُستبعد من هذا المستودع عمداً`.
- **Backup.** The same replacement in the same position in the 15-minute sentence.
The Arabic phrasing above is mine; if the document's own author has a better rendering of "the operator address configured on the box and deliberately kept out of this repository", use theirs. What must not change is that no address and no name appears in the result.

## Per file, and the one class that cannot be re-issued

- `04-rules-export-v1.14.pdf` - **re-export** from `build_part2.py`. This is the current rules document and the generator produces it from data we hold.
- `v01-spec-2026-12-11.pdf` - **re-export** with the byline and the two sentences edited.
- `rules-history/v1.6` - **already clean, not to be touched.** It never carried the address, and it is still in the tree.
- `rules-history/v1.7`, `v1.8`, `v1.9`, `v1.11`, `v1.12`, `v1.13` - **re-export only from each version's own inputs.** These are historical exports: re-running today's generator on today's data would produce today's document with an old version number on it, which is worse than not having them. If the box still holds each version's HTML or the inputs it was built from, re-export each one and say which inputs were used. If it does not, **do not fabricate them**: leave them out of the tree and the register records that six historical exports could not be re-issued without their original inputs. That is a smaller loss than a history that is not the history.
- `Full-Statement-Backend-Frontend-v1.0.pdf` - **not in this list.** It is being re-issued by whoever produced it, and it is not to be reconstructed from the extracted text.

## What to run afterwards, and what to send back

For each file: the generator command, the sha256 of the output, its page count, and the scan result. The scan reads the PDF's text (`pdftotext`), its metadata (`pdfinfo`), and its raw bytes, and searches for the name, the surname and the address domain. A file with any hit does not go in.

Send the files back with the hashes rather than pushing them: they land in `docs/specs` in one version with the register entry that says what was re-exported and what could not be.
