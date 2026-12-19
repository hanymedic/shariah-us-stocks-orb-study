# Paper desk portal

A static front end for the paper-trading engine, served by one small Python process that reads the
engine's files and opens no other connection. No framework, no build step, no CDN, no web font, no
analytics. On the VPS it needs nothing but `python3` (3.9 or later, standard library only; Ubuntu 22.04 ships 3.10).

Four screens. The first three match the approved renders:

* **dashboard** - accounts side by side, open positions with their bracket levels drawn against the
  mark, the books, the signal funnel, rejections by condition, divergences, refused quotes and the
  session's change list.
* **single stock** - the one-minute candles with the opening range, ORH, VWAP and EMA9, the seven
  conditions with their values on the decision candle, the volume pane against the 20-session
  average and the 1.5x line, and the forming candle.
* **system and integrity** - market, data source, heartbeat, chain head with record count and
  whether it verifies, the per-file manifest, the engine fingerprint, the timers, the rejected-signal
  counters, the shadow book and the stream latency.
* **performance** - over a date range he picks: the books side by side on the same sessions and the
  same starting capital, the curves overlaid on one chart, the per-session table with its running
  total, the real account against V0, the near misses, and the data behind each session. Two
  sources, named on the page: the live session directories and the five-year replay.

```
portal/
  serve.py              the server: static files + GET /api/snapshot + GET /api/performance
  portal_model.py       reads the engine's files, builds one snapshot, computes freshness
  performance.py        the performance view: both sources, the range sums, the bands
  docs/replay-index.md  the one replay file this page reads, field by field
  docs/claims.md        every claim this page made about itself, and what happened to it
  web/                  index.html, styles.css, app.js, charts.js  (no build step)
  tests/                117 tests, stdlib unittest, plus two node checks the suite shells out to
  fixtures/             a synthetic payload used only to test the drawing code, banner-marked
  screenshots/          the screens, against the synthetic fixtures only
  deploy/portal.service a systemd unit for the VPS
```

## Running it on the VPS

```
python3 serve.py --home /srv/paper/sessions/2026-12-14 --port 8787
```

That is the whole install: copy the folder, point `--home` at the session directory the engine
writes, run it. Flags:

| flag | what it does |
| --- | --- |
| `--home DIR` | the session directory holding `portal_live.json`, `heartbeat.json`, `state.json`, `log/head.json` |
| `--port N` | default 8787 |
| `--host ADDR` | default `127.0.0.1`. A non-loopback address is refused unless `--allow-remote` is also passed: this page publishes open positions, P&L and the near-miss list with no authentication, on the box that holds the broker keys. Put nginx (or a firewall) in front first |
| `--allow-remote` | permit a non-loopback `--host` |
| `--max-concurrent N` | how many API responses are built at once, default 4; the rest get 503 rather than queueing behind the engine |
| `--replay` | pin the page's clock to the payload's own `asof`, for a session that has ended |
| `--fixture` | serve the synthetic fixture payload, with a red banner saying it is not engine output |
| `--check` | print one snapshot as JSON and exit, for a smoke test |
| `--poll-ms N` | how often the page re-reads the snapshot, default 5000 |
| `--sessions DIR` | the session directories the performance view reads, one per trading day (default: the parent of `--home` when it names a dated session). The view also reads `--home` itself, so the session being written is shown before it is archived; a day in both is shown once, from the record with the later `asof` |
| `--replay-dir DIR` | where the replay writes `index.json` (default: `<sessions>/../replay`) |
| `--check-index F` | validate a replay `index.json` against what the page reads, print the result, exit |

`deploy/portal.service` is a working unit. It sets `PORTAL_SESSIONS` and `PORTAL_REPLAY_DIR` and
runs with `--strict-paths`, so it refuses to start rather than guess: without them the live view
falls back to the parent of `--home`, which is wrong the moment `--home` points at a "current"
symlink, and the holdout seal is looked for in a directory nobody promised. A service that starts
with the wrong paths is how you get a page that looks fine and shows one session.

```
sudo cp deploy/portal.service /etc/systemd/system/portal.service
sudo systemctl daemon-reload && sudo systemctl enable --now portal
```

On the paper-trading box the unit is `monday/deploy/paper-trading-portal.service`: `--home
/var/lib/paper-trading/current`, `--sessions /var/lib/paper-trading/sessions`, `--replay-dir
/var/lib/paper-trading/replay`, `--strict-paths`, and `PORTAL_SERIES_DIR=/var/lib/paper-trading-portal`
(its own `StateDirectory`, because `/var/lib/paper-trading` is read-only to it), and
`PORTAL_SEAL_DIR=/var/lib/paper-trading/history`, the data root where the seal in force lives. The dated session
directories are written by the engine at each day's confirmation (`monday/archive.py`, root
`$PT_SESSIONS`). A changed unit is installed by hand: copy it to `/etc/systemd/system/`, run
`sudo systemctl daemon-reload`, then restart `paper-trading-portal.service`.

Two limits keep the page from taking the box at the close, and one of them is easy to get wrong.
`--max-concurrent` (4) caps how many responses are being built at once: that is the work that reads
files and sums five years of sessions, and a call that cannot get a slot is refused at once rather
than queued behind the engine. The slot is held **per response, not per connection**. A browser
holds six keep-alive connections open for the life of the page, so a per-connection cap of four
refuses the page its own scripts: the first cut did exactly that and served a blank screen with
`app.js` never requested. There is a separate, much higher connection cap (32) so a burst cannot
spawn threads without end, and `tests/test_portal.py` pins the per-response behaviour so a later
"simplification" of the concurrency cannot reintroduce it.

The server binds one port. It makes no outbound connection of any kind: `serve.py` and
`portal_model.py` import no HTTP client, and `tests/test_portal.py` fails if one appears. The page
loads only files from this server; the response carries a Content-Security-Policy of
`default-src 'self'; font-src 'none'` so that a later edit adding a CDN or a web font is refused by
the browser rather than discovered on his screen.

## How it reads the files

Every request re-reads the files, so a page left open picks up the next cycle on its own. Nothing is
cached and nothing is written.

| file | what the page takes from it |
| --- | --- |
| `portal_live.json` | the payload: accounts, positions, books, funnel, rejections, divergences, refused quotes, changes, chain, stock detail |
| `heartbeat.json` | `at`, `pid`, `feed_age_sec`, `chain_ok`, `records` - the liveness facts |
| `state.json` | `latency`, `fingerprint` (only when the payload does not carry them) |
| `log/head.json` | the chain head and, when it is there, the per-file record counts |
| `config.json` | `watchdog.heartbeat_stale_sec` and `portal.stale_after_sec`, if set |

The Friday payload and the Monday payload builder (`monday/portal.py`) disagree in shape - Friday
publishes one flat account (`equity`, `cash`, `realized`, `costs`, `curve`, `watch`), Monday
publishes `accounts.A`/`accounts.B` plus `books`, `paired`, `divergences`, `refused_quotes`,
`universe` and `system`. The model reads either. Where a shape is missing, the page says so; it
never relabels one as the other. A single-account payload shows one card marked "single account -
this payload publishes no A/B split", not a card pretending to be A.

## Two themes, one design system

The header carries a theme switch, on desktop and phone. Every colour is a token: `:root` is the
light set (off-white page, white cards, a tinted surface nested inside a card) and
`html[data-theme="dark"]` redefines the same names (a dark ground, raised surfaces, a third level).
Nothing else in the CSS knows which is active. The choice is kept in `localStorage` and applies on
the next visit; a first visit gets light. Switching rebuilds the charts from the new tokens rather
than restyling them, because the SVG colours are read from the same tokens at draw time. The eight
book colours have one mapping in two tuned sets, so a book keeps its colour when the theme changes.

## The performance view: one surface, not a grid of cards

The page is built as a single sheet. A serif title, a hairline rule, then the chart: the eight
books leaving one point on one day and fanning out. Under it a lede sentence, then a ledger of
tabular numerals, then the annotation (drawdown, the selected book, the R distribution, the gap,
near misses, data quality) as blocks separated by hairlines rather than boxes.

The books are told apart by line weight and dash pattern within one blue-slate ramp, so a book
keeps its identity in print and for a colour-blind reader; colour is one accent, used only for the
scrub line and links.

A scrubber under the title shows the whole page at any session in the range: the curves dim after
the chosen date, the totals change, and the ledger reorders with a FLIP animation. The point is not
decoration. It shows in ten seconds that "which book is best" depends on when you ask: at 2025-07-10
the bid-stop book leads; by 2025-11-14 it is sixth. A link can carry the position
(`#/performance?asof=2025-07-10`), so a view as of a date can be shared.

The scrub asks the server. Each position is one call to `/api/performance?...&upto=<date>`, and the
server sums that prefix with the same code that sums a range; the browser only draws the answer. It
costs a round trip per scrub and it is worth it: a second copy of the total, the band and the rank in
JavaScript would be a copy nothing tests, and two copies that agree today are how a page and its
report start to disagree. While a scrub is in flight the ledger dims; if the answer cannot be read
the page says so and leaves the last range's figures in place rather than showing a number for a
date it never received.

The parsed index is cached on its path, size and modification time, so a scrub costs the sums and
not a parse. Measured on a 1,250-session index: 86 ms per scrub with the cache, 120 ms without, and
the first read pays the parse once. A fast drag can still exhaust the four build slots, and then the
page says it is busy rather than pretending to have answered.

## The performance view

The session screens answer "what is happening now". This one answers "what did it make or lose
between two dates", which is a different question and needs more than one session on file.

| source | what it reads | what a day's figure is |
| --- | --- | --- |
| live | `--sessions`, one `portal_live.json` per session directory | the number that session published: `costs.net_realized` per account, `books[].realized` per book |
| replay | `<replay-dir>/index.json`, written by the replay beside its report | the replay's own per-day `pnl` per book |

`docs/replay-index.md` is the replay file's contract. The page never reads `report.md`: a regex over
a human-readable table is a wrong number waiting to happen, so where the shape it needs is not
produced yet, it says which field is missing instead.

Both date ends are selectable from the range bar under the title, and the range defaults to
everything on file: the two date inputs, a source switch, and presets for everything, the last 20,
60 and 250 sessions. The bar carries the session count and how many are on file, so a range that
covers part of the file says so without arithmetic. The range applies to
every row at once, and the header says how many sessions it covers: a comparison across different
periods is worse than no comparison.

What the server computes from the published per-day numbers, and the page does not:

* the range total, in dollars and in percent of the published starting capital;
* the running total per session and the worst drawdown of the range's own curve, with its peak and
  trough dates;
* the standard error of the mean daily result, its t-statistic, and the 95% band on the total,
  for the range and for the prefix a scrub lands on. Books
  are ranked only where their bands do not overlap; a group that overlaps shares one rank and is
  marked `tied`. Eight books over twenty sessions is a small sample, and a table that ranks them
  anyway invites a confident wrong conclusion;
* mean dollars at risk per trade, win rate and R totals, from the per-day sums;
* the real account against V0, session by session, because a gap that opens on one day points at an
  incident and a gap that widens every day points at a systematic difference;
* the near misses (six of seven, which condition stopped them, the biggest by rank) and the data
  behind each session (p95 over the entry window, untrusted minutes, feed, chain).

A session whose data was bad is marked on its row and in the strip, and a session that published no
quality facts is marked unknown rather than clean: otherwise a number earned on bad data sits in the
total as if it were earned.

## The holdout: the one thing this page refuses to draw

A holdout that has been looked at is not a holdout. If this dashboard will draw the holdout
sessions before the rules are frozen, the five-year number stops being a test of the rules and
becomes a backtest of a decision already made with the answer in view, and no later review gets it
back. That is not a mistake a person can notice and correct, so the page enforces the boundary
rather than trusting whoever opens it next to remember.

The boundary comes from the index itself, never from a flag: `holdout.start` is the first holdout
session, `holdout.end` is its last, and `holdout.rules_final` is the seal
(`docs/replay-index.md`). There is no server option that can move any of them, and
`tests/test_performance.py` asserts that no such option exists.

**The holdout is a window, not everything after a date.** Sessions before it are development and
draw. Sessions inside it are the holdout. Sessions after it are the live forward test, which is not
the holdout and draws: a page that withheld them would take the live book dark on its first real
day, and the forward test is the point of having one. A seal with a start and no end is open-ended,
which is what the sealed runs already carry; the page says which of the two it is reading.

What that means in practice:

* **while the seal says the rules are not final**, the sessions inside the window are left out of
  the range, the presets, the scrubber and the chart, and the page says how many and where. The
  header names the window and when the seal was recorded. A URL that asks for a range reaching into
  the window gets a page that says what was asked, where the window is, what to do about it, and
  nothing else: no chart, no ledger, no figures. A range wholly before the window, or wholly after
  it, draws normally.
* **a real index with no `holdout.start` is not drawn at all.** The page cannot find a line it was
  never told about, so it draws nothing and says which field is missing. A synthetic run is exempt:
  it is not a result and every screen says so.
* **once `rules_final` is true**, the whole file draws and the header says the holdout is shown and
  the rules are final, so nobody mistakes a post-hoc range for an out-of-sample one.
* **the live page honours the same seal.** A live session can fall inside the holdout window, so
  the live performance view reads the window from the replay's index and withholds exactly those
  sessions. The live page never takes a figure from that file, only the window it may not cross.
* **the live page does not fail closed when no seal is found, and says so.** A dashboard that goes
  dark whenever the replay directory is missing is worse than one that says it is unprotected, so
  the live page draws and puts "no seal found — not holdout-protected" where the seal line would be,
  with the path it looked in. That is the trade, made visible on the page rather than left in a
  report: the live source stays usable, and nobody can mistake it for a guarded one.
* **an opened holdout is drawn and named as opened.** When the seal records the holdout as opened,
  with a date and a reason, the page draws it and says, at the weight of a refusal: "The holdout
  was opened on <date> (rules frozen, looked once). The seal records one opening and the rules are
  unchanged since they were frozen, so this is the one out-of-sample measurement this holdout can
  give. Any setting changed after that date makes every figure from the boundary a backtest." The
  header reads "holdout opened — measured once" instead of "rules final", and "not verified" when
  the page cannot confirm that the rules the run used were compared to the sealed ones.

  The chart gives the window its x-space: the curve breaks across it, the band is drawn with its
  edge rules, and the axis labels no date inside it, so a withheld stretch cannot read as a
  straight line between the sessions on either side.

  The page states what the seal says and stops there. It does not call the number a test or a
  backtest on the reader's behalf: the seal proves one opening and an unchanged rules hash, which
  is enough to say the measurement was made once, not enough to know what was changed afterwards.
* **all three copies of the seal must agree.** The boundary lives at the top level of the index, in
  `meta.seal` (the replay's own block) and in the original `HOLDOUT-SEAL.json`. The original is
  the one at the data root (`<store>/HOLDOUT-SEAL.json`), read from `PORTAL_SEAL_DIR` when it is
  set; only when it is unset does the page look beside `index.json`, where older runs wrote it. The page reads all three and refuses to draw when any two disagree, when the seal file
  exists and the index carries no copy of it, or when the seal file records the holdout as opened
  while the index says the rules are not final. The two inside the index are both taken at build
  time, so a re-seal after the index was written leaves them agreeing with each other and both
  stale; the file is the copy everything else derives from, so it is the one that catches that.

A range that ends before the boundary renders exactly as it did before the guard existed, and so
does a range that starts after the window. That
matters as much as the refusal: a guard that breaks the working case gets removed by the next
person, and then there is no guard. `TestTheHoldoutBoundary` covers both halves.

The consequence, stated plainly: if the replay writes an index without `holdout.start`, or with a
seal that says the rules are final when they are not, this page will either draw nothing or draw the
holdout. The first is loud and safe. The second is the one thing here that a later fix cannot undo.

## The refresh model

The whole point of the thing. Two kinds of fact, and every card says which it is:

* **minute-close** - a fact about a completed minute. It changes when that minute closes. The
  candles, the conditions on the decision candle, the volume pane, the books, the funnel and the
  rejection counts are minute-close.
* **tick** - a fact about now. It changes on the cycle. The heartbeat, the marks and the ladder, the
  forming candle, the chain head, the fingerprint and the latency are tick.

Each card header carries, in this order: its own timestamp, its mode, and its freshness. A card whose
timestamp is older than its mode allows is marked `stale` in red. A card with no timestamp at all
says `no timestamp` in amber rather than showing a number as if it were current. A card whose fact is
deliberately about one named past minute (the seven conditions on the 09:43 candle) says
`fixed · 32 min ago` in neutral grey: it still shows its age, but it is not pretending to be late.

Two windows: `tick` cards go stale after 150 s, `minute` cards after 180 s, both overridable with
`portal.stale_after_sec` in `config.json`.

**The heartbeat rule is separate and stricter.** If the heartbeat is older than two minutes, the top
of every screen says so, in red, with the age: *THE ENGINE HAS NOT REPORTED FOR 4 minutes*. When the
market is closed the banner adds that a quiet engine is expected but the page is still not live.
There is no state in which the page looks alive while the engine is dead.

## Nothing invented

A field the payload does not carry is rendered as `missing` (amber, underlined, with the exact
payload path in its tooltip), never as `0` and never as `--` with a number behind it. A card with
nothing to show is replaced by a box that names the fields it needs. `snapshot.gaps` carries the same
list as data, and `tests/test_portal.py` asserts the rule.

The page computes no indicator. Bar colour, where to draw a level and a percentage of one published
number against another are the only arithmetic it does; a VWAP or an EMA9 the page worked out for
itself could disagree with the number the engine traded on, and a wrong number that looks plausible
is worse than a missing one.

Two things it does derive from the payload, and labels as such: the opening range is shaded from
`stock.opening_range`, and the bracket ladder is drawn from the position's own stop, mark and target.

## What the payload does not yet produce

Measured, not guessed: `python3 serve.py --fixture --check | jq .gaps` lists these from
the delivered Friday payload. Most of it the engine already records somewhere; `monday/portal.py`
does not publish it.

| screen | card | payload field it needs | where the engine already has it |
| --- | --- | --- | --- |
| dashboard | Account B | `accounts.B` | `accounts.py` keeps A and B; the Friday payload has one account |
| dashboard | The books | `books` (per book: entries, exits, realized), `paired` | `books.py`, `ledger.py`, `books.jsonl`, `paired.jsonl` |
| dashboard | Signal funnel | `funnel` (names scored, tradable, checks, all-seven, entries, passed over, minutes) | counts exist in the report; not in the payload |
| dashboard | Divergences | `divergences` | `accounts.py` collects them; not published |
| dashboard | Refused quotes | `refused_quotes` | `quotes.jsonl` |
| dashboard | per-account costs | `accounts.<X>.costs` | `report.py` computes them; the payload has one global `costs` |
| single stock | candles, opening range, ORH, VWAP, EMA9, entry marker | `stock.symbol`, `stock.candles[]`, `stock.opening_range`, `stock.orh`, `stock.vwap`, `stock.ema9`, `stock.entry` | `bars.jsonl` (190 x 390 rows a session) |
| single stock | the seven conditions | `stock.conditions[]` (id, label, value, pass), `stock.conditions_at` | `decisions.jsonl` carries the values per entry |
| single stock | volume pane | `stock.volume` (baseline, mult, series) | `vol_base` in `decisions.jsonl` |
| single stock | forming candle | `stock.forming` (at, o/h/l/c, closes_in_sec, ticks_last_minute, quote_age_sec) | the stream has it; nothing writes it to a file |
| single stock | what feeds this screen | `stock.sources[]` | not recorded anywhere |
| system | session facts | `session.opened`, `session.closed`, `session.flat_confirmed`, `session.positions`, `session.orders`, `session.minutes_evaluated` | `system.jsonl` events |
| system | data source detail | `data_source_info.*` (entitlement, stream, symbols, bars today, last message, path) | `system.jsonl`, `marketdata.py` |
| system | heartbeat detail | `heartbeat.json` (pid, restarts, lock, drops) | the engine writes `pid`, `feed_age_sec`, `chain_ok`; the rest it does not |
| system | engine fingerprint | `system.engine_fingerprint` (+ config_sha, rules_version, code_freeze, in_session_changes) | `state.json` `fingerprint`, `system.jsonl` `engine_fingerprint` |
| system | per-file chain manifest | `log/head.json` `files[]` (count, last hash) | Monday's `head.json` has it; Friday's carries the head only |
| system | timers, watchdog, backup | `system.timers[]` (at, what, result) | systemd units and timers; nothing reads them back |
| system | stream latency | `system.latency` (per minute p50/p95/max, warn ms, minutes over) | `state.json` `latency`, `system.jsonl` `latency` events |
| performance | percent of the range | `start_equity` (top level) or `accounts.<X>.start_equity` | the account's opening capital; the engine knows it and does not publish it |
| performance | R per session | `r_total` (account) and `books.<name>.r_total`, or `wins` for the win rate | `ledger.py` has the per-trade R; the payload publishes `realized` only |
| performance | mean $ at risk | `risk_sum` per book and per account | the per-trade risk is in the ledger; not published |
| performance | why we did not trade | `near_miss` (`six_of_seven`, `by_condition`, `top`) | the near-miss events the engine now writes |
| performance | data quality per session | `system.minutes_untrusted`, `system.latency.warn_ms` | `system.jsonl`; the payload publishes the per-minute samples only |

Publishing these is a change to `monday/portal.py` (and to Friday's `engine.py` payload builder),
which is the engine, so this delivery does not touch it. The portal will draw each one the moment the
field appears; `fixtures/portal_live.json` is the proof that it does.

## The fixture

`fixtures/index.json` is a synthetic replay grid, generated by `fixtures/make_replay_index.py`, and
exists for the same reason on the performance screen: eight curves on one axis, a comparison with
bands, a drawdown band, near misses and one bad-data session are code paths the live payload never
reaches. It carries `data_source: "synthetic"`, which is what makes the page shout that it is not a
result.

`fixtures/portal_live.json` is synthetic and exists for one reason: the candles, the ladder, the
volume pane, the latency bars and the per-file chain table are code paths the delivered payload never
reaches, and untested drawing code is how a dashboard ends up quietly wrong. It carries
`_fixture: true`; the server refuses to serve it without a red **FIXTURE DATA - NOT ENGINE OUTPUT**
banner at the top of every screen, and `fixtures/make_fixture.py` regenerates it deterministically.

The portal reads two files that are not the engine's:

* `<PORTAL_SERIES_DIR>/<day>.json` - its own running total, one point per payload minute.
* `<PORTAL_BROKER_FILE>` (default `<PORTAL_SERIES_DIR>/broker_orders.json`) - the stop and target
  resting at the broker, written by `broker_orders.py`. The engine's positions carry no bracket
  level, so without this file the positions table says "stop not published" and names the file it
  looked for. With it, each row shows the OCO legs' stop and target and says when they were read.
  The portal still makes no network call and holds no credential: the reader does, and it writes
  symbols and prices only.

`deploy/broker-orders.service` and `.timer` run the reader once a minute during the session. It
needs `/etc/paper-trading/broker-accounts.json` (0600, owned by the service user):

```
{"A": {"key_id": "...", "secret": "...", "base": "https://paper-api.alpaca.markets"},
 "B": {"key_id": "...", "secret": "...", "base": "https://paper-api.alpaca.markets"}}
```

The portal keeps one file of its own: `<PORTAL_SERIES_DIR>/<day>.json`, one point per payload
minute, the books card's running total. It is the only thing the portal writes, it is written
best-effort, and the shipped unit points it at a `StateDirectory` because the session home is
mounted read-only. A read-only or unwritable series directory makes the card say it could not
record the line, not draw an empty one.

`screenshots/fixture-*.png` are that payload, for the drawing check. The live-session screenshots
were removed before publication: they showed a real paper account's session, and the fixture is what
belongs in a repository.

## Tests

```
python3 -m unittest discover -s tests -v
```

Two checks run the shipped JavaScript under node instead of describing it: `tests/lede_check.js`
(the page's first sentence, which once printed a "(null)") and `tests/spark_check.js` (the books
card's running total, whose x axis follows the clock so a four-hour close does not draw as one more
equal step with a vertical spike at the edge). Both are run from the unittest suite, and both skip
with a clear message when node is not installed.

`tests/test_performance.py` covers the performance view: an empty source says so in words; a
declared book with no rows is missing, not zero; a book missing a session is counted, not filled in;
the range is the same range for every row; the drawdown is peak to trough; the band and t come from
the daily spread; overlapping bands are tied and separated ones are ranked; a non-SIP source is
marked synthetic; a bad-data session is marked and a silent one is unknown; the shipped fixture
draws every card and carries every declared book on every session.

It also pins the two things that could drift apart quietly. The scrubbed prefix a page asks for
(`upto`) must equal, field for field, a range that ends on the same day, so "as of 3 July" and "the
range to 3 July" can never disagree. And `validate_index` must refuse a file that drops a declared
book from a session, because a gap there turns the range mean into a subset mean while the page
still prints the session count.

**There is one `validate_index`, and this is it.** The command the runbook runs is the command the
tests run:

```
python3 serve.py --check-index /srv/paper/replay/index.json
```

Exit 0 means the page can draw the file; exit 1 means it cannot, and the JSON on stdout names every
error. It reads `HOLDOUT-SEAL.json` from the index's own directory, so the three copies are checked
together. It **errors** on a real index with no holdout block, and on any session inside the
holdout window while the seal does not say the rules are final: a run that traded through its own
holdout has spent it, and the page would refuse to draw those sessions anyway. Sessions after the
window are the forward test and are not an error. The replay side's own copy of this check is
deleted; its test runs this command, so there is no second implementation to drift from this one.

**The checker is stricter than the page, and that is deliberate.** The page will draw a file that
carries sessions inside the window: it withholds the window and says how many sessions it left out.
The checker calls that same file not a result, because a run that traded through its own holdout has
spent it, and the one place to say so is before the run is spent rather than after. Different
sentence, different audience: the page is read by whoever opens it, the checker by whoever is about
to run it.

`tests/test_portal.py` covers the session screens: a missing field never becomes a zero, including a
position with no unrealized figure, which would otherwise be counted as zero inside the account
total; an empty positions list is "flat", not missing; a non-loopback bind is refused unless it is
asked for, and the build slots are per response rather than per connection so a page cannot starve
itself; the
heartbeat rule stops the page; the replay clock pins; every card carries a mode and a timestamp;
neither the server nor the page reaches for anything external; the server refuses path traversal and
serves the snapshot with `no-store` and a self-only CSP; the fixture has no gaps; a delivered payload
reports exactly the gaps in the table above.

## Screenshots

`screenshots/` holds, at full page height:

* `fixture-dashboard.png`, `fixture-stock.png`, `fixture-system.png` - the synthetic fixture, so the
  candle chart, the ladders and the latency bars can be seen drawn.

`./shoot-all.sh` regenerates every picture in `screenshots/` from the synthetic fixture, with headless
Chrome. There is no real session in this tree and no picture of one.
`./shoot-perf.sh` regenerates the performance screenshots: live, the synthetic replay fixture, and a
box with no sessions and no replay yet, each at desktop and phone width. `./shoot-themes.sh` does the
same in both themes.
