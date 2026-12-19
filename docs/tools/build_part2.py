# -*- coding: utf-8 -*-
import json, os, hashlib, datetime, subprocess, html as H
from zoneinfo import ZoneInfo
import sys as _sys, os as _os
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from rules_data import R, PARAMS, approve, devs  # one source of the rules data, no hand-synced copy

BASE = "/downloads/trader"
ET = ZoneInfo("America/New_York")
cfg = json.load(open(f"{BASE}/config.json"))
st = json.load(open(f"{BASE}/state.json"))
live = json.load(open(f"{BASE}/portal_live.json"))
src = open(f"{BASE}/engine.py").read().split("\n")
F = json.load(open(f"{BASE}/doc/facts.json"))
now = datetime.datetime.now(ET)
GEN = F["GEN"]

def loc(a, nth=1):
    c = 0
    for i, l in enumerate(src, 1):
        if a in l:
            c += 1
            if c == nth:
                return "engine.py:%d" % i
    return "engine.py:?"

def n(x, d=2):
    try:
        return "{:,.{d}f}".format(float(x), d=d)
    except Exception:
        return str(x)

def lri(s):
    return H.escape(str(s))

def e(s):
    return H.escape(str(s))

start_capital = float(cfg.get("start_capital", 100000))
stop_level = F["stop_level"]
pos_pct = float(cfg["position_pct"]); tp_pct = float(cfg["take_profit_pct"]); sl_pct = float(cfg["stop_loss_pct"])
rej = st.get("rej_counts") or {}
rule_changes = st.get("rule_changes") or []
closed = st.get("closed") or []
shadow_closed = st.get("shadow_closed") or []
realized = float(st.get("realized") or 0)
shadow_pnl = sum(float(c.get("pnl") or 0) for c in shadow_closed)
recon = sum(1 for c in shadow_closed if c.get("reconstructed"))
cycles = st.get("cycles")
last_cycle = st.get("last_cycle")
costs = live.get("costs") or {}
excluded = st.get("shadow_excluded") or []
blotter = st.get("blotter") or []
positions = live.get("positions") or []
watch = cfg.get("watchlist") or []
vol_mult = float(cfg.get("volume_mult", 1.5)); ema_p = int(cfg.get("ema_period", 9))
spread_cap = float(cfg.get("max_spread_pct", 0.3))
vol_days = int(cfg.get("vol_lookback_days", 20))
sess_date = st.get("session_date", "")

CSS = """
@page { size: A4; margin: 16mm 15mm 16mm 15mm; }
* { box-sizing: border-box; }
body { font-family: 'Noto Sans Arabic','DejaVu Sans',sans-serif; font-size: 9.4pt; line-height: 1.5; color: #1c1c1c; margin:0; }
h1 { font-size: 21pt; margin: 0 0 2mm 0; font-weight: 700; letter-spacing: -0.2pt; }
h2 { font-size: 13pt; margin: 7mm 0 2.5mm 0; padding-bottom: 1.2mm; border-bottom: 1.2pt solid #1c1c1c; }
h3 { font-size: 10.5pt; margin: 5mm 0 1.5mm 0; }
p { margin: 0 0 2.4mm 0; }
.sub { color: #5a5a5a; font-size: 9pt; }
.mono { font-family: 'DejaVu Sans Mono', monospace; font-size: 8pt; color: #444; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
table { width: 100%; border-collapse: collapse; margin: 1.5mm 0 3mm 0; }
th, td { text-align: left; padding: 1.4mm 1.8mm; border-bottom: 0.4pt solid #d8d4cd; vertical-align: top; }
th { background: #f2efe9; font-size: 8.4pt; text-transform: uppercase; letter-spacing: 0.3pt; }
td.k { width: 32%; font-weight: 600; }
td.v { width: 30%; font-family: 'DejaVu Sans Mono', monospace; font-size: 8.4pt; }
td.s { width: 38%; font-size: 8.6pt; }
.badge { display: inline-block; font-size: 7.2pt; font-weight: 700; letter-spacing: 0.4pt; padding: 0.5mm 1.6mm; border-radius: 1.2mm; vertical-align: 1px; }
.spec { background: #dfe9dc; color: #2c4a25; }
.engine { background: #f6e6c9; color: #6b4a12; }
.rule { border-left: 2pt solid #d8d4cd; padding: 0.8mm 0 1.6mm 3mm; margin: 0 0 2.6mm 0; page-break-inside: avoid; }
.rule.eng { border-left-color: #c99b3f; }
.rule.spec { border-left-color: #6f8f62; }
.rhead { font-size: 9.8pt; font-weight: 700; margin-bottom: 0.6mm; }
.num { color: #8a8578; font-weight: 700; margin-right: 1.6mm; }
.code { float: right; font-family: 'DejaVu Sans Mono', monospace; font-size: 7.8pt; color: #6b675e; font-weight: 400; }
.cond { margin: 0.4mm 0 0 0; }
.why { font-size: 8.7pt; color: #4a463d; margin-top: 0.8mm; }
.why b { color: #1c1c1c; }
.box { background: #f7f5f1; border: 0.4pt solid #ded9d1; padding: 3mm 3.5mm; margin: 2mm 0 3mm 0; }
.rtl { direction: rtl; text-align: right; overflow-wrap: break-word; }
.rtl p, .rtl li { overflow-wrap: break-word; word-wrap: break-word; }
.rtl h1, .rtl h2, .rtl h3 { direction: rtl; }
.rtl table th, .rtl table td { text-align: right; }
.rtl td.k { width: 40%; }
.big { font-size: 15pt; font-weight: 700; }
ul { margin: 0 0 2.5mm 0; padding-left: 5mm; }
.rtl ul { padding-left: 0; padding-right: 5mm; }
li { margin-bottom: 1.2mm; }
.foot { position: fixed; bottom: 6mm; left: 15mm; right: 15mm; font-size: 7.6pt; color: #8a8578; border-top: 0.4pt solid #ded9d1; padding-top: 1.4mm; }
"""

SEC = {
 "A": "A. Startup and reconciliation (runs before anything else each cycle)",
 "B": "B. Risk path (the first gate every cycle)",
 "C": "C. Signal path: the seven entry conditions, in the order the code evaluates them",
 "D": "D. Exit path (evaluated before any new entry, every cycle)",
 "E": "E. Shadow path (measurement only, never touches the account)",
 "F": "F. Entry path (only after exits, and only inside the entry window)",
 "G": "G. Costs and log integrity",
}

n_spec = sum(1 for r in R if r[5] == "spec")
n_eng = sum(1 for r in R if r[5] == "engine")
def badge(p):
    return '<span class="badge spec">HIS SPEC</span>' if p == "spec" else '<span class="badge engine">ENGINE CHOICE</span>'

out = []
out.append('<html><head><meta charset="utf-8"><style>%s</style></head><body>' % CSS)

# (the Arabic summary page is produced separately, see build_ar.py)

# ---------------- page 2: provenance + parameters
out.append('<div class="page">')
out.append('<h1>What this code actually enforces</h1>')
out.append('<p class="sub">Paper session, Friday 11 December 2026. Generated %s. Every value below was read from the running configuration and state at that moment; every code reference was resolved against the engine source at that moment.</p>' % GEN)
out.append('<div class="box"><table style="margin:0">')
prov = [
 ("Version", (json.load(open("/downloads/trader/doc/rules_version.json")).get("version", "v1.0")) + " - the same version number as the rules block on the live page"),
 ("Generated at", GEN),
 ("engine.py", "%s (%d lines, sha256 %s)" % ("/downloads/trader/engine.py", F["lines"], F["engine_sha"])),
 ("config.json", "sha256 %s" % F["config_sha"]),
 ("state.json", "session %s, %s cycles, last cycle %s" % (sess_date, cycles, last_cycle)),
 ("Rules on this page", "%d total: %d from his specification, %d engine choices" % (len(R), n_spec, n_eng)),
 ("Session state at generation", "equity $%s (%+.2f%%), %d open, %d closed, hash %s" % (n(live.get("equity")), float(live.get("pct") or 0), len(positions), len(closed), live.get("hash"))),
]
for k, v in prov:
    out.append('<tr><td class="k">%s</td><td>%s</td></tr>' % (k, e(v)))
out.append('</table></div>')
out.append('<h2>1. Every parameter and its current value</h2>')
out.append('<table><tr><th>Parameter</th><th>Current value</th><th>Source</th><th>Where it lives</th></tr>')
for name, val, p, where in PARAMS:
    out.append('<tr><td class="k">%s</td><td class="v">%s</td><td class="s">%s</td><td class="s"><span class="mono">%s</span></td></tr>' % (e(name), val, badge(p), e(where)))
out.append('</table>')
out.append('<p class="sub">%d parameters: %d from his specification, %d engine choices. The engine-choice ones are also marked inside the rule list below, with the reason for each.</p>' % (len(PARAMS), sum(1 for x in PARAMS if x[2] == "spec"), sum(1 for x in PARAMS if x[2] == "engine")))
out.append('</div>')

# ---------------- rules
out.append('<div class="page">')
out.append('<h2 style="margin-top:0">2. Every rule, in the order the engine evaluates it</h2>')
out.append('<p class="sub">The cycle runs top to bottom: reconcile, risk gate, market data and the seven conditions, exits, shadows, entries, then mark to market. A rule marked ENGINE CHOICE is mine, not his; the reason is stated with it.</p>')
cur = None
for i, (sec, title, cond, anchor, nth, p, why) in enumerate(R, 1):
    if sec != cur:
        cur = sec
        out.append('<h3>%s</h3>' % e(SEC[sec]))
    out.append('<div class="rule %s"><div class="rhead"><span class="num">%d</span>%s %s<span class="code">%s</span></div>' % (p, i, e(title), badge(p), e(loc(anchor, nth))))
    out.append('<div class="cond">%s</div>' % e(cond))
    if why:
        out.append('<div class="why">%s</div>' % e(why))
    out.append('</div>')
out.append('</div>')

# ---------------- change history
out.append('<div class="page">')
out.append('<h2 style="margin-top:0">3. What changed during the session</h2>')
out.append('<p>The rules at the open are the rules in the parameter table, with these exceptions, all of them after the open: an execution fix at 13:21:40 ET covering partial fills and the flat time, which changes no trading rule but does move the stop and target anchor to the average fill when a buy fills partially; the cooldown was removed at 12:16:22 and reinstated at 12:21:00; the shadow-trade measurement was added during the session, and the three signals passed over before it existed were rebuilt from the rejection log; and at 13:07 a cooldown guard was added to the shadow code so a shadow can no longer be opened for a stock the real account was barred from. No parameter, threshold, position size, stop or target changed. Two of these change how an exit is executed. The partial-fill fix at 13:21:40: an exit cancels a working order, waits for confirmation and sells the quantity actually held, and a partially filled buy is settled on its average fill. The quote-validity gate at 13:34:00: a bid whose spread is outside the 0.30% cap can no longer fire a stop or a target, and the levels are compared with the last trade instead. The rest change reporting, measurement or safety, not trading.</p>')
out.append('<table><tr><th>Time (ET)</th><th>What changed</th><th>Why</th></tr>')
out.append('<tr><td class="v">11:30:27</td><td class="s">Cooldown fires for the first and only time: a real NFLX re-entry is blocked 20 seconds after the NFLX exit.</td><td class="s">Rule in force from the open. Recorded because it is the one time the rule had an effect.</td></tr>')
for rc in rule_changes:
    out.append('<tr><td class="v">%s</td><td class="s">%s<br><span class="sub">%s</span></td><td class="s">%s</td></tr>' % (
        e(rc.get("at", "")), e(rc.get("change", "")), e(rc.get("existed_from", "")), e(rc.get("reason", ""))))
out.append('</table>')
for rc in rule_changes:
    out.append('<div class="box"><p style="margin-bottom:1mm"><b>%s — effect</b></p><p style="margin-bottom:0">%s</p><p class="sub" style="margin:1.5mm 0 0 0">Decided by: %s</p></div>' % (e(rc.get("at", "")), e(rc.get("effect", "")), e(rc.get("decided_by", ""))))
out.append('<h3>Every code change of the session, in order</h3>')
out.append('<table><tr><th>Time (ET)</th><th>Change</th><th>Why</th></tr>')
for ch in (st.get("changes") or []):
    out.append('<tr><td class="v">%s</td><td class="s">%s</td><td class="s">%s</td></tr>' % (e(ch.get("at", "")), e(ch.get("what", "")), e(ch.get("why", ""))))
out.append('</table>')
out.append('<p class="sub">The 13:18:05 entry is the concurrency lock: 26 added lines in engine.py, sha256 d2d6a834 to d9f91f84, being one import, one path constant, a fifteen-line acquire_lock() and a nine-line guard at the top of main(). It touches no order, no signal and no level.</p>')
out.append('<p class="sub" style="margin-top:3mm">Execution fix at 13:21:40 ET, engine.py sha256 d9f91f84 to 9c968710: exits cancel a working order and sell the quantity actually held, a partial buy never stays working, and 15:50 cancels every pending order before closing. This is an execution fix, not a trading rule. Its one behavioural consequence, that a partially filled buy anchors its stop and target on the average fill rather than the decision ask, is his decision, taken at 13:21 ET.</p>')
out.append('<p class="sub" style="margin-top:3mm">Record corrections at 13:07-13:08 ET, after the external audit: quote timestamps were parsed correctly and re-rendered in New York time, every trade gained a settled line with the executed fill and the realised result, commission and modelled slippage were added and shown net, two invalid shadow records were excluded from the tally, and shadows gained a cooldown guard. These change what the page reports, not what the engine trades: no entry, exit, sizing, cooldown or slot rule was touched.</p>')
out.append('<p class="sub">Both entries are stored in <span class="mono">state.json</span> under <span class="mono">rule_changes</span> with the time, the reason and the effect, and they appear in the end-of-day report. The cooldown is currently <b>in force</b>, and it has blocked nothing since it was reinstated.</p>')

# ---------------- live state
out.append('<h2>4. The live state this document was generated against</h2>')
out.append('<table>')
live_rows = [
 ("Equity", "$%s (%+.2f%%)" % (n(live.get("equity")), float(live.get("pct") or 0))),
 ("Cash / realised / open P&L", "$%s / $%s / $%s" % (n(live.get("cash")), n(live.get("realized")), n(live.get("unrealized")))),
 ("Costs", "$%s commission + $%s modelled slippage = $%s; realised net of costs $%s" % (n(costs.get("commission_paid")), n(costs.get("slippage_modelled")), n(costs.get("total")), n(costs.get("net_realized")))),
 ("Deployed", "%.1f%% of equity" % float(live.get("deployed_pct") or 0)),
 ("Open positions", "; ".join("%s %d sh @ $%s, last $%s, stop $%s, target $%s" % (p["symbol"], p["qty"], n(p["entry"]), n(p["last"]), n(p["stop"]), n(p["target"])) for p in positions) or "none"),
 ("Closed trades", "; ".join("%s %d sh $%s to $%s, %s%s%s" % (c["symbol"], c["qty"], n(c["entry"]), n(c["exit"]), "+" if c["pnl"] >= 0 else "-", n(abs(c["pnl"])), " [invalid-quote exit, not a stop-out]" if c.get("exit_validity") == "invalid_quote" else "") for c in closed) or "none"),
 ("Rejection records", "%s records, %s condition failures counted individually" % (n(live.get("rejections_total"), 0), n(sum(rej.values()) if rej else 0, 0))),
 ("Top failing conditions", ", ".join("%s %s" % (k, v) for k, v in sorted(rej.items(), key=lambda x: -x[1])[:6])),
 ("Shadow trades", "%d closed, %d open, net %s$%s (%d rebuilt from the log); %d excluded from the tally, see the audit section" % (len(shadow_closed), len(st.get("shadow") or []), "+" if shadow_pnl >= 0 else "-", n(abs(shadow_pnl)), recon, len(excluded))),
 ("Cycles run", "%s, last at %s" % (cycles, last_cycle)),
 ("Latest log hash", str(live.get("hash"))),
]
for k, v in live_rows:
    out.append('<tr><td class="k">%s</td><td>%s</td></tr>' % (e(k), e(v)))
out.append('</table>')

# ---------------- deviations
out.append('<h2>5. Known deviations and limits, plainly</h2><ul>')
for d in devs:
    out.append('<li>%s</li>' % d)
out.append('</ul>')
out.append('<h2>6. Engine choices that need his written approval before the next open</h2>')
out.append('<p class="sub">Every rule below is mine, not his, and each one changes what the account actually does. Anything he does not approve in writing is removed before the next session opens.</p>')
out.append('<table><tr><th>Engine choice</th><th>What it does</th><th>What removing it would change</th></tr>')
for a, b, c in approve:
    out.append('<tr><td class="k">%s</td><td class="s">%s</td><td class="s">%s</td></tr>' % (e(a), e(b), e(c)))
out.append('</table>')
out.append('<h2>7. Defects found by the external audit at 13:06 ET</h2>')
out.append('<p class="sub">An outside audit was put in front of him mid-session. Every claim was checked against this source and the raw logs. Fixed means the record is now accurate; open means it is a real defect that changes how the engine trades and is left alone for today, to be reported at the close.</p>')
audit = [
 ("Stop fired on a thin IEX bid", "confirmed", "The META stop marked the position on a bid of 680.00 while the stock traded at 682.51; the market sell filled at 682.13. It happened again on AVGO at 13:28 on a bid of 342.57 against a last trade near 350.70.", "fixed 13:34"),
 ("Displayed price and P&L did not match the fill", "confirmed", "The entry line called the decision ask the entry price, and the exit narrative reported a loss of 126.44 computed from the decision bid instead of the executed 64.67.", "fixed 13:07 ET"),
 ("Stop and target anchored on the quote, not the fill", "confirmed", "Levels come from the ask at decision time. MSFT: 438.66 / 447.27 from 441.53; from the 441.19 fill they would be 438.32 / 446.94.", "open"),
 ("Costs missing from the reported P&L", "confirmed", "Realised 227.49 was the gross difference. Commission 3.84 and modelled slippage 19.94 give a net 203.71.", "fixed 13:08 ET"),
 ("Quote times were UTC labelled New York", "confirmed", "The API returns eight fractional digits, fromisoformat rejected it, and the fallback printed the raw UTC clock under a New York label.", "fixed 13:07 ET"),
 ("Five-minute clock skips candles", "confirmed", "Five one-minute candles complete between checks and only the last is scored: 4 of every 5 are skipped.", "open, kept for today"),
 ("Shadow exits used a looser rule", "false", "The same bid rule is used. The overshoot is gap-through on thin quotes, the same mechanism as the real META exit.", "no action"),
 ("The META shadow repeated the real trade", "confirmed", "Same signal, same quote, same stop, 19 seconds apart from a second engine run. It inflated the cap effect by 236.35.", "fixed 13:07 ET"),
 ("The cooldown did not apply to shadows", "confirmed", "The slot check ran before the cooldown check. The NFLX shadow was inside the 30-minute window and overstated the cap effect by 350.96.", "fixed 13:07 ET"),
 ("Duplicate shadow records in the log", "confirmed", "Three NFLX shadow entry records from three engine runs, one tracked. No lock prevented two runs at once.", "fixed 13:18:05"),
 ("Entries far above VWAP fail", "not supported", "Seven observations: the four shadows were 1.4-2.2% above VWAP and all stopped, but the only real winner was 1.26% above VWAP.", "not implemented"),
]
out.append('<table><tr><th>Finding</th><th>Verdict</th><th>Evidence</th><th>Status</th></tr>')
for a, b, c, d in audit:
    out.append('<tr><td class="k">%s</td><td class="s"><b>%s</b></td><td class="s">%s</td><td class="s">%s</td></tr>' % (e(a), e(b), e(c), e(d)))
out.append('</table>')
if excluded:
    out.append('<h3>Shadow records excluded from the tally</h3><ul>')
    for x in excluded:
        out.append('<li>%s entry %s, exit %s, P&L %s: %s</li>' % (e(x.get("symbol")), n(x.get("entry")), n(x.get("exit")), n(x.get("pnl")), e(x.get("excluded_reason"))))
    out.append('</ul>')
out.append('<p class="sub">The corrected cap effect is $%s in the account&rsquo;s favour across the two remaining shadows, not the $1,055.30 that was published before 13:07 ET.</p>' % n(abs(shadow_pnl)))
out.append('<div class="foot">Rules export generated %s from engine.py sha256 %s and config.json sha256 %s. Paper account only.</div>' % (GEN, F["engine_sha"], F["config_sha"]))
out.append('</div></body></html>')

os.makedirs("/downloads/trader/out", exist_ok=True)
html_path = "/downloads/trader/out/rules_export.html"
pdf_path = "/downloads/trader/out/rules_export.pdf"
open(html_path, "w").write("\n".join(out))
bad = [r[1] for r in R if loc(r[3], r[4]) == "engine.py:?"]
print("unresolved anchors:", bad if bad else "none")
subprocess.run(["wkhtmltopdf", "--enable-local-file-access", "--quiet", "-s", "A4",
                "-T", "16mm", "-B", "18mm", "-L", "15mm", "-R", "15mm",
                html_path, pdf_path], check=True)
print("pdf", pdf_path, os.path.getsize(pdf_path))
json.dump({"rules": [r[1] for r in R], "counts": [n_spec, n_eng], "params": len(PARAMS)},
          open("/downloads/trader/doc/rules_count.json", "w"), indent=1)
