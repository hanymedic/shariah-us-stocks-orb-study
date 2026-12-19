# How the study computes a day

**What this describes:** the code at commit `be71c576`, tree `c0645da9`, the tree an independent
auditor recomputed and the tree installed on the box on 14 December 2026. Every number below was read
out of that tree, and the file and line where each one lives is listed in §10 so a reader can check it
rather than trust it. The audit that checked this method is filed beside this document at
[`docs/external-auditor/v04_2026-12-14_study-method-audit-be71c57.md`](external-auditor/v04_2026-12-14_study-method-audit-be71c57.md);
it recomputed every trade of one real session to the cent.

**One divergence worth stating before anything else.** `main` at `13d60e47` does not yet contain the
order-arrival rule in §3. On that commit an entry fills from the resting order at the decision
latency; on the audited tree it fills at the quote standing 0.5 s after the decision. The rule is a
13 December decision recorded in the code as a declared placeholder, not a measurement. This document
describes the audited tree, because that is the tree the study runs.

## 1. What the study computes

A session is one trading day of one-minute SIP bars and the quote stream for the pool of names. The
replay walks the day minute by minute, decides on each completed candle, and produces trades for eight
virtual books plus a second paper account. Each book is a whole account with its own cash, slots,
cooldown and stop ban; every book starts the day at **$100,000** and the day is closed out before the
bell (`monday/replay/books.py:478`, `monday/replay/report.py:183`).

The eight books differ only in which filter they apply and how they exit; §6 and §5 cover the two
differences that move the numbers.

## 2. Where the rules come from

The replay reads the frozen rules file for **one value and one hash**: the declared decision latency
(`monday/replay/cli.py:391`, `execution.decision_latency_declared_sec`, default 2.0 s). Every other
rule is a module constant, so editing the rules file does not move the study's arithmetic.

That matters for a reader: a description of this method written from the frozen file would describe a
strategy the study does not run. Two statements in that file are already false of the code - V4's
`atr_mult: 1.0`, and the absence of the arrival rule below. §5 and §6 say what the code does.

## 3. Entry

**Window.** The first decision is the candle closing at 09:39 (`ENTRY_FIRST_I = 8`,
`monday/replay/signals.py:13`). Entries stop on the candle closing at 15:30. The session closes at
16:00 (`SESSION_CLOSE_I = 389`) and the day is flattened on the candle closing at 15:50
(`FLAT_I = 379`, ten minutes before the close). A short session follows its own close.

**The entry limit.** The order is a buy limit at the decision ask plus an offset:
`ceil_to_cent(ask + min(max(1 c, 2 bps), 3 bps))` for the standard books
(`monday/replay/books.py:43-67`). The floor is one cent, the offset is 2 bps of the ask, and it is
capped at 3 bps. V5 widens it: 5 bps capped at 6 bps, and below $33.33 it steps in whole cents, one
cent to two.

**The fill.** The order is sent at the decision moment, which is the candle close plus the decision
latency, and the broker accepts it after the arrival delay below. It first meets the ask standing at
that moment: if that ask is at or under the limit it fills there at once, as a marketable limit does
live; if the ask has run past the limit during the delay, the order rests and fills on the first later
ask at or under it, or is cancelled 10 s after acceptance (20 s for the widened window) without a
fill (`monday/replay/engine.py:468-488`, `monday/replay/books.py:86-134`).

**The arrival assumption.** On the audited tree the fill is taken at the quote standing **0.5 s** after
the decision (`ORDER_ARRIVAL_S = 0.5`, `monday/replay/engine.py:35`). This is an assumption, not a
measurement: the code records its own source string as a "pre-declared placeholder (owner, 13 Dec
2026), not a measurement". It can fill above or below the decision ask, because the quote moves in
those 500 ms, and the difference sits inside the entry price and therefore inside every number
downstream.

## 4. Sizing

One position takes 20% of equity (`POSITION_PCT = 20.0`, `monday/sizing.py:13`), at most two positions
are open at once, and at most 40% of equity is deployed (`DEPLOYMENT_CAP_PCT = 40.0`,
`monday/sizing.py:12`). The 40% is headroom rather than a refusal: a trade is shrunk to fit. Cash is
guarded at 98% of the account's start capital (`CASH_GUARD_PCT = 98.0`). Shares are whole:
`floor(20,000 / price)` on a $100,000 account.

## 5. Exits

**Stop and target are fractions of the fill, rounded half-up to the cent.** Stop 0.65% below the fill,
target 1.30% above it (`STOP_PCT = 0.0065`, `TARGET_PCT = 0.0130`, `monday/replay/books.py:469-470`).
The levels are computed from the price actually paid, not from the decision ask.

**The target needs a print one cent through it.** A candle whose high only reaches the target has not
traded it; the rule is `high >= target + 1 c` (`monday/replay/books.py:161-163`). When it does trade,
the fill is booked **at the target price**, including when the minute opens above it - a gap does not
pay the better open (`monday/replay/books.py:283-293`). That is a conservative choice, and it is the
code's choice, not an accident of the arithmetic.

**The stop fills at the level, or at the open on a gap through it** (`monday/replay/books.py:167-180`).

**The two trailing books.** V6a and V6b place a floor that only moves up. Once a trade prints through
the trigger - 1.30% above the entry for V6a, 0.65% for V6b - the floor becomes
`max(trigger, entry + 0.60 x (high-water mark - entry))` (`monday/replay/books.py:417-427`). The floor
is **not rounded to a cent**: it is a float, and the replay books the fill at that float
(`monday/replay/books.py:419-423`). A broker stop could only rest at the rounded price, so a floor
fill is overstated by at most half a cent a share, always in the book's favour.

**Daily stop.** Each book stops trading for the day when its equity falls 2% below that day's opening
equity (`start x 0.98`, `monday/replay/books.py:486`).

**Cooldown and re-entry.** After any exit the name is out of that book for 30 minutes
(`COOLDOWN_MIN = 30`, `monday/replay/books.py:471`, applied at `:609`). After a real stop it is banned for the rest of
the day. The ban has one exception: an exit within one cent of the entry is a **breakeven**, not a
stop, and does not ban re-entry (`monday/replay/books.py:610-615`). A floor exit never bans re-entry.
On a rising name that is why one book can re-enter the same symbol more than once in a session.

## 6. The two ATR books

V2 and V4 place their stop at `k x ATR`, where the ATR is the 14-bar five-minute ATR **at the decision
moment** (`monday/replay/engine.py:203`, `:515`). V4 uses the same `k` as V2: there is no per-book ATR
multiple anywhere in the code.

`k` is fitted once per day, before the session, from the **previous close**:
`k = 0.65% / median(ATR% of the calibration population)` (`monday/signals.py:656`, called from
`monday/replay/cli.py:257`). The population is the tradable set the run was given, and the code labels
it "the tradable names" (`monday/replay/cli.py:249-254`); the ATR is measured over the 14 most recent
completed five-minute bars at the previous close, spanning into the prior session when the last one is
short.

The audit that checked this method ran the same fit on its own bars for 2023-05-15 and got k =
4.345311 from a median ATR% of 0.1496%. Those two figures are the auditor's, not read out of the tree;
the rule that produces them is the one cited above.

**The consequence a reader must not skip:** the stop width the books place is not 0.65%. The
calibration measures one ATR series and the stop uses another, and the intraday series is wider early
in the session. The auditor measured a 1.30% stop at 10:36 and a 0.93% stop at 09:50 on that same day
with the same code. Any statement of the stop width has to be measured from the trades, not quoted
from the calibration.

## 7. Costs

Commission is $0.005 a share and slippage 0.02% of notional, **both charged on both sides**
(`COMMISSION_PER_SHARE = 0.005`, `SLIP_BPS = 2.0`, `monday/replay/books.py:466-471`). The entry
commission and the entry slippage are charged too, not only the exit.

A trade's P&L is therefore `(exit - entry) x shares - 2 x 0.005 x shares - (entry + exit) x shares x
0.0002`. The "before costs" figure the report prints is the gross `(exit - entry) x shares`, which
still contains the limit offset and the arrival-price difference, because both sit inside the entry
price (`monday/replay/report.py:193-207`).

## 8. How the days add up

Each session starts again at $100,000. A book's run figure is **the sum of its daily P&L divided by
100,000** - not a compounded return and not a portfolio return (`monday/replay/report.py:183-207`). A
compounded curve is a separate pass over the same sessions at the equity the previous session ended
with; without that pass the compounded column reads "not measured", which is the honest answer rather
than a scaled estimate.

## 9. What this document does not say

- **No result.** The study has produced no completed day; this is a description of the method, not a
  report of its output.
- **No compounded return.** Nothing here is a compounded figure.
- **Not "V4 = 1.0 x ATR".** V4 uses V2's k, as §6 says.
- **Not "the stop width is 0.65%".** See the end of §6.
- **The tape row is not `[volume, bid, ask, last]`.** Its first field is seconds since 09:30, not
  volume: `[seconds since 09:30, bid, ask, ...]` (`monday/replay/tape_fetcher.py:16`,
  `monday/replay/quote_source.py:115`).

## 10. Where each number lives

| What | Value | Where |
|---|---|---|
| Position size | 20% of equity | `monday/sizing.py:13` |
| Deployment cap | 40% of equity | `monday/sizing.py:12` |
| Cash guard | 98% of start capital | `monday/sizing.py:14`, `monday/replay/books.py:467` |
| Max positions | 2 | `monday/replay/books.py:478` |
| Entry offset | `min(max(1c, 2bps), 3bps)`, ceil | `monday/replay/books.py:43-67` |
| V5 widened offset | 5 bps, cap 6 bps; 2 c below $33.33 | `monday/replay/books.py:50-56` |
| Order arrival | 0.5 s, an assumption | `monday/replay/engine.py:35-38` |
| Resting lifetime | 10 s (20 s widened) | `monday/replay/engine.py:469` |
| Stop / target | 0.65% / 1.30% of the fill, half-up | `monday/replay/books.py:469-470` |
| Target through | `high >= target + 1 c`, booked at the target | `monday/replay/books.py:161-163`, `:283-293` |
| V6a / V6b trigger | 1.30% / 0.65% above entry | `monday/replay/books.py:419` |
| V6 trail | `max(trigger, entry + 0.60 x (hwm - entry))`, unrounded | `monday/replay/books.py:423` |
| Daily stop | 2% below the day's opening equity | `monday/replay/books.py:486` |
| Cooldown | 30 minutes | `monday/replay/books.py:471` |
| Re-entry ban | after a stop, except within 1 c of entry | `monday/replay/books.py:610-615` |
| ATR window | 14 five-minute bars, at the decision | `monday/replay/engine.py:203`, `:515` |
| k | 0.65% / median previous-close ATR% over the top 100 | `monday/signals.py:656` |
| In-play base | mean of the previous 14 sessions' first five minutes | `monday/replay/engine.py:737-747` |
| Volume filter | 1.5x the 20-session same-minute average | `monday/replay/signals.py:10,123` |
| EMA | 9, over the last 40 closes | `monday/replay/signals.py:9,56` |
| Spread cap | 0.30% | `monday/replay/signals.py:11` |
| Benchmark | QQQ | `monday/replay/engine.py:699` |
| Commission | $0.005 a share, both sides | `monday/replay/books.py:468` |
| Slippage | 0.02% of notional, both sides | `monday/replay/books.py:466` |
| Start capital | $100,000 a book a day | `monday/replay/books.py:478` |
| Run figure | sum of daily P&L / 100,000 | `monday/replay/report.py:183-207` |
