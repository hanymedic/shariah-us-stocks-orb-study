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

* **A day a book did not run is absent, not zero.** A session with no trades is a row with
  `"pnl": 0.0` and `"trades": 0`. A session the book was not in is no row at all. The page counts
  both and shows "117 / 120 sessions", so a book is never flattered by a day it sat out.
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

Top level, `holdout`: `{start, rules_final}`. `start` is the sealed holdout boundary the run knew
(`HOLDOUT-SEAL.json`, or `--holdout-start`); `null` when the run knew of none. `rules_final` is true
only for the sealed run, which declares it with `--rules-final`. **A file whose `days[]` reach or
pass `start` without `rules_final` is refused by `validate_index`, not warned about**: a holdout
that has been looked at is not a holdout, and the five-year number would be a backtest of a
decision already made with the answer.

## What the page does with it

The server sums the rows in the selected range: total, percent of `start_equity`, R total, mean R,
mean dollars at risk, win rate, worst drawdown from the range's own curve, and the standard error of
the mean daily result with its t-statistic and the 95% band on the total. Books are ranked only
where their bands do not overlap; a group that overlaps shares a rank and is marked `tied`. The page
itself sorts rows and draws the curves; it computes no total of its own.

## What the replay does not publish yet

Not in the index, so not on the page: per-trade rows (the day grid is the smallest shape that
answers "how much, over this range"), the daily-stop count per book (`curves[].days_stopped` is
`null` in `report.json` today), and the missed-book breakdown from `missed.py`. Each is a field
away; none of them is guessed at.
