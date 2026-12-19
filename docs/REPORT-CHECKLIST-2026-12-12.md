# The replay report against SPEC v06 §11.5 — the line-by-line checklist

One row per line of §11.5, the sentence or figure in `report.md` that answers it, and "not present"
where it is not. Checked against the renderer in `monday/replay/report.py` and a rendered report
(24 synthetic sessions, which is machinery evidence and not a result: the sentences are the same, the
numbers are not).

Section names below are the literal `##` headings in the report. Column names are the literal header
cells. `<n>` marks a figure that differs per run.

## §11.5, line by line

| # | §11.5 line | The sentence or figure that answers it | Status |
|---|---|---|---|
| 1 | "The primary figure: every day starts from $100,000 ... The strategy is judged on this figure." | Heading `## Per book and per account (§11.5)`: "The primary figure is the after-cost return on the $100,000-per-day basis: every session starts from $100,000, so the days are comparable and the mean, the SE and the 1-SE tests of §9 are valid." Figure: the `after costs %` column, and `independent final` / `independent %` in `## Curves (§11.5)`. | present |
| 2 | "Beside it, the compounded curve: $100,000 on the first day, and each later day trading the equity the previous day ended with." | `## Curves (§11.5)`, columns `compounded final` and `compounded %`, from the second replay in `monday/replay/compound.py`: every session starts at the equity the session before it ended with, so the book's own sizing (whole shares, the cash guard, the deployment cap), its costs and its slot limits decide the shares (A2B-52). Where that pass has not run the columns say `not measured` rather than print the scaled estimate. The last column, `re-sized vs scaled $`, is the distance between the two. | present |
| 3 | "It shows where the money would have gone and the deepest drawdown on the way." | `## Curves (§11.5)`, columns `compounded max DD %` and `compounded max DD $`, plus `max DD %` in the per-book table. | present |
| 4 | "Beside both, R: per trade, per book." | `## Per book and per account (§11.5)`, columns `R mean`, and `R total`/`R mean` in `## Books: attempts, fills and the entry offset`; the per-trade R is on every trade record (`r`) and in `report.json`. | present |
| 5 | "the mean dollars at risk per trade" | `## Per book and per account (§11.5)`, column `mean $ at risk`. | present |
| 6 | "the costs as their own line" | Heading `## Costs, as their own line (§11.5)`: `commission $`, `slippage $`, `total $`, `$ per trade`, `before costs $`, `after costs $`. | present |
| 7 | "Per book and per account: return before and after costs" | `## Per book and per account (§11.5)`, columns `before costs %` and `after costs %`, one row per book and one row for account B. | present |
| 8 | "trades, win rate, mean win and loss in R and in dollars" | Same table: `trades`, `win%`, `mean win $`, `mean loss $`, `mean win R`, `mean loss R`. | present |
| 9 | "max drawdown" | Same table, `max DD %` (measured on the compounded curve); dollars in `## Curves (§11.5)` `compounded max DD $`. | present |
| 10 | "the exit classes of §7" | Heading `## Exit classes (§7, §11.5)`: every one of the seven classes printed for every book and for account B, with a zero where it did not happen, plus `n`, `share of trades`, `$ result`, `mean R`. | present |
| 11 | "QQQ over the same days (full return, and return on the actual deployment)" | Heading `## QQQ over the same sessions (§11.5)`: `QQQ full return %`, `mean deployment %` per book, `QQQ on the actual deployment %` per book. | present |
| 12 | "Development window and holdout are reported separately, never pooled (§11.4)." | The block at the top: "**Sessions: <n> replayed, <m> of which could trade at all.** The first 20 sessions cannot trade ... so the development period starts at session 21 (<date>)" and, when a holdout is declared, "**The holdout is not in this report.** The development window ends on <date>; the last twelve months, from <date>, are sealed and were not replayed (<k> session(s) held back)." | present, but the holdout sentence appears only when `--holdout-start` is given: a development-only run says so instead, in its own sentence |

## The rest of §13.8 (the report's own acceptance list)

| §13.8 item | Answered by | Status |
|---|---|---|
| the $100,000-per-day primary figure | row 1 above | present |
| the compounded curve with its max drawdown | rows 2 and 3 | present |
| R and mean dollars at risk | rows 4 and 5 | present |
| the ambiguous-minute count with the target-first bound | `## Ambiguous minutes (§11.3, per book)`: per book, `with an ambiguous minute`, `share of that book's trades`, `official $ (stop first)`, `bound $ (target first)`, `measured bias toward loss`. No pooled figure is printed and the report says why. | present |
| the data_gap count | the header paragraph "**Name-days that could not be evaluated: <n>** (<reasons>)", split into missing data and rule exclusion | present |
| the splits applied | `## Splits applied (§2, §13.8)`: the rule, the count, and one row per split with name, ratio, effective date, first and last session restated, sessions and bar-days | present |
| development and holdout reported apart | row 12 | present |

## Figures in the report that no line of §11.5 asks for

| Figure | Why it is there |
|---|---|
| `## Ranking of the books, with the paired test` (cumulative %, SE of the total, 95% band, and against the book above: the mean per-session difference, its SE and t, tied or separated) | The owner's decision of 15 December 2026, decision 34 (D3): each book is tested against the book above it by a paired test on the per-session difference, tied when |t| < 1.96, because the books trade the same signals and an overlap of their own bands is a weak test. Accounts A and B are not ranked. The leader is named only when it is separated from the book below it. |
| `## V5 - V0` | The same decision: §9.3 says V5 confirms an offset change as a whole portfolio; the line gives the total difference, the mean a session, the SE of the mean difference, t and the 95% band, from the paired per-session difference. |
| `## Accounts A and B against V0 (§8.1)` | The same decision: §8.1 compares the real accounts with V0 only, so each account is compared with V0 by the paired test and not ranked beside the books. |
| `## Each year separately` | §11.5's development window is five years; a total alone hides a year that carries the result. Labelled "independent-day basis: a year's return is its total P&L over the starting capital, so it is the sum of the daily figures". |
| `## Entries below $33.33 (§6)` | §6 itself requires it in the daily and weekly reports: the count and share of entries below $33.33, with their mean offset in bps beside the entries above. |
| `attempts`, `filled`, `fill%`, `offset c`, `offset bps`, `offset/R` | §6 requires the effective offset logged in cents, in bps and as a fraction of R; the attempts and the fill rate are the denominator the §9 missed book is measured against, and they are the only visible measure of how often the limit rule fails to fill. |
| The V2 ATR calibration paragraph | §8 requires k to be logged every day; the paragraph shows the first day's calibration, its pool, and its dispersion, and states that k is never fitted to trades. |
| The ranking-coverage paragraph | Not a §11.5 line. Without it the run's session count reads as a quiet market rather than as the 20-session warm-up it is. |
| The condition-7 caveat (`candidate dump`) | Not a §11.5 line. c7 is measured only on the qualifying subset, so the row would otherwise be read as a whole-dump result. |
| `## Books: attempts, fills and the entry offset` R note, `day mean $`, `day SE`, `t`, `worst day`, `sessions traded` | `t` is the 1-SE statistic §9's lever tests use; `worst day` is the evidence behind the daily stop; `sessions traded` is the denominator behind the day mean, so a mean over four trading days is not read as a mean over 1,200 sessions. |
| `no_bid_exits` paragraph and the "stops and targets priced without a usable quote" line | §7: an exit priced without a quote is an assumption, and the count is what keeps it measured rather than assumed away. |
| "Halts logged: <n> name-minute(s)" | §7: each halt sits on its own line with its count. |

Nothing in the report is printed without either a §11.5/§13.8 line, another section of the spec, or
the justification above.
