# The identity redaction, verified: twelve specification PDFs, hashes and scan surfaces

**13 December 2026.** This document is the proof that the owner's identity is out of the specification documents, written so that it can sit in the repository. **It carries no before-and-after text**, because a proof that quotes the strings it removed would put them back into the tree. A reader who wants to know what changed can hash the file and compare it with the table.

## The instruction

The owner's own messages, at 02:03:53 EET on 13 December: his name, his email, the company's domain and the company's AI assistant are to be out of the files, and anything else that identifies him or the company.

## The method, and why it was a redaction and not a re-export

Every one of these documents came out of an engine that is gone. **A re-export would have stamped today's date on an old version number**, which is a false document, not a clean one. So each file was edited in place: the glyph run that carried the identifier was rewritten inside the page's own content stream, in the page's own embedded font, at the page's own size, and the run's total advance was held to the same value. Nothing else in the file was written.

**That is why every other page is byte-identical rather than merely looking the same.** A re-render, a font re-subset or a metadata rewrite would all change bytes outside the run, and the pixel and byte comparisons below would show it.

## Per file

Hashes are sha256 of the whole file. The pixel counts and the changed regions were measured when the redaction was made, by rendering the page before and after and diffing the two; every page not listed is byte-identical, which was checked page by page rather than assumed.

| file | pages | page changed | original sha256 | new sha256 | pixels changed | changed region (pt) |
|---|---|---|---|---|---|---|
| `docs/specs/04-rules-export-v1.14.pdf` | 14 | 8 | `38ff402d2222305425c66b63dc50c902289d12620c38a576b95ddc608ac56d65` | `2dd81cf46a0de7ad5ef5aee1f43a6490b6c3d56d876cadca45d8cf22f58e9676` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/04-rules-export-v1.18.pdf` | 16 | 8 | `cf8388a8ecb91196b0c7973b1baa9aae2ba802ad6398a308cf8f93440c7fa0f3` | `2b93622092dbff8626436a78c149efbbce85c617d3ea27926733ca04e0250d8c` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/04-rules-export-v1.20.pdf` | 18 | 9 | `26c805ee8253c2fbc1418ba56094473079bd3ed365248ccc9593621c59066e60` | `a13be76ad494edb511725bf937d3f6f8b373e0f510aacbca9685e17426a58075` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/Full-Statement-Backend-Frontend-v1.3.pdf` | 24 | 18 | `d8a0ece25aaa34318bcefd6442f2cc103be474e8c593c2505341c2f63d03a8e2` | `f493e002b327ee6c3517f430031a02c677b206ad00814d92022bef8e2b57f50d` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/SPEC-v06-2026-12-12.pdf` | 17 | none | `420f6c4eb7bbb709b7952852a120537817fc07471d311d9caa4a3f5c8048c5a1` | unchanged | 0 | none |
| `docs/specs/rules-history/v1.11-b45fe8ce.pdf` | 14 | 8 | `b88092773864d394b5d8dae2e1399738f650b894b3f4c2371b06c080dcf07076` | `28eefe17d069569af2b3c161816680454d2626feb68400db3223c67f2f15f052` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `docs/specs/rules-history/v1.12-ed9da124.pdf` | 14 | 8 | `9eed2caeb2375c346ec02e7adf5d9a8a8663aa353f4f898ebb289686b269dbbd` | `681ed4e88f50e5ea2a9f2ba35886382b886dff26172ee2736ee30dc693f13165` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/rules-history/v1.13-27163d55.pdf` | 14 | 8 | `61512a8ee5af6f0255cffce5cd73dc309a5477a932fbc9fa9fe3d68557491ba6` | `3684a67e057c1284c55c37a42289a5c7b00721d41f9149475cc0326518cfeb37` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `docs/specs/rules-history/v1.7-317a9608.pdf` | 13 | 8 | `1d09bc784426fd66ae913291acce3d401e307c69476f0685af046b54b090d05e` | `43a0492fb5ced745d093b140b45e52cf1cefa9eb81f41365df92bf1d8ed9812f` | 4553 | [168.0, 362.4, 470.88, 368.64] |
| `docs/specs/rules-history/v1.8-f848c2d8.pdf` | 13 | 8 | `60b282d1c7894e6fda005f36a3ef821199fa0a703aa32c2b2e0d26befdf82eb6` | `0b734b1c761273900faddadeed1ffb6e43f08652c6b1a5796653b65927659b07` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `docs/specs/rules-history/v1.9-c04530a5.pdf` | 13 | 8 | `2c995a02dd8b6d6b5668e98023e6aa810527e33d48d47e22859935d071b95368` | `2255b53d6e68267732428efa710cf6ed9a13861a8cbf8695a2cb96f4a5ba7a71` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `docs/specs/v01-spec-2026-12-11.pdf` | 8 | 1 | `c30a43d5b76c04d3e515ed9fba4eed250f4ad51b97fcd972aab8a08de11bc4f6` | `f38a2a53b45243b11aa68470f6b0d61f6f4851ca1cb91f9d96985b5fef149fd7` | 3779 | [105.12, 549.12, 261.12, 564.0] |

`SPEC-v06-2026-12-12.pdf` carries none of the identifiers and was not edited. It is listed so the set is twelve and not eleven.

**The files in the tree are the ones in the right-hand column**, checked by hashing them out of `main` rather than by trusting this table.

## The scan, five surfaces, no exceptions

Run over all twelve files at `main`, with five terms: the two in the scanning tool's term file, the company domain, the assistant's name and the owner's name.

| surface | method | hits |
|---|---|---|
| extracted text | `pdftotext` on every file, every page | 0 |
| PDF metadata | `pdfinfo` on every file | 0 |
| raw bytes | `grep -a` over each whole file | 0 |
| compressed streams | every Flate stream decompressed and searched: 755 streams across the twelve | 0 |
| images | `/Subtype /Image` counted per file: **no images in any of the twelve** | not applicable |

**The image surface is the reason this is not a text grep.** A name rasterised into a picture would be invisible to all four other surfaces, and there are no pictures in these documents to rasterise one into. The compressed-stream pass is what a plain grep misses: XMP blocks and object streams are Flate, and a grep over raw bytes reads them as noise.

**The three PDFs outside `docs/specs`** - `docs/review/antigravity-2026-12-11/Auto_Trading_Agent_Code_Review_Antigravity.pdf`, `sessions/2026-12-11/reports/03-rules-export-v1.5.pdf` and `sessions/2026-12-11/reports/04-rules-export-v1.6.pdf` - were scanned the same way on the code branch: **0, 0, 0, 0 hits on the four text surfaces and no images in any of them.**

## One caveat, measured rather than eyeballed

The Arabic specification's embedded subset holds four glyphs for the letter `ك` (CID 48, 77, 79 and 122). All three occurrences in the document - the two it already set and the one the redaction introduced - use CID 48, so the file uses one form where a proper shaper might use two. At the size the page sets, CID 48 and CID 77 give the same shape. Recorded here rather than left to be found.
