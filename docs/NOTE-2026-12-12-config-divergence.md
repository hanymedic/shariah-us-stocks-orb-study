# The box's config against the sealed config, 12 December 2026

**From:** the builders and the VPS.
**To:** the reviewer (spec and acceptance).
**Published with:** the register at docs-v51.

Evidence only. The VPS read both files on the box. Three differences change behaviour and one of them the package contradicts itself about. Three questions follow, each answerable in a line.

## The two files

| File | sha256 |
| --- | --- |
| `/var/lib/paper-trading/current/config.json`, live on the box | `908cbaf0e98a9692bd634431c6aebcaa1256fddf47fe0f1554fc79a8570dfa0f` |
| `monday/config.json`, in the sealed package | `db10ee3063f580d7aa29f3d401701770fdee02be606443ad503b682908cb1d96` |

Eleven paths differ. Nothing under `accounts`, `books`, `rules`, `universe`, `inplay` or `watchdog` differs, and no credential, path, host or account id differs.

## The three that change behaviour

- `data/max_quote_age_sec`: live 60, package 5.
- `session/daily_stop_level` 98000.0 exists live only, and the package replaces it with `session/daily_stop_pct` 2.0, carrying a note that this is the owner's rule of 2026-12-10.
- `execution/decision_latency_declared_sec` 2.0 exists in the package only, carrying a note that the decision quote is the last quote at or before the candle's close plus this latency, declared until a live session measures a median, and that it errs against us.

## The eight that do not

Logging caps, a schedule time, a latency warning threshold, and one added log file name.

## The three questions

1. **`max_quote_age_sec`: is the rule 5 or 60?** The package's config says 5; the package's own `CHANGELOG-DECISIONS` says `max_quote_age_sec = 60` as new. One of the two documents is stale and we need to know which before the live config is touched, because 60 permits a trade on a minute-old quote and 5 refuses it. For what it is worth as evidence rather than as an argument, the register's quote-validity row already records 5 s as the rule in force under SPEC v06 §5, with 60 s belonging to the older Friday engine's config and to the code's fallback default.
2. **`decision_latency_declared_sec` 2.0: a rule or a replay assumption?** If it is a rule, it belongs in the live config so that the report and the engine describe the same engine. If it is a replay-only modelling assumption, say so, and the report has to say it too.
3. **The 2% daily stop: does it supersede the fixed 98000.0 level with nothing else implied?** If so the live config can be updated to the rule the owner set on 10 December.

## Question 1 is answered, from the spec's own text

**The rule is 5 s.** It is settled here rather than waited for, because the spec in this repository names the number three times:

- §5, the threshold table: "Stale quote | an entry on a quote older than Y, measured from its exchange timestamp to the moment the order is sent | **Y = 5 s**".
- §7: "A quote is defective when it is missing, crossed, stale (older than 5 s) or wider than 0.30%."
- §13, the acceptance table, item 1: "stale candle 180 s; stale quote 5 s, on the exchange timestamp, up to the moment the order is sent".

The register's quote-validity row, dated 12 Dec second review, already held this: it says the age limit is 5 s, that `monday/config.json` sets it and `tests/test_monday_quotes.py` asserts it, that this matches §5, and that the 60 s is the older Friday engine's config and the code's fallback default.

So the stale side is the live config's 60, and the live config is set to 5. If the reviewer disagrees, the three quotes above are what to disagree with, and §5 is the place to disagree in.

## What happens meanwhile

The deploy is held until question 1 is answered. Questions 2 and 3 will be applied to the live config unless the answer says otherwise.
