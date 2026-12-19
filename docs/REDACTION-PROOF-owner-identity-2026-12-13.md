# Owner identity out of the specification documents, 13 December 2026

**Identifiers are shown as placeholders in this copy, on the owner's instruction** - `<the company domain>` and `<the company's AI assistant>` - because the instruction was that nothing of his appears anywhere, and it had no exception for the document that records the removal. The strings themselves are in the owner's message.

**Instruction:** the owner's own messages, at 02:03:53 EET, and his two confirmations tonight in his own channel: remove them, and remove anything of his, his name, his email, the company domain, the AI Assistant, anything at all.

**Base:** `main` at `02eb2a93bb40aa113031a11de7904b24152859cd`. Nothing pushed.

**Method, and why this is a redaction and not a re-export:** every one of these documents came out of an engine that is gone. A re-run would stamp today's date on an old version number. So each file is edited in place: the glyph run that carried the identifier is rewritten inside the page's own content stream, in the page's own embedded font, at the page's own size, and the run's total advance is held to the same value. Nothing else in the file is written. No page is re-rendered, no font is re-subset, no metadata is touched.

## The change

Ten of the twelve files carry one sentence, once each, on the VPS row of a table.

> Independent and in his name, not the server that runs **<the company domain>** or the **the company's AI assistant**. A US East datacenter is preferred if available.

now reads:

> Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is preferred if available.

Same meaning: the VPS is not the server that hosts the company's website or the company's AI assistant. Neither is named now. "that runs" became "running" so the sentence lands in the same width.

The Arabic spec, `v01-spec-2026-12-11.pdf`, carries the same statement. It read:

> السيرفر: VPS مستقل باسمي، مش السيرفر اللي عليه **<the company domain>** أو **the company's AI assistant**. يفضّل داتا سنتر في شرق أمريكا لو متاح.

and now reads:

> السيرفر: VPS مستقل باسمي، مش السيرفر اللي عليه **موقع الشركة أو المساعد بتاعها**. يفضّل داتا سنتر في شرق أمريكا لو متاح.

The Arabic is built from the file's own embedded subset, not from a re-export. The subset holds 125 glyphs carrying the positional forms. Each form was read off a word the document already sets: السيرفر gave ا isolated, ل initial, س medial, ي medial, ر final, ف medial; عليه gave ع initial, ل medial, ه final; اللي gave ي final; باسمي gave ب initial, ا final, م medial; مستقل gave ت medial, ق medial, ل final; الوقت gave و final and ق initial; التشغيل gave ش medial; مكتوبة gave ك medial; تنبيهات gave ه medial; مراجع gave ع final; الكود gave د final. The new phrase is 204.9pt against 211.3pt of space, so it fits with about 0.3pt of air distributed per glyph. No other run moved.

**One caveat on the ك, measured rather than eyeballed.** The subset holds four ك glyphs (CID 48, 77, 79, 122). All three occurrences in the document, الكود, مكتوبة and the new الشركة, use CID 48, so the file uses one form where a proper shaper might use two. At 30pt, drawn from the file's own sequences, CID 48 and CID 77 give the same shape inside الشركة, and at 16pt in the page there is no visible difference. Recorded rather than hidden.

## Per file

| file | pages | page changed | original sha256 | new sha256 | pixels changed | changed region (pt) |
|---|---|---|---|---|---|---|
| `04-rules-export-v1.14.pdf` | 14 | 8 | `38ff402d2222305425c66b63dc50c902289d12620c38a576b95ddc608ac56d65` | `2dd81cf46a0de7ad5ef5aee1f43a6490b6c3d56d876cadca45d8cf22f58e9676` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `04-rules-export-v1.18.pdf` | 16 | 8 | `cf8388a8ecb91196b0c7973b1baa9aae2ba802ad6398a308cf8f93440c7fa0f3` | `2b93622092dbff8626436a78c149efbbce85c617d3ea27926733ca04e0250d8c` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `04-rules-export-v1.20.pdf` | 18 | 9 | `26c805ee8253c2fbc1418ba56094473079bd3ed365248ccc9593621c59066e60` | `a13be76ad494edb511725bf937d3f6f8b373e0f510aacbca9685e17426a58075` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `Full-Statement-Backend-Frontend-v1.3.pdf` | 24 | 18 | `d8a0ece25aaa34318bcefd6442f2cc103be474e8c593c2505341c2f63d03a8e2` | `f493e002b327ee6c3517f430031a02c677b206ad00814d92022bef8e2b57f50d` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `SPEC-v06-2026-12-12.pdf` | 17 | none | `420f6c4eb7bbb709b7952852a120537817fc07471d311d9caa4a3f5c8048c5a1` | unchanged | 0 | none |
| `rules-history/v1.11-b45fe8ce.pdf` | 14 | 8 | `b88092773864d394b5d8dae2e1399738f650b894b3f4c2371b06c080dcf07076` | `28eefe17d069569af2b3c161816680454d2626feb68400db3223c67f2f15f052` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `rules-history/v1.12-ed9da124.pdf` | 14 | 8 | `9eed2caeb2375c346ec02e7adf5d9a8a8663aa353f4f898ebb289686b269dbbd` | `681ed4e88f50e5ea2a9f2ba35886382b886dff26172ee2736ee30dc693f13165` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `rules-history/v1.13-27163d55.pdf` | 14 | 8 | `61512a8ee5af6f0255cffce5cd73dc309a5477a932fbc9fa9fe3d68557491ba6` | `3684a67e057c1284c55c37a42289a5c7b00721d41f9149475cc0326518cfeb37` | 4553 | [168.0, 382.56, 470.88, 388.8] |
| `rules-history/v1.7-317a9608.pdf` | 13 | 8 | `1d09bc784426fd66ae913291acce3d401e307c69476f0685af046b54b090d05e` | `43a0492fb5ced745d093b140b45e52cf1cefa9eb81f41365df92bf1d8ed9812f` | 4553 | [168.0, 362.4, 470.88, 368.64] |
| `rules-history/v1.8-f848c2d8.pdf` | 13 | 8 | `60b282d1c7894e6fda005f36a3ef821199fa0a703aa32c2b2e0d26befdf82eb6` | `0b734b1c761273900faddadeed1ffb6e43f08652c6b1a5796653b65927659b07` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `rules-history/v1.9-c04530a5.pdf` | 13 | 8 | `2c995a02dd8b6d6b5668e98023e6aa810527e33d48d47e22859935d071b95368` | `2255b53d6e68267732428efa710cf6ed9a13861a8cbf8695a2cb96f4a5ba7a71` | 4553 | [168.0, 372.0, 470.88, 378.24] |
| `v01-spec-2026-12-11.pdf` | 8 | 1 | `c30a43d5b76c04d3e515ed9fba4eed250f4ad51b97fcd972aab8a08de11bc4f6` | `f38a2a53b45243b11aa68470f6b0d61f6f4851ca1cb91f9d96985b5fef149fd7` | 3779 | [105.12, 549.12, 261.12, 564.0] |

`SPEC-v06-2026-12-12.pdf` carries none of the identifiers and is not in this set. It is listed so the count is twelve and not eleven.

## The exact text change, per file

**`04-rules-export-v1.14.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`04-rules-export-v1.18.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`04-rules-export-v1.20.pdf`, page 9**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`Full-Statement-Backend-Frontend-v1.3.pdf`, page 18**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.11-b45fe8ce.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.12-ed9da124.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.13-27163d55.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.7-317a9608.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.8-f848c2d8.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`rules-history/v1.9-c04530a5.pdf`, page 8**

```
before: Independent and in his name, not the server that runs <the company domain> or the the company's AI assistant. A US East datacenter is
after:  Independent and in his name, not the server running the company's site or its AI assistant. A US East datacenter is
```

**`v01-spec-2026-12-11.pdf`, page 1**

```
before: السيرفر: VPS مستقل باسمي، مش السيرفر اللي عليه <the company domain> أو the company's AI assistant. يفضّل
after:  السيرفر: VPS مستقل باسمي، مش السيرفر اللي عليه موقع الشركة أو المساعد بتاعها. يفضّل
```

## What was checked on every file

- **Every other page byte-identical.** Each page's decompressed content stream was hashed before and after. On every changed file exactly one page hash differs and every other page hash is identical. Page counts unchanged.
- **Nothing else on the changed page moved.** Pixel diff at 150 dpi is zero outside the band in the table, which is the sentence's own line. Every other page renders pixel-identical at 150 dpi.
- **`qpdf --check`** clean on every new file.
- **Metadata untouched**, no metadata stream, no embedded files.
- **Looked at, not only measured.** The changed band was rendered at 300 to 800 dpi and inspected on one English file and on the Arabic one, before and after.

## The scan

Widened on the owner's instruction to cover anything that points at him or the company. Run over all twelve files, on five layers each: page text as the renderer extracts it, `pdftotext`, document metadata, every decompressed stream in the file, and the file's raw bytes.

**Literals, every layer including raw bytes:** the owner's first name in Latin and in Arabic script, his surname in Latin and in Arabic, the account handle and its spaced forms, the company domain in any case and with separator variants, the company name in Arabic, `RT AI` as a whole phrase, and the phone number in any spacing with or without the country code. **The literals themselves are not printed in this file.** A document whose job is to record the removal of a name must not carry the name, and this repository's standing rule is that it never does; the term list the scan ran from lives outside the repository, and the categories above are what it covered.

**Result: 0 hits on all twelve files, on every layer.** Before the change it was 43.

**Shapes, over text and metadata:**

- email-shaped strings: **0**
- phone-shaped strings: **0**
- street addresses, number plus street name plus type: **0**
- postal codes, Egyptian five-digit and Canadian A1A 1A1: **0**
- handles, `@name`: **0**
- URLs: the documents' own citations only. `docs.alpaca.markets`, `forum.alpaca.markets`, `papers.ssrn.com`, `clockoutcapital.com`, `backtoast.com`, `muslimfinance.net`.

**Proper nouns.** Every capitalised token in the twelve files was extracted and reviewed: 506 distinct tokens, 122 capitalised pairs. Names of people and companies found, and what each is:

- `Mulham Fetna`, four occurrences, in `04-rules-export-v1.18.pdf` and `v1.20`: the author of the SSRN paper the opening-range section cites, SSRN 7428398. A cited counterparty.
- `Alpaca`: the broker the specification is written against. `Alpaca Trader Plus` the plan.
- `Musaffa`, `Zoya`, `Edbiz`: Sharia screening providers named as data sources.
- `AAOIFI`, `Sharia`, `Shariah`, `Muslim Finance`: the standard and the screening rules.
- `Astra`, `Antigravity`, `Claude`: the AI tools named in `SPEC-v06`'s changelog as having reviewed the code.
- `Crabel`, `Backtoast`, `Capital`, `SSRN`, `NASDAQ`, `Dow Jones`, `IEX`: cited sources and exchanges.
- Tickers and index names throughout: `QQQ`, `AVGO`, `NFLX`, `META`, `MSFT`, `SPUS`, `N100SI` and the rest.

Nothing in that sweep is the owner or the company.

**Two things that are not zero, and are not identifiers. Kept in rather than tidied away.**

1. **A byte run inside the embedded DejaVuSans font program** in each of the eleven English files matches a loose email regex: the eight bytes `L%@T.DuW` at the same offset in the font's glyph data. Font binary, renders nothing, not an address. The register recorded it when it recorded the address. Making it zero means altering or re-subsetting the font, which is the re-export the standard forbids.
2. **Four markdown documents in the repository name the phrase "the company's AI assistant" in prose:** `docs/CHANGELOG-DECISIONS.md`, `docs/NOTE-provenance-correction-2026-12-13.md`, `docs/RESPONSE-provenance-2026-12-13.md`, `docs/RESPONSE-domain-2026-12-13.md`. They are the record of this decision and the phrase is its subject. They are not specification documents, they are not in this set, and they are untouched by instruction, because a record that cannot name the thing it removed is not a record.

## Three things this scan cannot close, stated so that the zero is read correctly

- **The email was checked by shape, not by literal.** No email address of his exists in memory, in the repository, or in any connected mailbox, so there is no literal to search for. The zero on email is a zero over the shape.
- **The work address was checked by shape, not by literal.** The literal is deliberately unrecorded anywhere in the repository. The earlier redaction put "the operator's address" in its place and that placeholder is intact in the eleven files that carry it.
- **The surname was never established.** The register records that what appeared in the files was the first name. If the surname is given, the same scan runs again in a minute.

So the scan's zero is a zero over the literals that are known, plus a shape check, plus a review of every proper noun in the set. It is not a claim that no identifier of any kind could exist in a form none of those catch.

## Files in this set

Eleven new PDFs, and `SPEC-v06-2026-12-12.pdf` unchanged. Nothing pushed.
