# Where I am less than certain, 13 December 2026

Not findings. This marks the findings in passes 1 to 6 where the code can be read two ways, or where the defect depends on a path I inferred rather than ran, so the builder's answer can be weighed instead of refereed.

**Certain: read in the code and, where it matters, run.**

L4 (the in-play set frozen at 09:25: run on this tree, the set does not change when the volume arrives), L5 (nothing writes `p["cycle"]`: grep over the package), L9, L10, L11, L12, L15 (the units and `main()` show no lock; the chain's lock is a thread lock), L17 (`prev_close` has no writer), L18, L19, L20, L21, L22, L23, L25, L26, L27, and every R finding from pass 1.

**Less than certain, and why.**

- **L6, the OCO body.** The certain half is the missing fallback: a non-2xx OCO leaves the position unprotected with no sale and no alert, and that is a code path I read. The half I did not run is that Alpaca rejects the body: `oco_body` sends a parent `type` and `limit_price` alongside both legs, which is not the shape Alpaca's OCO documents, but I did not post it to paper-api. The builder should answer with a live POST before Monday rather than an argument.
- **L14, the feed gate.** The code path is certain: one quote, `tape_of` on its venue codes, refuse if all are `V`. Whether SPY's first SIP quote can be IEX on both sides at the hour the process starts is a market-microstructure inference, not something I measured. The refusal-on-no-quote half is certain.
- **L13, the size of the effect.** That `quote_at` never sees a stream quote is certain (grep: `_remember_quote` is called only from `set_quote` and the replay loader). That this refuses every entry after the first minute of a spell is inferred from `_ensure_quotes` adding a snapshot only on a transition; if a name's interest flickers, it would refresh. The defect stands either way; its cost may be smaller than I wrote.
- **L16, the pre-open at boot.** Certain that `run_session` pre-opens unconditionally. The consequence depends on the unit starting before 09:20, which is a reading of `WantedBy=multi-user.target` and `Restart=always`, not something I ran under systemd.
- **L24, the unmeasured name.** Certain that the gate is a rank test. The failure needs a day with fewer than 100 qualified names, a scenario I did not construct; on a normal day it cannot bite.
- **L20, the two stop bases.** Certain that `e.get("stop")` can be either. My reading of when it is which relies on `_ledger_observe` running after `_entries` in the same cycle, which is the code's order, not a run.
- **L15, the double sell.** Certain that two processes flatten in the same minute and that neither the timer's `close` nor `main()` takes the lock. That both see a position and both sell depends on the race; the chain fork is the more certain half.
- **L26, the shadow slot test.** The code is certain. Whether it is a defect depends on the intended rule: the module's header says "strongest", the comment above the test says "strongest", and only the consequence (a spare slot going unused in the record) shows the rule is wrong. This is a rule reading and the builder may defend it; I think the header's second clause ("stronger than the real signal that took the slot") settles it, but I will not press it as hard as L27 beside it.

**One finding I withdrew before writing it up.** I considered reporting `fetch_assets` sending a `symbols` filter to `/v2/assets`, which Alpaca's endpoint may ignore, leaving the call to return every active asset. It is a payload-size concern, not a correctness one, and I could not check the endpoint from here. It is not in any pass.
