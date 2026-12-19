# `index.json` - the replay's daily grid, and the only replay file the portal reads

The performance view reads the replay from one small JSON file written beside `report.md`. It never
parses the report: a human-readable table is for reading, and a regex over one is a number waiting
to be wrong.

    out/
      report.md        the human-readable report (unchanged)
      report.json      the build document, as it is now
      index.json       this file: one row per session, one record per book

Write it from the same `DayResult` list that feeds `report.build()`, so the two cannot disagree.
Validate it before a five-year run is spent on it:

    python3 serve.py --check-index out/index.json

`ok: false` lists what makes the file unusable. `warnings` lists what will draw as `missing` on the
page: the file is readable, but a column will say it has no figure.

## Schema

```json
{
  "schema": "paperdesk.replay-index/1",
  "generated_at": "2026-12-12T02:40:00-05:00",
  "data_source": "sip",
  "synthetic": false,
  "start_equity": 100000.0,
  "universe": {"label": "Sharia top-100, membership as of 2026-12-12", "survivor_bias": true},
  "rules_sha256": "…",
  "ambiguous": {"policy": "stop_first", "trades": 41, "target_first_pnl": 812.44},
  "holdout": {"start": "2025-12-01", "rules_final": false, "sealed_at": "2026-12-12T02:40:00Z",
              "rules_sha256": "…"},
  "books": [
    {"id": "V0", "label": "V0 baseline", "kind": "book", "start_equity": 100000.0},
    {"id": "V1", "label": "V1 entry 10 s", "kind": "book"},
    {"id": "V6a", "label": "V6a last-trade stop", "kind": "book"},
    {"id": "V6b", "label": "V6b bid stop", "kind": "book"}
  ],
  "days": [
    {
      "day": "2021-01-04",
      "books": {
        "V0": {"pnl": 123.45, "trades": 4, "wins": 3, "r": 1.234, "risk_sum": 3600.0,
               "entries": 5, "filled": 4, "ambiguous": 0, "end_equity": 100123.45},
        "V1": {"pnl": -80.10, "trades": 3, "wins": 1, "r": -0.31, "risk_sum": 2700.0}
      },
      "near_miss": {
        "six_of_seven": 7,
        "by_condition": {"c2": 3, "c4": 2, "c6": 1, "c7": 1},
        "names_scored": 100,
        "top": [{"symbol": "NVDA", "rank": 3, "score": 6, "failed": ["c4"]}]
      },
      "quality": {"p95_ms": 82.4, "warn_ms": 250.0, "minutes_untrusted": 0,
                  "feed": "sip", "chain_ok": true}
    }
  ]
}
```

## What each field is for

Top level, required:

| field | type | why the page needs it |
| --- | --- | --- |
| `schema` | string, exactly `paperdesk.replay-index/1` | anything else is refused by name, not half-read |
| `start_equity` | number | the denominator for every percentage, and the claim that every book starts level |
| `books[]` | list | every book the run measured, **including one that produced no trades** |
| `days[]` | list | one row per session the run produced |

`books[]` entries: `id` (string, required), `label` (string, shown as-is), `kind` (`book` or
`account`), `start_equity` (number; omit when it equals the file's).

`days[]` entries: `day` (`YYYY-MM-DD`, required) and `books{}` keyed by book id. Per book, required:
`pnl`. Everything else is a column that says `missing` without it:

| field | type | column it feeds |
| --- | --- | --- |
| `pnl` | number | total $, the running total, the curve, the drawdown, the A-versus-V0 gap |
| `trades` | integer | trade count, and the denominator of win rate and mean $ at risk |
| `wins` | integer | win rate |
| `r` | number | R total and mean R |
| `risk_sum` | number | mean dollars at risk per trade (`risk_mean` per row also accepted) |
| `entries`, `filled`, `ambiguous` | integer | not drawn yet; kept for the fill-rate columns |
| `end_equity` | number | not drawn yet; kept for a per-book equity axis |

Rules that matter more than the field list:

* **Every declared book has a row on every session.** A book that sat a session out is
  `"pnl": 0.0`, `"trades": 0` and the `end_equity` it carried in, not a missing row: the run was
  measured on that book on that day and the measurement was no trades. A book that is not in
  `books[]` has no rows at all. This is what the writer does (`monday/replay/index.py` seeds the
  idle row), and `serve.py --check-index` refuses a file with a gap by name.

  Why it matters: a gap turns the range mean into a mean over a subset while the page still prints
  the session count beside it, and the band and the t-statistic are built from that mean. Zero is
  the honest value for a book that ran and did nothing; absence is not.
* **`pnl` is net of costs**, the same number the report's `books_summary[book].pnl` sums. If the two
  differ, the page and the report will disagree and nobody will know which to believe.
* **`r` is the sum of the day's trade R**, so the range total is the sum of the rows. The same for
  `risk_sum` (sum of dollars at risk) and `wins` (count of trades with `pnl > 0`).
* **`data_source` is `sip` for a real run.** Anything else, or `synthetic: true`, makes the whole
  view shout SYNTHETIC on the page, because he will otherwise read it as a result.

Per day, optional but wanted:

* `near_miss.six_of_seven` (integer), `near_miss.by_condition` (map of condition id to count),
  `near_miss.top` (list of `{symbol, rank, score, failed[]}`, biggest first). Feeds the "why we did
  not trade" panel. Without it the panel says the source publishes no near misses.
* `quality.p95_ms`, `quality.warn_ms`, `quality.minutes_untrusted`, `quality.feed`,
  `quality.chain_ok`. Feeds the data-quality strip and the bad-data marker on the day rows. A
  session with no `quality` is marked **unknown**, not clean.

Top level, optional: `generated_at`, `universe` (`label`, `survivor_bias`), `rules_sha256`,
`ambiguous` (`policy`, `trades`, `target_first_pnl`), `meta` (free-form, carried through).

### `holdout` - required on a real run, and the one field that is not a convenience

```json
"holdout": {"start": "2025-12-01", "end": "2025-12-31", "rules_final": false,
            "sealed_at": "…", "rules_sha256": "…"}
```

`start` is the first session that belongs to the holdout and `end` is its last. **The holdout is a
window, not everything after a date**: sessions before `start` are development and draw, sessions
inside it are the holdout and are withheld while the seal says the rules are not final, and
sessions after `end` are the live forward test, which is not the holdout and draws.

`end` is optional, and absent means open-ended: everything from `start` onward is withheld, which
is what the sealed runs already carry. The page says which of the two it is reading, because they
are different claims about the same date.

`rules_final` is the seal: `true` only once the rules are frozen, `false` or absent while they can
still change. The flat spelling `"holdout_start": "2025-12-01"` and `"holdout_end": "2025-12-31"`
with a top-level `"rules_final"` is accepted too, because the replay's CLI already speaks it.

**Three copies, and all of them must agree.** The replay's own seal block travels in `meta`:

```json
"meta": {"seal": {"holdout_start": "2025-12-01", "holdout_end": "2025-12-31",
                  "rules_sha256": "…", "recorded_at": "…"}}
```

and the original is the seal file the replay writes beside the index, `HOLDOUT-SEAL.json`
(`monday/replay/holdout.py`): `{"rules_sha256", "holdout_start", "recorded_at", "unsealed",
"unseals", "rules_path", "development_days"}`, plus `holdout_end`.

**`holdout_end` is expected and not yet written.** As of the writer at `d1feaea` the seal file has
those seven keys and no end, so a seal written today is open-ended and the page treats it that way.
The field is specified here because the page reads it from all three copies the moment it appears;
until it does, `holdout_end` is the one field on this page whose absence is normal rather than a
fault.

The page reads all three: the top-level `holdout`, `meta.seal`, and the seal file in the replay
directory it was already given. It refuses to draw when any two disagree on the boundary, on where
the window ends, or on the rules hash, when the seal file exists and the index carries no copy of it, or when the seal file
records the holdout as opened while the index says the rules are not final.

The third copy is the one that matters. The two inside the index are both taken at build time, so
they can only disagree by hand-editing or version skew. Re-seal after the index was written, with a
corrected boundary or a corrected rules hash, and the index keeps both of its copies agreeing with
each other and both stale: the page would honour a boundary the seal no longer records. Reading the
file closes that, and it is the same comparison, not a new dependency.

Why the page needs it, in one paragraph: a holdout that has been looked at is not a holdout. If the
dashboard will draw the holdout sessions before the rules are final, then the five-year number
stops being a test of the rules and becomes a backtest of a decision already made with the answer
in view, and no amount of later review recovers it. So the page enforces the boundary rather than
trusting the reader to remember it:

* **a real index with no `holdout.start`, or with two copies that disagree, is not drawn at all.** `data_source` other than `sip`, or
  `synthetic: true`, is exempt: a synthetic run is not a result and says so on every screen.
* **while `rules_final` is false**, the range inputs, the presets, the scrubber and the chart all
  stop at the session before `start`. A URL that names a range reaching past the boundary gets a
  page that says what was asked, where the boundary is, what the last permitted session is and what
  to do about it, instead of a chart.
* **a range that reaches into the window is refused; the default range draws with the window left
  out.** The refusal names the window, the last session before it, and the two ways out: end the
  range before the window, or start it after. A range wholly before the window draws, and a range
  wholly after it draws, because that part is the forward test and not the holdout.
* **once `rules_final` is true**, the whole file draws, and the header says the holdout is shown and
  that the rules are final, so nobody mistakes a post-hoc range for an out-of-sample one.
* **once the seal records the holdout as opened** (`unsealed: true`, with `unseals` carrying a date
  and a reason), the page draws it and says so at the weight of a refusal: "The holdout was opened
  on <date> (rules frozen, looked once). The seal records one opening and the rules are unchanged
  since they were frozen, so this is the one out-of-sample measurement this holdout can give. Any
  setting changed after that date makes every figure from the boundary a backtest." The header
  reads "holdout opened — measured once" instead of "rules final". The page states what the seal
  says; it does not decide for the reader whether the number is a test or a backtest.

`serve.py --check-index` says the same three things before a five-year run is spent: a real index
with no boundary is an error, a malformed `start` is an error, and sessions past a boundary that is
not sealed are a warning naming how many.

## What the page does with it

The server sums the rows in the selected range: total, percent of `start_equity`, R total, mean R,
mean dollars at risk, win rate, worst drawdown from the range's own curve, and the standard error of
the mean daily result with its t-statistic and the 95% band on the total. Books are ranked only
where their bands do not overlap; a group that overlaps shares a rank and is marked `tied`. The page
itself sorts rows and draws the curves; it computes no total of its own. A scrub asks the server
for the prefix (`GET /api/performance?...&upto=YYYY-MM-DD`) and draws that answer, so the range and
the scrubbed date come from the same code and cannot drift apart.

## What the replay does not publish yet

Not in the index, so not on the page: per-trade rows (the day grid is the smallest shape that
answers "how much, over this range"), the daily-stop count per book (`curves[].days_stopped` is
`null` in `report.json` today), and the missed-book breakdown from `missed.py`. Each is a field
away; none of them is guessed at.

## Why this doc and the writer disagreed once

The rule above was first written the other way round: "a day a book did not run is absent, not
zero". That was the intent of the page, which does not want a book flattered by a day it sat out.
The writer was written from the code side and derived its rows from the trades and entries it had,
so a book with neither produced no row at all.

The two never met, because the only thing that read both was `validate_index`, and it was lenient in
exactly the disputed place: it refused a session with an empty `books{}`, not a session missing one
declared book. The writer satisfied that by seeding an idle zero row for every declared book, which
was the right call, and the doc's stricter rule was never tested. A lenient check between two
implementations is where a divergence hides.

So the doc now follows the writer, and the check is strict. If the two diverge again it will be
somewhere else that nothing checks, and the fix is the same: make the check say the rule.

## One checker

`validate_index` lives in the portal (`performance.py`) and is run as

```
python3 serve.py --check-index <replay-dir>/index.json
```

That is the command in the runbook and the command the tests run, so there is no second
implementation for the two to drift apart into.

The checker is stricter than the page. The page will draw a file whose sessions run through the
window: it withholds the window and says how many sessions it left out. The checker refuses that
file, because a run that traded through its own holdout has spent it and the moment to say so is
before the run, not after. It reads the index, the `meta.seal` inside it and
`HOLDOUT-SEAL.json` beside it, and it errors on:

* a real index with no holdout block;
* a session inside the holdout window while `holdout.rules_final` is false - the page refuses to
  draw those sessions, so the file cannot be shown as a result;
* the three copies disagreeing on the boundary, on where the window ends, or on the rules hash;
* a declared book with no row on a session.

Sessions after the window are the forward test and pass. There is no second implementation: the
replay side's copy is deleted, and its test invokes this command rather than its own function.
