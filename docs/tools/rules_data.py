# -*- coding: utf-8 -*-
"""Single source of the rules data: parameters, evaluation order, provenance.
Used by the PDF export and by the on-page rules block, so both carry the same content and the same version."""
import json, os, html as H

BASE = "/downloads/trader"
cfg = json.load(open(f"{BASE}/config.json"))
st = json.load(open(f"{BASE}/state.json"))
src = open(f"{BASE}/engine.py").read().split("\n")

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

start_capital = float(cfg.get("start_capital", 100000))
stop_level = start_capital * (1 - float(cfg.get("daily_stop_pct", 2.0)) / 100.0)
pos_pct = float(cfg["position_pct"]); tp_pct = float(cfg["take_profit_pct"]); sl_pct = float(cfg["stop_loss_pct"])
spread_cap = float(cfg.get("max_spread_pct", 0.3)); vol_mult = float(cfg.get("volume_mult", 1.5))
ema_p = int(cfg.get("ema_period", 9)); vol_days = int(cfg.get("vol_lookback_days", 20))
watch = cfg.get("watchlist") or []

SEC = {
 "A": "A. Startup and reconciliation (runs before anything else each cycle)",
 "B": "B. Risk path (the first gate every cycle)",
 "C": "C. Signal path: the seven entry conditions, in the order the code evaluates them",
 "D": "D. Exit path (evaluated before any new entry, every cycle)",
 "E": "E. Shadow path (measurement only, never touches the account)",
 "F": "F. Entry path (only after exits, and only inside the entry window)",
 "G": "G. Costs and log integrity",
}

R = [
 ("A", "Session reset", "On the first cycle of a new date the state file is reset: equity start 100,000, realised 0, no positions, no entries, no halt.", 'if st.get("session_date") != today:', 1, "engine",
  "Needed so one day's state cannot leak into the next. The engine runs every weekday; without this, yesterday's closed trades and halt flag would carry over."),
 ("A", "Reconcile any order still working", "Before anything else, every order left pending from the previous cycle is polled. A filled order is written to the fill log and the position or realised P&L is updated; a cancelled, rejected or expired one is dropped.", 'for p in st.get("pending", []):', 1, "engine",
  "A market order can take longer than the 10-second wait. Without reconciliation the account and the engine's own record would disagree after any slow fill."),

 ("B", "Hard daily stop", "If account equity is at or below 98,000 (start capital 100,000 minus 2.0%), the day is halted and every open position is sold at the first valid bid. Nothing new is opened for the rest of the session.", 'if equity <= stop_level and not st.get("halted"):', 1, "spec",
  "The 98,000 level is his. The mechanism (halt flag in state, liquidation through the same sell path as every other exit, no restart later in the day) is the engine's."),
 ("B", "Halt blocks all entries", "The entry block is skipped entirely once the halt flag is set, whatever the signals say.", 'if entries_open and not st.get("halted"):', 1, "engine",
  "His rule stops trading after the stop is hit; the flag is how the code makes that stick across cycles and across a restart."),

 ("C", "Only completed candles are used", "A one-minute bar counts only if it finished more than 60 seconds before the check. The engine never reads a forming candle.", 'if (now - t).total_seconds() < 60:', 1, "engine",
  "Reading a forming candle would make a signal flicker in and out and would not be reproducible from the log afterwards."),
 ("C", "Opening range", "The opening range is the high and the low of the 09:30-09:34 one-minute bars, i.e. the first five minutes. Nothing is traded from it; it is the reference line.", 'if t.hour == 9 and 30 <= t.minute < 35:', 1, "spec",
  ""),
 ("C", "Condition 1: breakout", "The last completed candle closed above the opening-range high AND the current ask is also above it. A touch or a wick is not enough.", "c1 = orh is not None", 1, "spec", ""),
 ("C", "Condition 2: above session VWAP", "The live price is above the session VWAP that Alpaca publishes on the daily bar.", "c2 = vwap is not None", 1, "spec", ""),
 ("C", "Condition 3: above EMA 9", "The live price is above EMA 9 computed on the one-minute closes of the session so far (the last 40 closes).", "c3 = e9 is not None", 1, "spec", ""),
 ("C", "Condition 4: green candle", "The last completed candle closed above its own open.", "c4 = last_c > last_o", 1, "spec", ""),
 ("C", "Condition 5: volume", "The last completed candle's volume is at least 1.5x the average volume of the same minute of the day over the prior 20 sessions, IEX on both sides.", "c5 = vol_base is not None", 1, "spec", ""),
 ("C", "Condition 6: stronger than QQQ", "The stock's gain from its own open is greater than QQQ's gain from QQQ's open, measured at the same moment.", "c6 = stock_gain is not None", 1, "spec", ""),
 ("C", "Condition 7: spread", "The bid-ask spread on the live IEX quote is at most 0.30% of the mid.", "c7 = spread is not None", 1, "spec", ""),
 ("C", "All seven at once", "A stock is a candidate only when all seven hold in the same check. Any one missing and there is no trade; the failing conditions are named in the rejection log.", '"ready": score == 7', 1, "spec", ""),
 ("C", "Entry window", "New entries are allowed only while the market is open and the clock is between 09:39 and 15:30 ET. 09:39 is the earliest moment EMA 9 has nine one-minute closes behind it.", 'entries_open = in_session and cfg.get', 1, "spec", ""),

 ("D", "A working order on a symbol being exited", "If the symbol has a pending sell, the exit is skipped so the engine cannot sell twice. If it has a pending buy, the exit cancels that order, waits for the broker's confirmation, re-reads the position and sells the quantity actually held.", 'if any(x.get("side") == "sell" for x in pend):', 1, "engine",
  "Before 13:21:40 ET this skipped the symbol entirely, which left the filled part of a partially filled buy with no stop and would have skipped it at the flat time too. The double-sell guard stays; the blind spot does not."),
 ("D", "Time stop: flat before the close", "From 15:50 ET every position is sold, regardless of P&L, so nothing is carried overnight.", 'if force_flat:', 1, "spec", ""),
 ("D", "Quote validity before a level can trigger", "Before a stop or a target may fire, the quote is checked: the bid-ask spread must be 0.30% or less, the same cap the entries use. If it is not, the levels are compared against the last trade price instead of the bid, and the refused quote is written to quotes.jsonl with the bid, the ask, the computed spread, the last trade and which level it would have fired.", 'quote_valid = _spread is not None', 1, "spec",
  "This applies his own rule rather than changing it: his specification says an exit is taken at the first VALID bid, and a bid 2.3% below the last trade is not a valid bid. Added at 13:34 after the same defect fired twice, on META at 11:43 and on AVGO at 13:28."),
 ("D", "Stop loss", "If the bid is at or below the position's stop (entry minus 0.65%), the position is sold at the first valid bid.", 'elif mark <= sl:', 1, "spec", ""),
 ("D", "Take profit", "If the bid is at or above the position's target (entry plus 1.30%), the position is sold at the first valid bid.", 'elif mark >= tp:', 1, "spec", ""),
 ("D", "VWAP trend exit", "If neither stop nor target has fired and the last trade is below the session VWAP, the position is sold as a trend exit.", 'if vwap and px["last"] and px["last"] < vwap:', 1, "engine",
  "This one is mine, not his. The reasoning: a breakout that falls back under VWAP has failed the premise it was bought on, and holding it to a 0.65% stop gives back more than the idea deserves. It has not fired once today, so it has cost and earned nothing so far. It can be removed in one line."),
 ("D", "Exits are market orders at the first valid bid", "Every exit is a market sell, day time in force, no extended hours. The level that triggered the exit and the fill are both logged, with the difference per share.", "def sell_all(", 1, "spec",
  "His rule is sell at the bid. The mechanics (market order rather than a limit at the level) are the engine's, so the exit cannot be left unfilled."),
 ("D", "A stop-out is remembered", "When a position exits because of its stop, the symbol is written to a stopped list for the rest of the day.", 'st.setdefault("stopped", [])', 1, "spec", ""),
 ("D", "30-minute cooldown after any real exit", "A symbol that has just exited, for any reason, cannot be entered again for 30 minutes, measured from the exit time.", 'if last_exit and mins_since(last_exit, now) < 30:', 1, "engine",
  "Also mine. It was in force from the open, removed at 12:16:22 at his instruction, and put back at 12:21:00 at his instruction. It has blocked exactly one entry today (NFLX, 11:30:47). It is the only TRADING rule that was removed and reinstated. Section 3 lists every other change: two execution fixes that alter how an exit is taken (partial fills at 13:21:40 and quote validity at 13:34:00), a state change that affects trading (AVGO removed from the no-re-entry list at 13:34:05), and the rest reporting, measurement or safety."),

 ("E", "A passed-over signal becomes a shadow trade", "When a signal passes all seven conditions but both slots are taken, the engine opens a shadow: same notional at current equity, same stop and target derivation, tracked to its own exit. It never touches cash, positions or equity.", "def add_shadow(", 1, "engine",
  "He asked for this measurement after the open, to answer whether the two-position cap cost or saved money. The accounting choice (shadow P&L kept entirely outside the account) is the engine's."),
 ("E", "One open shadow per stock", "A stock that already has an open shadow does not get a second one while the signal persists.", 'if any(r.get("symbol") == sym for r in (st.get("shadow") or [])):', 1, "engine",
  "Without it, a signal that stays alive for twenty minutes would open four shadows and overstate the effect of the cap."),
 ("E", "A shadow is never opened inside a cooldown", "If the symbol exited in the last 30 minutes, no shadow is created for it either: the real account could not have taken that trade, so it is not a valid counterfactual.", "inside the cooldown the real account could not have taken it either", 1, "engine",
  "Added at 13:07 ET after the audit. Before that the slot check ran first, so a cooldown-blocked signal could still open a shadow and overstate what the cap cost."),
 ("E", "Shadow exits", "A shadow closes at the bid when it hits its stop, hits its target, or reaches the 15:50 flat time, and is logged separately from real trades.", 'for rec in list(st.get("shadow") or []):', 1, "engine",
  "Same exit rules as the real book, so the comparison is honest."),

 ("F", "Skip what is already held", "A symbol already held, or with an order working, is never entered twice.", 'if sym in open_syms or sym in busy:', 1, "engine",
  "His spec has one position per stock; this is the line that enforces it."),
 ("F", "No re-entry after a stop", "A stock that hit its stop today is rejected for the rest of the session, before the seven conditions are even scored.", 'if sym in stopped:', 1, "spec", ""),
 ("F", "Every rejection is logged with the failing condition", "A stock that fails any condition gets one rejection record per check naming the conditions that failed and the numbers behind them; nothing is silently skipped.", 'if not sig.get("ready"):', 1, "spec", ""),
 ("F", "Priority: strongest versus QQQ", "Candidates that pass all seven are sorted by the stock's gain from the open minus QQQ's gain, strongest first. The strongest takes a free slot; the rest are logged as passed over.", "cands.sort(key=lambda x:", 1, "spec", ""),
 ("F", "Two positions, and what happens when they are full", "Once two positions are open, further qualifying signals are rejected as slots full and opened as shadow trades instead of real ones.", 'if len(open_syms) >= max_pos:', 1, "spec", ""),
 ("F", "Position size", "Notional is the smallest of: 20% of current equity, 40% of current equity (the deployment cap), and 98% of available cash. Shares are the notional divided by the ask, rounded down to a whole share.", 'notional = min(equity * cfg["position_pct"] / 100.0,', 1, "spec",
  "The 20% and the 40% cap are his. The 98% cash guard is the engine's: it leaves a small buffer so a slightly higher fill cannot overdraw the account."),
 ("F", "Stop and target are written before the order, from the ask at decision time", "Stop is the ask at decision time minus 0.65%, target the ask plus 1.30%, both rounded to a cent, computed and logged before the order is submitted. The execution price is not used for the levels: the difference between the ask and the fill is logged on every trade. One exception, decided by him at 13:21 ET: if a buy fills only partially and the remainder is cancelled, the levels are recomputed from the average fill price and the recomputation is logged.", 'sl = round(ask * (1 - cfg["stop_loss_pct"] / 100.0), 2)', 1, "engine",
  "His rule is a stop and a target defined before every entry; anchoring them is mine. The engine uses the ask it is about to pay rather than the signal candle's close. The cost: the levels sit a few cents away from the fill. On MSFT the stop was 438.66 against a 441.19 fill, where a fill-anchored stop would have been 438.32, and the target 447.27 instead of 446.94."),
 ("F", "The decision is logged before the order goes out", "The full record (all seven conditions with their values, the quote, the stop, the target, the size, the reason in Arabic) is appended and hash-chained before the order is submitted.", '{"kind": "entry", "symbol": sym, "side": "buy", "qty": qty,', 1, "spec", ""),
 ("F", "Order mechanics", "Entries are market buys, day time in force, extended hours off, with a client order id that ties the order back to the log.", '"type": "market",', 1, "engine",
  "A market order guarantees the fill at the first valid price, which is what his rule describes; a limit at the ask could simply not fill."),
 ("F", "The fill is recorded against both the decision price and the signal price", "For every fill the engine logs the ask it decided on, the candle close that produced the signal, the fill itself, and the percentage difference between them.", '"slip_vs_signal_pct": round((fill / signal_px - 1) * 100, 4)', 1, "engine",
  "So the cost of waiting for the next cycle is measured rather than assumed. Today the drift between signal close and fill has been a few cents a share."),

 ("G", "Commission", "0.005 dollars per share is recorded on every fill.", '"commission": round(qty * cfg["commission_per_share"], 2),', 1, "spec", ""),
 ("G", "Slippage", "0.02% per execution is the modelled cost recorded for each fill.", '"slippage_pct": cfg.get("slippage_pct"),', 1, "spec", ""),
 ("G", "Append-only hash chain", "Every log line carries the previous head hash and its own: the hash is the first 16 hex characters of sha256(previous head + the record as canonical JSON). Since 13:29:40 ET there is one head across all six log files - decisions, rejections, fills, shadow, system and equity - so every append to any of them advances it. Any edit or deletion of an earlier line breaks the chain.", 'rec["hash"] = hashlib.sha256(', 1, "spec",
  "His requirement is an append-only hash-chained log. Until 13:29:40 ET each file carried its own chain, so the published head was only the decisions chain and rejection or fill records could be edited without moving it. That is fixed; the window is described in the deviations."),
]

PARAMS = [
 ("Opening range", lri("09:30-09:35 ET") + " observe only", "spec", "config: opening_range; engine.py:%s" % loc('if t.hour == 9 and 30 <= t.minute < 35:').split(":")[1]),
 ("Entry window", lri("%s-%s ET" % (cfg["entry_window_start"], cfg["entry_window_end"])), "spec", "config: entry_window_start / entry_window_end"),
 ("Stop loss", lri("%.2f%%" % sl_pct) + " below entry", "spec", "config: stop_loss_pct"),
 ("Take profit", lri("%.2f%%" % tp_pct) + " above entry", "spec", "config: take_profit_pct"),
 ("Position size", lri("%.1f%%" % pos_pct) + " of current equity per position", "spec", "config: position_pct"),
 ("Maximum positions", lri(int(cfg["max_positions"])), "spec", "config: max_positions"),
 ("Maximum deployment", lri("%.1f%%" % float(cfg["max_invested_pct"])) + " of equity", "spec", "config: max_invested_pct"),
 ("Spread cap", lri("%.2f%%" % spread_cap) + " of the mid, on the live IEX quote", "spec", "config: max_spread_pct"),
 ("Volume threshold", lri("%.1fx" % vol_mult) + " the baseline", "spec", "config: volume_mult"),
 ("Volume baseline definition", "average volume of the same minute of the day over the prior %d sessions, IEX on both sides" % vol_days, "spec", "config: vol_ref = same_minute_20d, vol_lookback_days; engine.py:%s" % loc('def load_vol_baseline').split(":")[1]),
 ("EMA period", lri(int(ema_p)) + " on one-minute closes", "spec", "config: ema_period, ema_timeframe"),
 ("Relative-strength benchmark", lri("QQQ") + ", gain from each stock's own open", "spec", "config: benchmark; engine.py:%s" % loc('bench = cfg.get("benchmark"').split(":")[1]),
 ("Slippage", lri("%.2f%%" % float(cfg["slippage_pct"])) + " per execution (modelled and recorded)", "spec", "config: slippage_pct, slippage_model_bps"),
 ("Commission", lri("$%.3f" % float(cfg["commission_per_share"])) + " per share", "spec", "config: commission_per_share"),
 ("Flat time", lri("%s ET" % cfg["flat_by"]), "spec", "config: flat_by"),
 ("Daily stop", lri("$%s" % n(stop_level, 0)) + " equity (%.1f%% of %s)" % (float(cfg["daily_stop_pct"]), n(start_capital, 0)), "spec", "config: daily_stop_pct, start_capital"),
 ("Starting capital", lri("$%s" % n(start_capital, 0)) + " virtual", "spec", "config: start_capital"),
 ("Cooldown after any real exit", lri("30 minutes") + ", measured from the exit time", "engine", "engine.py:%s (state: rule_changes)" % loc('if last_exit and mins_since(last_exit, now) < 30:').split(":")[1]),
 ("Decision clock", lri("every 5 minutes") + " from 09:25 to 16:05 ET", "engine", "scheduled wakes; not a config value"),
 ("Data feed", lri("IEX") + " for quotes, bars and the volume baseline", "engine", "config: data_feed (forced: the free Alpaca plan blocks SIP inside the last 15 minutes)"),
 ("Cash guard", lri("98%") + " of available cash, a ceiling on notional", "engine", "engine.py:%s" % loc('cash * 0.98)').split(":")[1]),
 ("EMA sample", "last 40 one-minute closes", "engine", "engine.py:%s" % loc('e9 = ema(closes[-40:]').split(":")[1]),
 ("Volume history window", lri("45 days") + " of one-minute bars, last %d sessions kept" % vol_days, "engine", "engine.py:%s" % loc('timedelta(days=45)').split(":")[1]),
 ("Fill wait", lri("10 seconds") + ", then the order is reconciled on the next cycle", "engine", "engine.py:%s" % loc('def await_fill').split(":")[1]),
 ("Universe", ", ".join(w["symbol"] for w in watch), "engine", "config: watchlist, ten NASDAQ-100 names picked for liquidity and range; his spec named the rules, not the tickers"),
]

F = json.load(open(f"{BASE}/doc/facts.json"))
blotter = st.get("blotter") or []
cycles = st.get("cycles")
shadow_closed = st.get("shadow_closed") or []
excluded = st.get("shadow_excluded") or []
shadow_pnl = sum(float(c.get("pnl") or 0) for c in shadow_closed)
realized = float(st.get("realized") or 0)
costs = json.load(open(f"{BASE}/portal_live.json")).get("costs") or {}

devs = [
 "<b>Five-minute decision clock.</b> The seven conditions are measured on one-minute candles, but the engine looks every five minutes, so four of every five closed candles are never scored. Measured today across 120 equity records: median spacing 3 minutes 51 seconds in session, six gaps longer than seven minutes, the worst in-session gap 10 minutes 7 seconds (15:20:07 to 15:30:14, a cycle no scheduled wake ran; it was run by hand at 15:30). The longest gap of the day is 48 minutes 21 seconds (08:36:48 to 09:25:09) and it is before the open, not a missed market cycle.",
 "<b>IEX feed.</b> The free Alpaca plan blocks the consolidated SIP tape inside the last fifteen minutes, so quotes, bars and the volume baseline are all IEX. IEX is real-time but a thin slice of the tape: the volume condition is noisier than it would be on full SIP, and the 0.30% spread cap filters very little because IEX quotes its own book (median spread across these ten names is about 0.19%).",
 "<b>Wake dependency.</b> Each cycle is a scheduled wake, not a daemon. If a wake is delayed, the cycle is delayed; if a wake is dropped, that cycle does not happen. Observed today: wake delivery has run one to three minutes late, and one cycle was missed at 11:07. Nothing in the engine can catch up a missed cycle.",
 "<b>Costs are shown net, but equity is not reduced by them.</b> Commission ($%s at $0.005 a share) and modelled slippage ($%s at 0.02%% of each execution's notional) are written on every fill and, since 13:08 ET, netted into the realised figure shown on the page: $%s gross becomes $%s net. The equity number itself is the paper account's own equity, which does not deduct those modelled costs. The net figure is the honest one." % (n(costs.get("commission_paid")), n(costs.get("slippage_modelled")), n(costs.get("gross_realized")), n(costs.get("net_realized"))),
 "<b>The false-stop mechanism, and what was done about it.</b> Twice today a thin IEX bid below the stop fired an exit while the stock was trading well above it: META at 11:43 on a bid of 680.00 with the last trade at 682.51, filling at 682.13 for a 64.67 loss, and AVGO at 13:28 on a bid of 342.57 with the last trade around 350.70, filling at 351.80 for a 67.17 gain. Both are recorded as stop-outs by the engine's own wording. Since 13:34 the exit check validates the quote first, so a bid outside the 0.30% spread cap can no longer fire a level; the refused quote is written to quotes.jsonl. AVGO's record carries the annotation that it was an invalid-quote exit and not a stop-out, and it has been removed from the no-re-entry list.",
 "<b>Exits fill at the next valid bid, not at the level.</b> The stop and the target are levels; the fill is whatever the first valid bid is at the next check. META's stop level was 680.44 and it filled at 682.13 (better); NFLX's target was 60.94 and it filled at 61.04 (better). On another day the same mechanism fills worse.",
 "<b>Stop and target are anchored on the ask paid, not the signal close.</b> The signal is scored on the candle close; the stop and target are computed from the ask at the moment of the order. The two differ by the drift between the candle and the fill, which the log records for every trade.",
 "<b>Volume baseline is the average of the last 20 sessions available, not a fixed calendar set.</b> It is built from a 45-day window of IEX one-minute bars, keeping the most recent 20 days that have that minute. If IEX history has gaps, fewer sessions contribute to that minute.",
 "<b>Partial fills are now handled, since 13:21:40 ET.</b> It happened live at 13:18 today: the AVGO buy for 57 shares came back partially filled at 3 shares and stayed working, which left the filled shares with no stop because the exit check skips symbols with a working order. The fix, which is an execution fix and not a trading rule: an exit on such a symbol cancels the working order, waits for the broker's confirmation, re-reads the position and sells what is actually held; a buy still incomplete at the next cycle has its remainder cancelled and is settled on the filled quantity with the levels recomputed from the average fill; and at 15:50 every pending order is cancelled and confirmed before anything is closed.",
 "<b>The chain covered only part of the log until 13:29:40 ET.</b> Each file carried its own chain, so the head published on the page was the decisions chain alone: it did not move while rejection records grew from 505 to 541 between 12:47 and 13:08, and it stayed at 8984330c across cycles 71 to 75 while rejections grew from 567 to 599. From 13:29:40 every append to every file advances one head, which is now published with its record count and a verified flag. The unprotected window runs from the open to 13:29:40 and holds 750 records: 7 decisions, 608 rejections, 8 fills, 10 shadow, 34 system and 83 equity. Those earlier records are still individually verifiable against their own file's chain, and the transition record names each file's head at the moment of the change.",
 "<b>Both remaining shadow trades are reconstructed, so the shadow figure is a reconstruction, not a live observation.</b> The shadow feature was added after the open, so the two that remain in the tally were rebuilt from the rejection log and IEX quote history and are marked as reconstructed on the portal and in the shadow CSV. The -467.99 and the 467.99 cap effect are therefore a reconstruction from the same data, not something the engine watched happen. Only one shadow was ever observed live (NFLX, 11:35) and it was excluded because it fell inside a cooldown the real account was under.",

 "<b>15:50 flat depends on a cycle actually running at 15:50 or 15:55.</b> The cycle schedule is every five minutes in hours 10 to 15, so its fires are 15:45, 15:50 and 15:55 and its last fire is 15:55. The 15:50 cycle is the one that flattens; 15:55 is the backstop. The 16:00 and 16:05 cycles cannot flatten anything, because the flatten condition requires the market to be open.",
 "<b>The stale docstring.</b> The comment block above <span class=\"mono\">compute_signal</span> still says the volume baseline is the median of the previous 20 one-minute bars and the spread cap is 0.05%. The code does neither: it uses the same-minute 20-session average and 0.30%. The code is what runs; the comment is out of date and is noted here rather than quietly edited.",
 "<b>The target.</b> +10%% in one session, long only, without leverage, is not reachable under these rules: a net winner adds about %.2f%% to the account, so the target needs roughly %d of them, and the session allows 8 to 14 round trips." % (F["win_pct"], F["trades_to_target"]),
]

approve = [
 ("VWAP trend exit (rule 20)", "Sells a position when the last trade falls below the session VWAP, before the stop is reached.", "A position then exits only at its stop, its target, or 15:50. It has not fired today, so removing it changes nothing that happened, but it would have exited failed breakouts earlier in other sessions."),
 ("30-minute cooldown after any real exit (rule 23)", "A stock that just exited cannot be entered again for 30 minutes, whatever the reason for the exit.", "Immediate re-entry after a target or a VWAP exit becomes possible. The no-re-entry-after-a-stop rule is his and stays either way. It blocked one entry today (NFLX at 11:30:47)."),
 ("The ask must also sit above the opening-range high (inside rule 7)", "Condition 1 needs the last candle to close above the range high AND the current ask to still be above it.", "A candle close above the range would be enough even if the price had already slipped back below it, so entries would fill slightly worse and more often."),
 ("Stop and target anchored on the decision ask, not the fill (rule 34)", "Levels are computed from the ask before the order, not from the price actually paid.", "Anchoring on the fill puts the stop and target exactly 0.65% and 1.30% from the entry. Today that would have moved MSFT's stop from 438.66 to 438.32 and its target from 447.27 to 446.94. He has already decided the partial-fill case: the average fill is used there."),
 ("Cash guard at 98% of available cash (rule 33)", "Caps the notional at 98% of cash so a slightly higher fill cannot overdraw the account.", "Sizing would be the minimum of 20% of equity and 40% of equity only. With 40% deployed the cash guard never binds, so removing it changes nothing unless the account is nearly fully invested."),
 ("Market orders with day time in force (rules 21 and 36)", "Entries and exits are market orders, day TIF, extended hours off.", "A limit at the ask or the bid would sometimes not fill at all, and a GTC order would survive the session. This is what makes a fill certain at the cost of price certainty."),
 ("Working orders and exits (rule 16)", "A pending sell still makes the exit skip the symbol, so the engine cannot sell twice. A pending buy no longer skips: since 13:21:40 the exit cancels it, waits for confirmation and sells the quantity actually held.", "Reverting to the old blind skip would leave the filled part of a partially filled buy with no stop, and would skip it at the flat time as well - the AVGO case at 13:18 today."),
 ("Only completed candles, at least 60 seconds old (rule 5)", "The engine never reads a forming candle.", "A forming candle would make signals flicker and would not be reproducible from the log afterwards."),
 ("A halt persists for the rest of the session (rule 4)", "Once the daily stop is hit, the flag stays set and blocks every entry until the next session.", "Without it the engine could re-enter the moment equity ticked back above 98,000."),
 ("The ten-name universe (config)", "NVDA, TSLA, AAPL, MSFT, AMZN, META, GOOGL, AVGO, AMD, NFLX.", "A different list changes every signal the engine can ever see. His specification named the rules, not the tickers."),
 ("The five-minute decision clock", "One cycle every five minutes, so four of every five closed candles are never scored.", "A one-minute clock, or a stream, would score every candle and remove the blind spot. It is the largest single difference between this engine and the strategy as written."),
 ("The IEX data feed", "Quotes, bars and the volume baseline all come from IEX.", "Nothing to remove: the free plan blocks SIP inside the last fifteen minutes. SIP is a purchase, not a code change."),
]
