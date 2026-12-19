# -*- coding: utf-8 -*-
"""Build the v1.6 rules document: what the code does now, and what Monday's config will be.

v1.5 (13 pages, generated 16:04:58 ET from engine sha 68091323) was the rules set as it stood
during Friday's session. v1.6 keeps its content and adds the part that did not exist yet:

  Part 1  what the code does now, after the five audit fixes
  Part 2  what Monday's configuration will be, per his written approval, marked approved and not
          yet implemented
  Part 3  what the session did and did not prove

The rules, parameters and approvals are read from doc/rules_data.py, the single source the PDF and
the on-page rules block share. v1.6 amends one deviation and adds three, which are listed in the
change history rather than edited into the v1.5 source.
"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = "/downloads/trader"
sys.path.insert(0, os.path.join(BASE, "doc"))
sys.path.insert(0, BASE)

import rules_data as RD                      # noqa: E402

ET = ZoneInfo("America/New_York")
NOW = datetime.now(ET)
GEN = NOW.strftime("%Y-%m-%d %H:%M:%S ET")
OUT = os.path.join(BASE, "out")
REPORTS = os.path.join(BASE, "reports")
os.makedirs(OUT, exist_ok=True)
os.makedirs(REPORTS, exist_ok=True)


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


ENGINE_SHA = sha(os.path.join(BASE, "engine.py"))
ENGINE_LINES = sum(1 for _ in open(os.path.join(BASE, "engine.py")))
CONFIG_SHA = sha(os.path.join(BASE, "config.json"))

import engine                                # noqa: E402
CHAIN = engine.verify_report(os.path.join(BASE, "log"))
SUMMARY = json.load(open(os.path.join(OUT, "summary.json")))
VER = json.load(open(os.path.join(BASE, "doc", "rules_version.json")))
cfg = RD.cfg
st = RD.st

# ---------------------------------------------------------------- v1.6 amendments to the deviations
CHAIN_DEV = (
    "<b>The chain covered only part of the log until 13:29:40 ET, and until this fix the verifier could not "
    "tell.</b> Each file carried its own chain until then, so the head published on the page was the decisions "
    "chain alone. From 13:29:40 every append to every file advances one head. Until 11 Dec 2026 16:25 ET the "
    "verifier only walked pointers and hashed nothing, so an edited record still verified as intact. It now "
    "recomputes sha256(prev + record)[:16] for every record in every file and checks every link, so the 750 "
    "records written before the transition are certified by the same check as the 282 after it. The head and the "
    "count remain the external anchor: a deletion of the last record of a file other than the head's file leaves "
    "the remaining links intact, so both are published every cycle and in every report."
)
NEW_DEVS = [
    "<b>The replay harness is a broker replay, not a market replay.</b> It runs the full engine against scripted "
    "broker responses taken from the day (order statuses, fills, cancels, snapshots and bars) and it covers the "
    "15:50 flatten, partial-fill settlement, cancel-then-sell, the quote-validity gate, a 7/7 entry and a 6/7 "
    "rejection. It does not re-derive the day's decisions, because the engine does not record every snapshot and "
    "bar it saw. Recording those per cycle is a Monday build item. Until then the harness pins execution "
    "behaviour, which is where both losses came from, and it cannot detect a change in signal quality.",
    "<b>Four of the five audit defects were reporting defects.</b> The verifier hashed nothing, the summary "
    "counters came from state instead of the log, the CSV and the report dropped the invalid-quote "
    "classification, and the report did not state the chain head. None of them changed a trade. The fifth, the "
    "lesson behind the 15:50 defect, is the harness: the flatten path had never been run before the market ran it.",
    "<b>The live portal payload still counts rejections from state.</b> The engine keeps its in-memory tally for "
    "the payload; the report and the summary now derive every counter from the log and reconcile the two line by "
    "line. Until the payload reads the log too, a drift like today's cooldown counter would show on the live page "
    "before it shows in the report.",
]

# ---------------------------------------------------------------- Part 2 content
MONDAY = [
    ("Remove the VWAP trend exit", "rule 20",
     "A position then exits only at its stop, its target, or the 15:50 flat. The exit block loses its fourth branch.",
     "Not implemented. The branch is still live in engine.py and is exercised by the harness as <i>trend</i>."),
    ("Keep the 30-minute cooldown after any real exit", "rule 23",
     "Unchanged: a stock that exited cannot be re-entered for 30 minutes. It blocked one real entry today "
     "(NFLX at 11:30:47 ET) and that rejection is now counted as 1 in the report.",
     "Already live. Nothing to build."),
    ("Keep the ask-above-opening-range-high condition", "inside rule 7, condition 1",
     "Condition 1 keeps requiring both the candle close above the range high and the current ask still above it.",
     "Already live. Nothing to build."),
    ("Anchor stop and target on the decision ask, and send them as a bracket with the entry", "rule 34, new",
     "The two levels are computed before the order from the ask, and travel with the entry order so the broker "
     "holds them from the moment the entry fills. Design in section 2.2.",
     "Not implemented. Today the levels are computed from the ask and enforced by the engine's own quote checks."),
    ("Keep the 98% cash guard", "rule 33", "Unchanged: notional is capped at 98% of available cash.",
     "Already live. Nothing to build."),
    ("Keep completed candles only", "rule 5", "Unchanged: a bar counts only once it is more than 60 seconds old.",
     "Already live. Nothing to build."),
    ("Keep the halt to the end of the day", "rule 4",
     "Unchanged: once the daily stop is hit the flag stays set and blocks every entry until the next session.",
     "Already live. Nothing to build."),
    ("Market orders for entry only, with bracket exits", "rules 21 and 36, amended",
     "Entries stay market, day TIF, extended hours off. Exits stop being market orders sent by the engine: they "
     "become the resting stop and take-profit legs the broker holds. The 15:50 flatten stays a market order, "
     "because it is a forced close and not a level exit.",
     "Not implemented. Every exit today was a market order sent by the engine."),
    ("Keep skipping a symbol with a working order, alongside the partial-fill fix", "rule 16",
     "A working sell still makes the exit skip the symbol; a working buy is cancelled, confirmed and settled on "
     "the quantity actually held, and the exit then sells that quantity.",
     "Already live since 13:21:40 ET, and now covered by the harness."),
    ("Replace the five-minute decision clock with a websocket process", "deviation 1, removed",
     "Every closed one-minute candle is scored instead of one in five. Design in section 2.3.",
     "Not implemented. Today's clock is the agent's five-minute wake schedule."),
]

BRACKET_CONSTRAINTS = [
    ("Both legs are mandatory",
     "take_profit.limit_price and stop_loss.stop_price must both be present, and for a buy the take-profit must "
     "sit above the stop. Source: Alpaca, Placing Orders, bracket order details."),
    ("Day or GTC, and never extended hours",
     "time_in_force must be day or gtc; extended_hours must be false or omitted. Day is what this engine uses, so "
     "a resting leg cannot outlive the session."),
    ("The legs only exist after the entry fills completely",
     "A partially filled entry activates nothing. That is the AVGO case of 13:18 today, which is why the "
     "partial-fill settlement stays."),
    ("One cancel ends the group",
     "Cancelling any order in the group cancels the others, and each leg is reported as an independent order "
     "unless nested=true is passed. The flatten can therefore cancel the parent and confirm both legs."),
    ("A partial take-profit resizes the stop",
     "If the take-profit fills partially, the stop-loss leg is adjusted to the remaining quantity. The engine "
     "should read that adjustment rather than assume the original size."),
    ("The stop price must clear the base price by a cent",
     "For a sell stop-loss the stop must be at least $0.01 below the base price, which for a market entry is the "
     "market price at submission. A 0.65% stop satisfies this except in a violent gap, where the order can be "
     "rejected."),
    ("Corporate actions are not adjusted",
     "Every order in the group carries DNR/DNC, so a dividend or split will not move the levels. A position held "
     "through an event needs the levels re-derived by hand."),
    ("Fast markets can fill both legs",
     "Alpaca states that in extremely volatile conditions both exit orders may fill before the cancellation lands. "
     "The engine must therefore never assume a flat position from a single leg fill; it reconciles the position."),
]

TRIGGER_NOTE = (
    "The reason brackets change the outcome, rather than just the plumbing: Alpaca triggers a stop-loss sell on a "
    "valid trade at or below the stop price, not on a bid. An Alpaca staff answer on the forum describes the "
    "trade conditions that are excluded and notes that paper trading applies exactly those rules, while live "
    "orders go to execution partners who may add a further constraint (the trade must sit inside the NBBO, or two "
    "consecutive trades). Both of today's quote artifacts - META on a bid of 680.00 with the last trade at 682.51, "
    "AVGO on a bid of 342.57 with the last trade near 350.70 - are cases where no trade reached the level. Under a "
    "bracket, neither would have triggered. Source: forum.alpaca.markets thread \"When is a stop order "
    "triggered?\", Alpaca staff reply, 24 June 2021, and the bracket section of docs.alpaca.markets/us/docs/"
    "orders-at-alpaca."
)

WEBSOCKET = [
    ("What it is",
     "One long-running process subscribed to Alpaca's market data websocket, acting on each closed one-minute "
     "bar for the ten names plus QQQ, instead of the agent running a cycle every five minutes."),
    ("The feed",
     "wss://stream.data.alpaca.markets/v2/iex on the free Basic plan, or /v2/sip for the consolidated tape. The "
     "bars channel emits each minute's aggregate right after the minute mark, and it excludes the trade "
     "conditions Alpaca documents for minute bars. Basic allows 30 websocket symbols and eleven are needed; SIP "
     "needs Algo Trader Plus at $99 a month. Source: docs.alpaca.markets/us/docs/real-time-stock-pricing-data and "
     "docs.alpaca.markets/us/docs/about-market-data-api."),
    ("Shared condition code, not a copy",
     "compute_signal, the seven conditions, the labels and the level arithmetic move into one module that both "
     "the engine and the service import. The service may not carry its own copy: the seven conditions and the "
     "spread cap must be the same objects, or the two will drift the first time one is edited."),
    ("What it needs to run",
     "A host that stays up through the session (a small VPS, supervised so it restarts), the paper API keys, the "
     "same state and log directory, and the same flock as the engine so the two can never act at once. "
     "Recommended split: the service is the only runner during the session; the engine keeps the pre-open "
     "reconciliation and the 15:50 close-out, which is where a deterministic, scheduled action is safer than a "
     "stream."),
    ("What it costs",
     "$99 a month for Algo Trader Plus if the consolidated tape is wanted; nothing for the IEX feed on the "
     "current plan. Hosting is roughly $5-20 a month for a small VPS. There is no per-message charge. Paper "
     "trading itself is free."),
    ("What it changes about risk",
     "An unattended process placing orders is a different risk class from an agent acting on wakes: nobody is "
     "watching each decision. So it ships with a kill switch (a file or environment flag checked before every "
     "order), paper credentials only until he says otherwise, the same daily stop and halt logic, and it goes "
     "live only after the replay harness covers every path it can take."),
]

PROOF = [
    ("One real target exit.", "NFLX at 11:30:27 ET, 60.94 target, filled 61.04, +292.16 gross."),
    ("Zero real stop exits.", "Both stop-labelled exits were quote artifacts: META filled 1.69 above its 680.44 "
     "stop on a bid of 680.00 while the last trade was 682.51, and AVGO filled 9.08 above its 348.72 stop on a bid "
     "of 342.57 while the last trade was near 350.70."),
    ("Two quote artifacts.", "As above. They are real trades with real P&L; they are not evidence that the stop "
     "works, and they should not be counted as stops in any later reading of this session."),
    ("One flat-rule exit.", "MSFT at 15:50:54 ET, 440.49, -31.55, on the rule that closes everything before the "
     "close."),
    ("So: no evidence about the strategy either way.",
     "Four closed trades, three of them not level exits, eight executions, one session, 21.9% average deployment. "
     "A 50% win rate on four trades is noise. What the day does support is narrower and real: the plumbing ran "
     "end to end for 113 cycles and finished flat, the log verifies record by record, and every failure the day "
     "produced was in the exit path - two quote artifacts, one lost fill, one unhandled partial."),
]

FIXES = [
    ("1", "The verifier now recomputes every hash",
     "verify_chain hashes each record again - sha256(prev + record)[:16], exactly as the writer does - compares it "
     "with the hash stored, and then checks every link, including per-file predecessor links for the records "
     "written before the chain was unified. On the first mismatch it reports the file, the line, the stored hash "
     "and the recomputed one. Proof: one character changed in the META exit record's reason (680.00 to 680.09) - "
     "the old verifier still reported 282 records verified, the new one fails on decisions.jsonl line 5 with both "
     "hashes. A deleted record and a head pointing at an older record are caught too.",
     "harness/prove_chain.py, harness/out/chain_proof.json"),
    ("2", "Every summary counter is derived from the log",
     "logcounts.py reads rejections.jsonl and counts each condition; report.py uses it for summary.json and for "
     "the report table, and reconciles the result against state.json line by line. The cooldown counter that said "
     "0 now says 1 (NFLX, 11:30:47 ET) and the total moves from 2230 to 2231. Every other counter agreed.",
     "out/summary.json, reports/01-end-of-day-report.md"),
    ("3", "Every exit carries its classification",
     "exits.py classifies each exit as target, stop, invalid-quote or time from the record itself, and both "
     "trades.csv and the report read it from that one function, so they cannot disagree. META and AVGO are "
     "invalid-quote, not stops. The CSV also carries the level, the reason as recorded and the evidence for the "
     "call. The engine now writes the classification at the source, at exit time.",
     "out/trades.csv, reports/01-end-of-day-report.md"),
    ("4", "The report states the final chain head itself",
     "The report's Log integrity section carries the head 4130e7c91465397c and 282 records in the head chain, "
     "1032 records across all six files, the verification method and its limits, and a line stating that the 279 "
     "records and head 420653d7 quoted in the chat message were a mid-session snapshot.",
     "reports/01-end-of-day-report.md"),
    ("5", "A replay harness that runs the full engine",
     "harness/replay.py builds a throwaway session, replaces the HTTP layer with a scripted broker, fixes the "
     "clock and calls the real engine.main(). Seven scenarios run on every change: the 15:50 flatten with a "
     "cancel that returns filled, partial-fill settlement, cancel-then-sell, the quote-validity gate both ways, a "
     "7/7 entry and a 6/7 rejection. Every run also verifies the chain of the logs it just produced. It is the "
     "gate: a path that has not passed here does not go live.",
     "harness/run_all.py, harness/out/replay_results.json"),
]


def esc(s):
    return str(s)


def h_rule(r):
    sec, label, desc, anchor, nth, prov, why = r
    badge = ("<span class='b spec'>his specification</span>" if prov == "spec"
             else "<span class='b eng'>engine choice</span>")
    why_html = "<div class='why'>%s</div>" % why if why else ""
    return ("<div class='rule'><div class='rt'><span class='rl'>%s</span> %s <code>%s</code></div>"
            "<div class='rd'>%s</div>%s</div>" % (label, badge, anchor, desc, why_html))


def build_html():
    parts = []
    A = parts.append

    A("""<!doctype html><html><head><meta charset="utf-8"><style>
    @page { size: A4; margin: 16mm 14mm 18mm 14mm; }
    body { font-family: "DejaVu Sans", Arial, sans-serif; font-size: 9.6pt; color: #111; line-height: 1.45; }
    h1 { font-size: 19pt; margin: 0 0 2mm 0; }
    h2 { font-size: 13.5pt; margin: 8mm 0 2mm 0; padding-bottom: 1mm; border-bottom: 1.2px solid #333; }
    h3 { font-size: 11pt; margin: 5mm 0 1.5mm 0; }
    h4 { font-size: 10pt; margin: 4mm 0 1mm 0; }
    .sub { color: #555; font-size: 9pt; margin: 0 0 4mm 0; }
    table { border-collapse: collapse; width: 100%; margin: 2mm 0 4mm 0; font-size: 8.8pt; }
    th, td { border: 1px solid #bbb; padding: 1.4mm 2mm; vertical-align: top; text-align: left; }
    th { background: #eee; font-weight: bold; }
    code { font-family: "DejaVu Sans Mono", monospace; font-size: 8.2pt; color: #444; }
    .rule { border-left: 2px solid #ddd; padding: 1mm 0 1mm 3mm; margin: 0 0 2.4mm 0; page-break-inside: avoid; }
    .rt { font-weight: bold; font-size: 9.6pt; }
    .rl { }
    .rd { margin-top: .6mm; }
    .why { color: #555; font-size: 8.8pt; margin-top: .6mm; }
    .b { font-size: 7.4pt; padding: .3mm 1.4mm; border-radius: 2px; font-weight: normal; }
    .b.spec { background: #dff0d8; border: 1px solid #b7d8a8; }
    .b.eng { background: #e8eef7; border: 1px solid #b9cbe4; }
    .box { border: 1px solid #999; background: #fafafa; padding: 2.5mm 3mm; margin: 3mm 0; }
    .warn { border-left: 3px solid #b33; background: #fdf3f3; padding: 2mm 3mm; margin: 3mm 0; }
    .ok { border-left: 3px solid #2a7; background: #f2faf5; padding: 2mm 3mm; margin: 3mm 0; }
    .mono { font-family: "DejaVu Sans Mono", monospace; }
    ul { margin: 1mm 0 3mm 5mm; padding: 0; } li { margin-bottom: 1.2mm; }
    .pb { page-break-before: always; }
    .kv td:first-child { width: 34%; font-weight: bold; background: #f7f7f7; }
    </style></head><body>""")

    # ---- header
    A("<h1>Rules export v1.6</h1>")
    A("<p class='sub'>Paper session, Friday 11 December 2026, Alpaca paper account, $100,000 virtual. "
      "Generated %s. engine.py sha256 <span class='mono'>%s</span> (%d lines). config.json sha256 "
      "<span class='mono'>%s</span>.</p>" % (GEN, ENGINE_SHA, ENGINE_LINES, CONFIG_SHA[:16]))
    A("<p class='sub'>Chain at generation: head <span class='mono'>%s</span>, %d records in the head chain, "
      "%d across all six log files, verified by recomputing every hash. This document supersedes v1.5 "
      "(generated 16:04:58 ET from engine sha 68091323) and carries two parts that must not be read as one: "
      "<b>Part 1 is what the code does now</b>. <b>Part 2 is what Monday's configuration will be</b>, approved "
      "by him in writing and not yet implemented.</p>"
      % (CHAIN["head"], CHAIN["records_in_head_chain"], CHAIN["total_records"]))

    A("<div class='box'><b>How to read this.</b> A rule marked <span class='b spec'>his specification</span> is "
      "his; a rule marked <span class='b eng'>engine choice</span> is the engine's, made to fill a gap his "
      "specification left open. Part 1 describes code that ran. Part 2 describes decisions that have not been "
      "built, and nothing in it is live.</div>")

    A("<table class='kv'><tr><td>Part 1</td><td>What the code does now: 25 parameters, 41 rules in "
      "evaluation order, the state this document was generated against, the change history including today's "
      "five fixes, and the deviations that remain.</td></tr>"
      "<tr><td>Part 2</td><td>What Monday's configuration will be, approved in writing and not implemented: the "
      "removals and keeps, bracket orders at Alpaca, and the websocket process.</td></tr>"
      "<tr><td>Part 3</td><td>What today proved, and what it did not.</td></tr></table>")

    # ---- PART 1
    A("<h2>Part 1. What the code does now</h2>")
    A("<p class='sub'>After the five fixes made after the close on 11 December 2026. This part is the authority "
      "for what a cycle does today.</p>")

    A("<h3>1.1 Every parameter and its value</h3>")
    A("<table><tr><th style='width:26%'>Parameter</th><th style='width:44%'>Value</th>"
      "<th style='width:14%'>Provenance</th><th style='width:16%'>Where</th></tr>")
    for name, val, prov, where in RD.PARAMS:
        A("<tr><td>%s</td><td>%s</td><td>%s</td><td><code>%s</code></td></tr>"
          % (name, val, "his" if prov == "spec" else "engine", where))
    A("</table>")

    A("<h3>1.2 Every rule, in the order the code evaluates them</h3>")
    cur = None
    for r in RD.R:
        if r[0] != cur:
            cur = r[0]
            A("<h4>%s</h4>" % RD.SEC[cur])
        A(h_rule(r))

    A("<h3 class='pb'>1.3 The state this document was generated against</h3>")
    A("<table class='kv'>")
    for k, v in [
        ("Final equity", "$%s" % format(SUMMARY["final_equity"], ",.2f")),
        ("Return", "%+.2f%%" % SUMMARY["return_pct"]),
        ("Closed trades", "%d" % SUMMARY["closed_trades"]),
        ("Exits by classification", "target %d, stop %d, invalid-quote %d, time %d" % (
            SUMMARY["exits_by_classification"]["target"], SUMMARY["exits_by_classification"]["stop"],
            SUMMARY["exits_by_classification"]["invalid-quote"], SUMMARY["exits_by_classification"]["time"])),
        ("Executions", "%d" % SUMMARY["executions"]),
        ("Commission / modelled slippage", "$%.2f / $%.2f" % (SUMMARY["commission_usd"],
                                                             SUMMARY["modelled_slippage_usd"])),
        ("Signals checked / rejected", "%d / %d" % (SUMMARY["signals_checked"], SUMMARY["signals_rejected"])),
        ("Condition failures", "%d" % SUMMARY["rejections_total"]),
        ("Chain head", "<span class='mono'>%s</span>" % CHAIN["head"]),
        ("Records", "%d in the head chain, %d in all files" % (CHAIN["records_in_head_chain"],
                                                               CHAIN["total_records"])),
    ]:
        A("<tr><td>%s</td><td>%s</td></tr>" % (k, v))
    A("</table>")

    A("<h3>1.4 Change history</h3>")
    A("<h4>Version history</h4><table><tr><th>Version</th><th>Generated</th><th>engine.py sha256</th>"
      "<th>What changed</th></tr>")
    for h in VER.get("history", []):
        A("<tr><td>%s</td><td>%s</td><td><code>%s</code></td><td>%s</td></tr>"
          % (h.get("version"), h.get("at"), (h.get("engine_sha") or "")[:16], h.get("what")))
    A("<tr><td><b>v1.6</b></td><td>%s</td><td><code>%s</code></td><td>%s</td></tr>"
      % (GEN, ENGINE_SHA[:16],
         "The five post-close fixes (section 1.5), the two parts of this document separated, Monday's approved "
         "configuration added as Part 2. One deviation amended and three added."))
    A("</table>")

    A("<h4>Rule changes during the session</h4><table><tr><th>Time</th><th>Change</th><th>Reason</th>"
      "<th>Effect</th></tr>")
    for c in (st.get("rule_changes") or []):
        A("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
          % (c.get("at"), c.get("change"), c.get("reason"), c.get("effect")))
    A("</table>")

    A("<h3>1.5 The five fixes made after the close</h3>")
    A("<table><tr><th style='width:4%'>#</th><th style='width:26%'>Fix</th><th style='width:52%'>What changed</th>"
      "<th style='width:18%'>Evidence</th></tr>")
    for num, name, what, ev in FIXES:
        A("<tr><td>%s</td><td>%s</td><td>%s</td><td><code>%s</code></td></tr>" % (num, name, what, ev))
    A("</table>")

    A("<h3>1.6 Deviations that remain</h3>")
    A("<p class='sub'>Deviation 11 is amended in v1.6 and 12 to 14 are new; the rest are as v1.5 published them."
      "</p><ul>")
    for i, d in enumerate(RD.devs, 1):
        text = CHAIN_DEV if i == 11 else d
        A("<li><b>(%d)</b> %s</li>" % (i, text))
    for i, d in enumerate(NEW_DEVS, len(RD.devs) + 1):
        A("<li><b>(%d)</b> %s</li>" % (i, d))
    A("</ul>")

    # ---- PART 2
    A("<h2 class='pb'>Part 2. What Monday's configuration will be</h2>")
    A("<div class='warn'><b>Approved, not implemented.</b> Every item below is his written decision. None of it "
      "is in the code yet. Nothing here changes what the engine does until it is built and passes the replay "
      "harness, and the bracket and websocket designs are for his review before any code is written.</div>")

    A("<h3>2.1 The removals and keeps, item by item</h3>")
    A("<table><tr><th style='width:24%'>Decision</th><th style='width:12%'>Rule</th><th style='width:38%'>What it "
      "means</th><th style='width:26%'>Status</th></tr>")
    for name, rule, meaning, status in MONDAY:
        A("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (name, rule, meaning, status))
    A("</table>")

    A("<h3>2.2 Bracket orders at Alpaca</h3>")
    A("<p>The entry order is submitted as one bracket: a market buy with take_profit.limit_price at the decision "
      "ask plus 1.30% and stop_loss.stop_price at the decision ask minus 0.65%. Both levels are computed before "
      "the order, exactly as they are today, and travel with it.</p>")
    A("<table><tr><th style='width:26%'>Constraint</th><th style='width:74%'>What it means for this engine</th>"
      "</tr>")
    for k, v in BRACKET_CONSTRAINTS:
        A("<tr><td>%s</td><td>%s</td></tr>" % (k, v))
    A("</table>")
    A("<div class='ok'>%s</div>" % TRIGGER_NOTE)

    A("<h4>How the levels get logged before submission</h4>")
    A("<p>The entry decision record already carries stop_loss and take_profit before any order is posted, and the "
      "replay harness asserts that ordering. For a bracket it gains: the order class, both leg prices as "
      "submitted, the client_order_id, and - once the broker answers - the parent order id and the ids of both "
      "legs. A rejected bracket is still a logged decision with its levels, so a rejection can be audited the "
      "same way a fill can. Each later change of state on a leg (working, filled, cancelled, resized) is written "
      "to the log as its own record, keyed by the leg's order id, so the CSV and the report can reconstruct which "
      "leg closed the position without reading the broker.</p>")

    A("<h4>How fills get reconciled when the engine is not running</h4>")
    A("<p>A bracket fills without a cycle: the broker holds both legs and one of them can execute at any moment. "
      "So the engine stops treating its own cycle as the source of truth for exits. On every cycle, and on every "
      "trade event from the websocket, it reads the broker's orders and positions and adopts them: a filled leg "
      "becomes an execution with the broker's filled_avg_price, the entry is closed against it, the sibling leg is "
      "confirmed cancelled (the broker cancels it when one leg fills), the classification is read from which leg "
      "fired - stop, target - and the no-re-entry rule and the cooldown run off that. If both legs filled in a "
      "fast market, the reconciliation must show a position that went past flat and stop, rather than netting it "
      "silently. This is the same reconciliation path that already exists for pending orders, extended to cover "
      "the case where the engine did not send the order that filled.</p>")

    A("<h4>What the 15:50 flatten must do about resting legs</h4>")
    A("<p>The flatten cannot simply sell the position: the resting legs are live orders on the same shares and "
      "would either double-sell or be rejected. In order: cancel the parent group, which by Alpaca's rule cancels "
      "both legs; confirm each leg's terminal status; re-read the position; then sell what is actually held with a "
      "market order. If a leg filled while the cancel was in flight, that fill is the exit and is recorded as one, "
      "which is the case the harness now covers - the defect that lost the MSFT exit at 15:50:54 today. A "
      "position must never be carried overnight and a leg must never be left resting into the close; day TIF "
      "expires the legs at the close, which is a backstop and not a plan.</p>")

    A("<h3>2.3 A server-side process on the websocket</h3>")
    A("<table><tr><th style='width:24%'>Question</th><th style='width:76%'>Answer</th></tr>")
    for k, v in WEBSOCKET:
        A("<tr><td>%s</td><td>%s</td></tr>" % (k, v))
    A("</table>")
    A("<div class='box'><b>The one design rule that matters.</b> The service and the engine must import the same "
      "condition code. Two copies of seven conditions is how a strategy quietly becomes two strategies, and the "
      "harness can only protect the one it runs. The refactor into a shared module is the first task, and it is "
      "behaviour-neutral: the harness proves the engine still produces the same signals afterwards.</div>")

    A("<h3>2.4 What must pass before any of this goes live</h3>")
    A("<ul>")
    A("<li>The replay harness must cover every new path: bracket submission with both legs, a leg filling with the "
      "engine idle, the flatten cancelling a parent group, a rejected bracket, and a partial take-profit resizing "
      "the stop. A path that has not passed does not go live - that is the lesson of the 15:50 defect.</li>")
    A("<li>The shared condition module must pass the harness unchanged before the websocket process is switched "
      "on, so a signal regression is separated from an execution regression.</li>")
    A("<li>The engine must record every snapshot and bar it acts on, per cycle, so the harness can replay a "
      "session's market data and not only its broker responses.</li>")
    A("<li>Paper only, with a kill switch, until he says otherwise. No order is placed on the Alpaca account by "
      "this work.</li>")
    A("</ul>")

    # ---- PART 3
    A("<h2 class='pb'>Part 3. What today proved, and what it did not</h2>")
    A("<table><tr><th style='width:28%'>Finding</th><th style='width:72%'>Detail</th></tr>")
    for k, v in PROOF:
        A("<tr><td>%s</td><td>%s</td></tr>" % (k, v))
    A("</table>")
    A("<div class='warn'><b>Read the day this way.</b> One real target exit and zero real stop exits means the "
      "session produced no test of the stop at all. The two exits that looked like stops were quote artifacts, and "
      "the engine's own wording called them stops until today's fix. Any conclusion about whether a 0.65% stop is "
      "right, or about the seven conditions as a set, needs sessions where the exits are real level exits.</div>")

    A("<h2>Sources</h2><ul>")
    A("<li>Alpaca, Placing Orders: bracket, OCO and OTO orders and their constraints - "
      "https://docs.alpaca.markets/us/docs/orders-at-alpaca</li>")
    A("<li>Alpaca, Real-time Stock Data: websocket feeds, channels and minute bars - "
      "https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data</li>")
    A("<li>Alpaca, About Market Data API: Basic against Algo Trader Plus, $99 a month - "
      "https://docs.alpaca.markets/us/docs/about-market-data-api</li>")
    A("<li>Alpaca forum, \"When is a stop order triggered?\": a stop-loss sell triggers on a valid trade, not a "
      "quote; staff reply 24 June 2021 - https://forum.alpaca.markets/t/when-is-a-stop-order-triggered/6022</li>")
    A("<li>Session evidence: log/decisions.jsonl, log/fills.jsonl, log/rejections.jsonl, log/quotes.jsonl, "
      "log/equity.jsonl, log/head.json; out/summary.json; out/trades.csv; harness/out/chain_proof.json; "
      "harness/out/replay_results.json</li>")
    A("</ul>")
    A("</body></html>")
    return "\n".join(parts)


def build_markdown():
    L = []
    a = L.append
    a("# Rules export v1.6")
    a("")
    a("Paper session, Friday 11 December 2026, Alpaca paper account, $100,000 virtual. Generated %s. "
      "engine.py sha256 `%s` (%d lines)." % (GEN, ENGINE_SHA, ENGINE_LINES))
    a("")
    a("Chain at generation: head `%s`, %d records in the head chain, %d across all six log files, verified by "
      "recomputing every hash." % (CHAIN["head"], CHAIN["records_in_head_chain"], CHAIN["total_records"]))
    a("")
    a("**Part 1 is what the code does now. Part 2 is what Monday's configuration will be, approved and not yet "
      "implemented.**")
    a("")
    a("## Part 1. What the code does now")
    a("")
    a("### 1.1 Parameters")
    a("")
    a("| Parameter | Value | Provenance | Where |")
    a("| --- | --- | --- | --- |")
    for name, val, prov, where in RD.PARAMS:
        clean = str(val).replace("<br>", " ").replace("<br/>", " ")
        import re as _re
        clean = _re.sub(r"<[^>]+>", "", clean)
        a("| %s | %s | %s | %s |" % (name, clean, "his" if prov == "spec" else "engine", where))
    a("")
    a("### 1.2 Rules in evaluation order")
    a("")
    cur = None
    for r in RD.R:
        sec, label, desc, anchor, nth, prov, why = r
        if sec != cur:
            cur = sec
            a("")
            a("#### %s" % RD.SEC[sec])
            a("")
        a("**%s** (%s, `%s`)  " % (label, "his specification" if prov == "spec" else "engine choice", anchor))
        a(desc)
        if why:
            a("")
            a("_%s_" % why)
        a("")
    a("### 1.3 State at generation")
    a("")
    a("| | |")
    a("| --- | --- |")
    a("| Final equity | $%s |" % format(SUMMARY["final_equity"], ",.2f"))
    a("| Return | %+.2f%% |" % SUMMARY["return_pct"])
    a("| Closed trades | %d |" % SUMMARY["closed_trades"])
    a("| Exits by classification | target %d, stop %d, invalid-quote %d, time %d |" % (
        SUMMARY["exits_by_classification"]["target"], SUMMARY["exits_by_classification"]["stop"],
        SUMMARY["exits_by_classification"]["invalid-quote"], SUMMARY["exits_by_classification"]["time"]))
    a("| Signals checked / rejected | %d / %d |" % (SUMMARY["signals_checked"], SUMMARY["signals_rejected"]))
    a("| Condition failures | %d |" % SUMMARY["rejections_total"])
    a("| Chain head | `%s` |" % CHAIN["head"])
    a("")
    a("### 1.4 Change history")
    a("")
    a("| Version | Generated | engine sha | What changed |")
    a("| --- | --- | --- | --- |")
    for h in VER.get("history", []):
        a("| %s | %s | `%s` | %s |" % (h.get("version"), h.get("at"), (h.get("engine_sha") or "")[:16],
                                       h.get("what")))
    a("| **v1.6** | %s | `%s` | The five post-close fixes, the two parts separated, Monday's approved "
      "configuration added. One deviation amended, three added. |" % (GEN, ENGINE_SHA[:16]))
    a("")
    a("Rule changes during the session:")
    a("")
    for c in (st.get("rule_changes") or []):
        a("- %s: %s. Reason: %s. Effect: %s" % (c.get("at"), c.get("change"), c.get("reason"), c.get("effect")))
    a("")
    a("### 1.5 The five fixes made after the close")
    a("")
    for num, name, what, ev in FIXES:
        a("**%s. %s.** %s  " % (num, name, what))
        a("Evidence: `%s`" % ev)
        a("")
    a("### 1.6 Deviations that remain")
    a("")
    for i, d in enumerate(RD.devs, 1):
        a("%d. %s" % (i, CHAIN_DEV if i == 11 else d))
    for i, d in enumerate(NEW_DEVS, len(RD.devs) + 1):
        a("%d. %s" % (i, d))
    a("")
    a("## Part 2. What Monday's configuration will be")
    a("")
    a("**Approved, not implemented.** None of this is in the code.")
    a("")
    a("### 2.1 Removals and keeps")
    a("")
    a("| Decision | Rule | What it means | Status |")
    a("| --- | --- | --- | --- |")
    for name, rule, meaning, status in MONDAY:
        a("| %s | %s | %s | %s |" % (name, rule, meaning, status))
    a("")
    a("### 2.2 Bracket orders at Alpaca")
    a("")
    for k, v in BRACKET_CONSTRAINTS:
        a("- **%s.** %s" % (k, v))
    a("")
    a(TRIGGER_NOTE)
    a("")
    a("**Levels logged before submission.** The entry decision record already carries both levels before any "
      "order is posted; for a bracket it also carries the order class, the parent id and both leg ids, and every "
      "later leg state change is its own log record keyed by order id.")
    a("")
    a("**Reconciling fills when the engine is not running.** The engine stops treating its own cycle as the "
      "source of truth for exits: it reads the broker's orders and positions, adopts a filled leg as the "
      "execution, closes the entry against it, confirms the sibling leg cancelled, and derives the classification "
      "and the no-re-entry state from which leg fired.")
    a("")
    a("**The 15:50 flatten.** Cancel the parent group (which cancels both legs), confirm each leg terminal, "
      "re-read the position, then sell what is held with a market order. A fill that lands during the cancel is "
      "the exit and is recorded as one.")
    a("")
    a("### 2.3 The websocket process")
    a("")
    for k, v in WEBSOCKET:
        a("- **%s.** %s" % (k, v))
    a("")
    a("### 2.4 Before any of it goes live")
    a("")
    a("- The harness must cover bracket submission, a leg filling with the engine idle, the flatten cancelling a "
      "parent group, a rejected bracket, and a partial take-profit resizing the stop.")
    a("- The shared condition module must pass the harness unchanged before the stream is switched on.")
    a("- The engine must record every snapshot and bar it acts on, so a session's market data can be replayed.")
    a("- Paper only, with a kill switch, until he says otherwise.")
    a("")
    a("## Part 3. What today proved, and what it did not")
    a("")
    for k, v in PROOF:
        a("- **%s** %s" % (k, v))
    a("")
    a("## Sources")
    a("")
    a("- Alpaca, Placing Orders (bracket, OCO, OTO): https://docs.alpaca.markets/us/docs/orders-at-alpaca")
    a("- Alpaca, Real-time Stock Data: https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data")
    a("- Alpaca, About Market Data API (Basic against Algo Trader Plus, $99/month): "
      "https://docs.alpaca.markets/us/docs/about-market-data-api")
    a("- Alpaca forum, \"When is a stop order triggered?\": "
      "https://forum.alpaca.markets/t/when-is-a-stop-order-triggered/6022")
    a("- Session evidence: log/*.jsonl, log/head.json, out/summary.json, out/trades.csv, "
      "harness/out/chain_proof.json, harness/out/replay_results.json")
    a("")
    return "\n".join(L)


def main():
    html = build_html()
    html_path = os.path.join(OUT, "rules_v16.html")
    open(html_path, "w").write(html)
    md = build_markdown()
    md_path = os.path.join(REPORTS, "04-rules-export-v1.6.md")
    open(md_path, "w").write(md)
    pdf_path = os.path.join(REPORTS, "04-rules-export-v1.6.pdf")
    subprocess.run(["wkhtmltopdf", "--enable-local-file-access", "--quiet", "-s", "A4",
                    "--footer-font-size", "7", "--footer-right", "v1.6  " + GEN,
                    html_path, pdf_path], check=True)

    VER["history"] = [h for h in VER.get("history", []) if h.get("version") != "v1.6"]
    VER["history"].append({"version": "v1.6", "at": GEN, "engine_sha": ENGINE_SHA,
                           "what": "The five post-close fixes; Part 1 (code now) and Part 2 (Monday, approved, "
                                   "not implemented) separated; Monday's approved configuration, bracket and "
                                   "websocket designs added; deviation 11 amended, 12-14 added."})
    VER["version"] = "v1.6"
    VER["engine_sha"] = ENGINE_SHA
    VER["hash"] = hashlib.sha256(html.encode()).hexdigest()[:16]
    json.dump(VER, open(os.path.join(BASE, "doc", "rules_version.json"), "w"), indent=1)
    print(json.dumps({"version": "v1.6", "generated": GEN, "engine_sha": ENGINE_SHA,
                      "pdf": pdf_path, "pdf_bytes": os.path.getsize(pdf_path),
                      "md": md_path, "pages_html": html_path}, indent=1))


if __name__ == "__main__":
    main()
