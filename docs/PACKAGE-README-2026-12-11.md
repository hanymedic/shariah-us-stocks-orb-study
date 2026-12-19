# Paper trading experiment - complete package
Built 11 December 2026, 18:40 ET.

## What is in here

01-Statement/
  Full statement of the system, backend and frontend, 24 pages.
  The rules document is Appendix A of this PDF, reproduced in full.

02-Rules/
  04-rules-export-v1.14.pdf   The current approved rules document (14 pages).
  history/                    Every version issued today, v1.6 to v1.13, kept so each
                              change can be traced. v1.14 is the one that governs.

03-Universe/
  universe_v02_pool-190.csv   The approved 190-name pool, ranked by 20-session traded value.
  universe_v02_top100.csv     The 100 that may be traded, in rank order.
  universe_v02_dropped.csv    Every name the intersection dropped, with the rank it would
                              have taken, so the cut is visible rather than silent.
  UNIVERSE-V02.md             How it was built, with the source and date of each input.
  manifest_v02.json           Hashes, counts and the record of what was dropped.
  build_universe_v02.py       The script that produced the CSVs, so any number can be re-run.
  sources/                    The two input workbooks exactly as they were supplied.

04-Portal-Design/
  01-dashboard.png            Both accounts side by side, brackets drawn against price.
  02-single-stock.png         One-minute candles with the seven conditions annotated.
  03-system-integrity.png     Chain, fingerprint, timers, rejections, divergences.
  These are design renders, not a running system. Each carries a footer saying which
  numbers come from the recorded 11 December tape and which are sample.

05-Friday-Session/
  The audited session of Friday 11 December: engine.py, config, the log files, the
  reports, the replay harness and its results, and the chain proof.

06-Specification/
  v01-spec-2026-12-11.pdf     Your specification, the single authority for the experiment.

## Hashes

universe_v02_pool-190.csv   sha256 ef1a08c007f6fe901e31887cd2db1e57a01182c3b9ad53c169ff42d2f60a80e6
universe_v02_top100.csv     sha256 04fdac1faaf553a81792e30d6c7c50b92fdc45f2c9bae524e1a1565bc7722b8f

## What is deliberately not in here

- Monday's engine is not written. Part 2 of v1.14 is approved and not implemented,
  with one exception: the shadow book is built and passes in the replay harness.
- The portal is a design, not software that runs.
- The server is not bought and SIP is not active, so nothing here has touched a live
  feed. The ranking in 03-Universe is provisional until it is recomputed on SIP.
