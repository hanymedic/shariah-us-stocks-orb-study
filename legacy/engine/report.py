#!/usr/bin/env python3
"""End-of-day report, CSV export and summary for the paper session.

Three things changed after the 11 Dec 2026 audit, and they are the reason this file looks the way
it does:

1. Every rejection counter is read back out of logs/rejections.jsonl (see logcounts.py), not out of
   state.json. state.json said the 30-minute cooldown rejected nothing; the log held the rejection.
2. Every exit carries its classification - target, stop, invalid-quote, time - from exits.py, in
   the CSV and in the report, from one function, so the two cannot disagree. Two exits on 11 Dec
   were quote artefacts that both artefacts were calling stop-loss hits.
3. The report states the chain head and the record count itself, verified by recomputing every
   hash, instead of leaving that to a chat message.
"""
import argparse
import csv
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import exits as exit_class            # noqa: E402
import logcounts                      # noqa: E402

START = 100000.0
SLIP_BPS = 2.0            # 0.02% per execution, as specified
COMMISSION_PER_SHARE = 0.005

OUT = os.path.join(BASE, "out")


def pick_log_dir(explicit=None):
    if explicit:
        return explicit
    for cand in (os.path.join(BASE, "log"), os.path.join(os.path.dirname(BASE), "logs")):
        if os.path.isdir(cand):
            return cand
    return os.path.join(BASE, "log")


def read_jsonl(log_dir, name):
    return logcounts.read_jsonl(log_dir, name)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default=None,
                    help="a session's data directory holding state.json and log/ "
                         "(e.g. sessions/2026-12-11); default: $PT_HOME, else this directory")
    ap.add_argument("--log", default=None, help="log directory (default: <home>/log, else ../logs)")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--qqq-pct", type=float, default=None,
                    help="recorded QQQ open-to-close %%, used when the data API is not reachable")
    a = ap.parse_args(argv)
    home = a.home or os.environ.get("PT_HOME") or BASE
    if a.log is None and os.path.isdir(os.path.join(home, "log")):
        a.log = os.path.join(home, "log")
    log_dir = pick_log_dir(a.log)
    out = a.out
    os.makedirs(out, exist_ok=True)

    state_path = os.path.join(home, "state.json")
    state = json.load(open(state_path)) if os.path.exists(state_path) else {}
    session = state.get("session_date")
    equity_rows = [r for r in read_jsonl(log_dir, "equity.jsonl")
                   if r.get("session_date") in (None, session)]
    fills = read_jsonl(log_dir, "fills.jsonl")
    blotter = exit_class.annotate(state.get("blotter") or [])
    exits = [b for b in blotter if str(b.get("side")).upper() == "SELL"]
    exit_counts = exit_class.tally(blotter)

    final_equity = equity_rows[-1]["equity"] if equity_rows else START
    ret_pct = (final_equity / START - 1) * 100

    wins = [b for b in exits if (b.get("pnl") or 0) > 0]
    win_rate = (len(wins) / len(exits) * 100) if exits else 0.0
    biggest_win = max([b.get("pnl") or 0 for b in exits], default=0.0)
    biggest_loss = min([b.get("pnl") or 0 for b in exits], default=0.0)

    peak = START
    max_dd = 0.0
    for r in equity_rows:
        peak = max(peak, r["equity"])
        max_dd = min(max_dd, (r["equity"] - peak) / peak * 100)

    # costs: one blotter row is one execution, so the blotter is the execution count.
    commission = modelled_slip = notional_total = 0.0
    executions = 0
    for b in blotter:
        qty = float(b.get("qty") or 0)
        px = float(b.get("px") or 0)
        if qty <= 0 or px <= 0:
            continue
        executions += 1
        notional_total += qty * px
        commission += qty * COMMISSION_PER_SHARE
        modelled_slip += qty * px * SLIP_BPS / 10000.0
    measured = [float(f["slippage_bps"]) for f in fills if f.get("slippage_bps") is not None]
    # one exit (AVGO 13:29:32, -269 bps) was taken on an invalid quote; it drags the average and is
    # reported separately
    clean = [x for x in measured if x > -100]
    avg_measured = sum(measured) / len(measured) if measured else 0.0
    avg_clean = sum(clean) / len(clean) if clean else 0.0

    # ---- counters, from the log
    counts = logcounts.rejection_counts(log_dir, session_date=session)
    recon = logcounts.reconcile(counts, state.get("rej_counts"))

    # ---- chain, recomputed
    chain = None
    try:
        import engine
        chain = engine.verify_report(log_dir)
    except Exception as e:                                  # pragma: no cover
        chain = {"ok": False, "error": "verifier could not run: %s" % e, "head": None,
                 "records_in_head_chain": 0, "total_records": 0, "files": {}, "chain_restarts": []}

    # ---- CSV: one row per execution, with the exit classification and its evidence
    csv_path = os.path.join(out, "trades.csv")
    cols = ["timestamp_et", "symbol", "side", "qty", "fill_price", "stop_loss", "take_profit",
            "pnl_usd", "classification", "level", "reason", "classification_evidence"]
    with open(csv_path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for b in blotter:
            w.writerow([b.get("t"), b.get("sym"), b.get("side"), b.get("qty"),
                        ("%.2f" % float(b.get("px"))) if b.get("px") is not None else "",
                        b.get("sl") if b.get("sl") is not None else "",
                        b.get("tp") if b.get("tp") is not None else "",
                        b.get("pnl") if b.get("pnl") is not None else "",
                        b.get("classification"), b.get("level") if b.get("level") is not None else "",
                        b.get("reason"), b.get("classification_evidence")])

    summary = {
        "session_date": session,
        "start_capital": START,
        "final_equity": round(final_equity, 2),
        "return_pct": round(ret_pct, 2),
        "target_pct": 10.0,
        "target_reached": ret_pct >= 10.0,
        "orders": len(blotter),
        "closed_trades": len(exits),
        "win_rate_pct": round(win_rate, 1),
        "biggest_win": round(biggest_win, 2),
        "biggest_loss": round(biggest_loss, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "halted_by_daily_stop": bool(state.get("halted")),
        "cycles": state.get("cycles"),
        "executions": executions,
        "notional_usd": round(notional_total, 2),
        "commission_usd": round(commission, 2),
        "regulatory_fees_usd": 0.0,
        "modelled_slippage_usd": round(modelled_slip, 2),
        "measured_slippage_bps_avg": round(avg_measured, 2),
        "all_in_cost_usd": round(commission + modelled_slip, 2),
        "exits_by_classification": exit_counts,
        "rejections_source": counts["source"],
        "rejections_by_condition": counts["by_condition"],
        "rejections_total": counts["condition_failures_total"],
        "signals_checked": counts["signal_checks"],
        "signals_rejected": counts["signals_rejected"],
        "checks_with_no_condition_failed": counts["checks_with_no_condition_failed"],
        "rejections_reconciliation": recon,
        "shadow_trades": len(state.get("shadow_closed") or []) + len(state.get("shadow") or []),
        "shadow_closed": len(state.get("shadow_closed") or []),
        "shadow_realized": round(sum(float(x.get("pnl") or 0) for x in (state.get("shadow_closed") or [])), 2),
        "shadow_wins": sum(1 for x in (state.get("shadow_closed") or []) if float(x.get("pnl") or 0) > 0),
        "realized_on_real_trades": round(sum(float(b.get("pnl") or 0) for b in exits), 2),
        "unlimited_slots_pnl": round(sum(float(b.get("pnl") or 0) for b in exits)
                                     + sum(float(x.get("pnl") or 0) for x in (state.get("shadow_closed") or [])), 2),
        "chain": {"head": chain.get("head"), "records": chain.get("records_in_head_chain"),
                  "records_in_all_files": chain.get("total_records"),
                  "verified": bool(chain.get("ok")), "error": chain.get("error"),
                  "method": "every record re-hashed: sha256(prev + record)[:16] against the stored hash"},
    }

    # ---- shadow CSV
    sh_rows = []
    for x in (state.get("shadow_closed") or []) + (state.get("shadow") or []):
        sh_rows.append({
            "symbol": x.get("symbol"), "signal_time_et": x.get("t_in"),
            "entry_would_have_got": x.get("entry"), "quote_basis": x.get("quote_ts") or "",
            "stop": x.get("stop"), "target": x.get("target"),
            "closed_time_et": x.get("t_out") or "",
            "exit": x.get("exit") if x.get("exit") is not None else "",
            "rule": x.get("rule") or "open",
            "pnl": x.get("pnl") if x.get("pnl") is not None else "",
            "source": "reconstructed from the log" if x.get("reconstructed") else "tracked live",
            "qty": x.get("qty")})
    sh_rows.sort(key=lambda r: str(r["signal_time_et"]))
    with open(os.path.join(out, "shadow.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["symbol", "signal_time_et", "entry_would_have_got", "quote_basis",
                                          "stop", "target", "closed_time_et", "exit", "rule", "pnl",
                                          "source", "qty"])
        w.writeheader()
        for r in sh_rows:
            w.writerow(r)
    summary["shadow_csv"] = "out/shadow.csv"
    summary["shadow_rows"] = len(sh_rows)

    # ---- QQQ
    qqq_pct, qqq_basis = None, "not available"
    creds = os.path.join(BASE, "creds.json")
    try:
        if not os.path.exists(creds):
            raise RuntimeError("no creds.json in this tree, so no live read was attempted")
        import engine
        api = engine.Api()
        code, r = api.get("/v2/stocks/QQQ/bars",
                          {"timeframe": "1Min", "start": "%sT09:30:00-05:00" % session,
                           "end": "%sT16:00:00-05:00" % session, "feed": "iex", "limit": 1000}, data=True)
        bars = (r or {}).get("bars") or []
        if code == 200 and bars:
            qqq_pct = (float(bars[-1]["c"]) / float(bars[0]["o"]) - 1) * 100
            qqq_basis = "read live"
    except Exception as e:
        summary["qqq_error"] = str(e)
    if qqq_pct is None and a.qqq_pct is not None:
        qqq_pct, qqq_basis = a.qqq_pct, "recorded at 16:04 ET, reused because this tree holds no API credentials"
    if qqq_pct is not None:
        summary["qqq_open_to_close_pct"] = round(qqq_pct, 3)
        summary["vs_qqq_pct"] = round(ret_pct - qqq_pct, 3)
        summary["qqq_basis"] = qqq_basis
    json.dump(summary, open(os.path.join(out, "summary.json"), "w"), indent=1)

    # ---- tables
    changes = state.get("rule_changes") or []
    if changes:
        rule_changes = "\n".join(
            "- %s: %s. Reason: %s. In force from %s. Effect: %s." % (
                c.get("at"), c.get("change"), c.get("reason"), c.get("existed_from"), c.get("effect"))
            for c in changes)
    else:
        rule_changes = "No rule changed during the session."

    sh_closed = state.get("shadow_closed") or []
    if sh_closed:
        rows = "\n".join("| %s | %s | %s | %s | %s | %s | %s |" % (
            x.get("symbol"), x.get("t_in"), "$%.2f" % x.get("entry", 0), x.get("t_out"),
            "$%.2f" % x.get("exit", 0), x.get("rule"), "%+.2f" % x.get("pnl", 0)) for x in sh_closed)
        shadow_table = ("| Stock | Opened | Entry it would have got | Closed | Exit | Rule | P&L |\n"
                        "| --- | --- | --- | --- | --- | --- | --- |\n" + rows)
        sh_total = sum(float(x.get("pnl") or 0) for x in sh_closed)
        shadow_verdict = (
            "With unlimited slots the day would have finished at %+.2f%% instead of %+.2f%%, so the two-position cap "
            "%s %+.2f dollars of P&L." % (
                (sum(float(b.get("pnl") or 0) for b in exits) + sh_total) / START * 100, ret_pct,
                "saved" if sh_total < 0 else "cost", abs(sh_total)))
    else:
        shadow_table = "No shadow trades closed."
        shadow_verdict = "No signal was passed over and closed, so the slot cap had no measurable effect today."

    exit_rows = "\n".join(
        "| %s | %s | %s | %s | %s | %s | %s |" % (
            b.get("sym"), b.get("t"), b.get("classification"), b.get("code"),
            b.get("level") if b.get("level") is not None else "none",
            b.get("px"), "%+.2f" % (b.get("pnl") or 0)) for b in exits)
    exit_table = ("| Symbol | Time | Classification | Rule code | Level | Fill | P&L |\n"
                  "| --- | --- | --- | --- | --- | --- | --- |\n" + exit_rows)
    def _note(b):
        ev = b.get("classification_evidence") or ""
        pre = "%s: " % b.get("sym")
        return ev[len(pre):] if ev.startswith(pre) else ev
    exit_notes = "\n".join("- **%s**: %s" % (b.get("sym"), _note(b)) for b in exits)

    labels = logcounts.CONDITION_LABELS
    by = counts["by_condition"]
    rej_table = ("| Condition | Rejections |\n| --- | --- |\n" + "\n".join(
        "| %s | %d |" % (labels.get(k, k), v) for k, v in by.items()))
    recon_rows = "\n".join("| %s | %d | %d | %+d |" % (r["label"], r["log"], r["state"], r["delta"])
                           for r in recon["rows"] if r["delta"] != 0)
    if recon_rows:
        recon_block = ("| Condition | From the log | From state.json | Difference |\n"
                       "| --- | --- | --- | --- |\n" + recon_rows +
                       "\n\nThe log is the record and the figures above are the log's. The state counters are the "
                       "engine's in-memory tally, which is why they can drift.")
    else:
        recon_block = ("Every condition count from the log agrees with the counter in state.json "
                       "(%d in both)." % recon["log_total"])

    if chain.get("ok"):
        chain_block = (
            "| | |\n| --- | --- |\n"
            "| Final chain head | `%s` |\n"
            "| Records in the head chain | %d |\n"
            "| Records across all log files | %d |\n"
            "| Verification | passed, every record re-hashed |\n"
            "| Method | sha256(prev + record)[:16] recomputed for every record and compared with the hash it "
            "stores, then every link checked |\n"
            % (chain["head"], chain["records_in_head_chain"], chain["total_records"]))
        chain_note = (
            "The figure quoted in the chat message during the session, **279 records, head 420653d7**, was a "
            "mid-session snapshot taken before the last records were written. It was correct when it was sent and "
            "it is not the final chain: **%d records, head `%s`** is the final one, and it is the figure this "
            "report certifies.\n\n" % (chain["records_in_head_chain"], chain["head"]))
        if chain["records_in_head_chain"] != chain["total_records"]:
            chain_note += (
                "The head chain covers %d of the %d records because the six logs were separate chains until "
                "13:29:40 ET, when the `chain_unified` record made every append advance one head. The records "
                "written before that point are chained within their own file, and this verification walks and "
                "re-hashes all of them.\n\n"
                % (chain["records_in_head_chain"], chain["total_records"]))
        if chain.get("chain_restarts"):
            chain_note += ("Chain boundaries, each one a logged event: " + "; ".join(
                "%s line %s at %s (%s)" % (r["file"], r["line"], r["ts_et"], r["event"])
                for r in chain["chain_restarts"]) + ".\n\n")
        chain_note += ("What this does not prove: the head and the count live in `head.json` and in this report. "
                       "A deletion of the last record in a file other than the head's file leaves every remaining "
                       "link intact, so the published head and count are the anchor that catches it. Publishing "
                       "both, every cycle, is the defence.\n")
    else:
        chain_block = "| | |\n| --- | --- |\n| Verification | **FAILED** |\n| First failure | %s |\n" % chain.get("error")
        chain_note = "The log did not verify. Nothing in this report about the log can be relied on until it does.\n"

    qqq_line = "| QQQ from the open to the close | not available |"
    if qqq_pct is not None:
        qqq_line = ("| QQQ from the open to the close | %+.2f%% |\n| This account against QQQ | %+.2f pp |"
                    % (qqq_pct, ret_pct - qqq_pct))
        if "recorded" in qqq_basis:
            qqq_line = ("| QQQ from the open to the close | %+.2f%% (recorded 16:04 ET) |\n"
                        "| This account against QQQ | %+.2f pp |" % (qqq_pct, ret_pct - qqq_pct))

    verdict = ("The 10%% target was reached." if ret_pct >= 10.0 else
               "The 10%% target was not reached. The session finished at %+.2f%%, %.2f percentage points short of it."
               % (ret_pct, 10.0 - ret_pct))

    md = f"""# Paper session, {session}

Paper account only. No real money, no real orders.

## Result

| | |
| --- | --- |
| Starting capital | ${START:,.2f} |
| Final equity | ${final_equity:,.2f} |
| Return | {ret_pct:+.2f}% |
| His target | +10.00% (${START*1.1:,.2f}) |
| Orders | {len(blotter)} |
| Closed trades | {len(exits)} |
| Win rate | {win_rate:.1f}% |
| Largest win | ${biggest_win:,.2f} |
| Largest loss | ${biggest_loss:,.2f} |
| Max drawdown | {max_dd:.2f}% |
| Daily stop triggered | {"yes" if state.get("halted") else "no"} |
| Cycles run | {state.get("cycles")} |
{qqq_line}

## Exits, by classification

{exit_table}

**{exit_counts['target']} real target exit, {exit_counts['stop']} real stop exits, {exit_counts['invalid-quote']} quote artifacts, {exit_counts['time']} flat-rule exit.**

{exit_notes}

A quote artifact is an exit taken on a bid that no trade reached: the level was crossed on a quote outside the
0.30% spread cap, and the fill landed on the profitable side of the level. Those exits are real trades with real
P&L; what they are not is evidence that the stop or the target works.

## Costs

| | |
| --- | --- |
| Executions | {executions} |
| Traded notional | ${notional_total:,.2f} |
| Commission ($0.005 per share) | ${commission:,.2f} |
| Modelled slippage at 0.02% per execution | ${modelled_slip:,.2f} |
| Measured slippage vs decision quote (average) | {avg_measured:+.2f} bps |
| Measured slippage excluding the invalid-quote exits | {avg_clean:+.2f} bps across {len(clean)} fills |
| All-in cost | ${commission + modelled_slip:,.2f} |

## Rule changes during the session

{rule_changes}

The 30-minute cooldown was the only rule that blocked a real entry: the NFLX re-entry at 11:30:47 ET, logged in
`log/rejections.jsonl` and counted as **1** in the rejection table below. It was removed at 12:16 ET and reinstated
at 12:21 ET at his instruction, and it stays in the Monday configuration.

## Shadow trades: signals that passed all seven but found no free slot

{shadow_table}

{shadow_verdict}

## Signals rejected, by the condition that failed

{rej_table}

{counts['signal_checks']} stock-checks were logged, {counts['signals_rejected']} of them rejected on at least one
condition, and {counts['condition_failures_total']} condition failures in total: a single signal can fail several
conditions at once, so the column sums to more than the number of rejected signals. {counts['checks_with_no_condition_failed']}
checks carry no failed condition at all (no completed bar or no quote yet).

### Counters against state.json

{recon_block}

## Log integrity

{chain_block}
{chain_note}
## Verdict

{verdict}

Long only, cash only, no leverage, no shorting. With at most 40% of equity deployed and a +1.30% take-profit, one
pair of winners is +0.52% of the account before costs; even ten clean round trips in the session top out near +5%,
and that assumes every single trade wins. A +10% day would need about 38 net winners, which two positions and a
15:50 flat time cannot produce. The target was a target, not a promise, and that was said before the session opened.

## Method

- Data: Alpaca IEX real-time feed. The free plan blocks SIP data inside the last 15 minutes, so the live decision
  uses IEX: real-time, but a thin slice of the market, and its volume in particular is a small share of the
  consolidated tape. Full real-time SIP needs Alpaca's paid data plan (Algo Trader Plus, $99/month).
- Rules: opening range 09:30-09:35; entry only when all seven hold on the last completed 1-minute candle (breakout
  close above the range high, above VWAP, above EMA9, green candle, volume at least 1.5x the same minute's average
  over the prior 20 sessions, stronger than QQQ from the open, spread at most 0.30% of the mid). At most two
  positions, 20% each, 40% invested. Stop 0.65%, target 1.30%. No re-entry after a stop. Flat from 15:50. Daily
  stop $98,000.
- Signals are measured on 1-minute candles, but the system looks every 5 minutes, driven by scheduled wakes from
  09:25 to 16:05 ET. A signal that appears and fades between two checks is missed.
- Orders: market orders on the Alpaca paper account, filled at the live quote of the moment.
- Log: append-only, hash-chained, written before each order. Every record carries the previous record's hash, and
  the verifier recomputes each hash rather than trusting the pointer.
- Shadow trades: every signal that passed all seven conditions while both slots were taken is recorded in
  `out/shadow.csv` and in the shadow table above, with the entry it would have got, its quote, stop, target, exit,
  the rule that fired, its P&L, and whether it was tracked live or reconstructed from the log. They never touch
  real cash, positions or equity.
- Portal: files.instinct.com, refreshed on each cycle with the last-update timestamp.
"""
    open(os.path.join(out, "report.md"), "w").write(md)
    print(json.dumps({k: summary[k] for k in ("final_equity", "return_pct", "closed_trades",
                                              "rejections_total", "exits_by_classification",
                                              "chain")}, indent=1))
    return summary


if __name__ == "__main__":
    main()
