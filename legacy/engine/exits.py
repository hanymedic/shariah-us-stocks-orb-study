"""One classification per exit, derived from the record, shared by the CSV and the report.

Why this file exists
--------------------
The 11 Dec 2026 blotter carried the fact that the AVGO exit was taken on an invalid quote
(`exit_validity: invalid_quote`), and the META exit carried the same story in its evidence lines
(bid 680.00 at the decision while the last trade was 682.51, fill 682.13, above the 680.44 stop it
was labelled as hitting). Neither fact reached trades.csv or the end-of-day report, so both
artefacts still called those two exits "stop-loss hits": 2 stops on paper, 0 real ones.

The classification is derived once, here, from the record itself, and both artefacts read it from
this module. Nothing here rewrites history: the recorded reason stays verbatim in its own column,
and the classification sits beside it with the evidence for the call.

The four classifications are the ones the user asked for: target, stop, invalid-quote, time.
`daily-stop` was added by the 12 Dec 2026 audit: the daily-stop liquidation's reason says
"flatten", and the reason heuristic used to file it under the 15:50 time rule.
`trend` exists because the VWAP trend exit was live on 11 Dec 2026 (it fired on nothing that day
and is scheduled for removal on the Monday build); if a record ever carries it, it must not be
silently folded into one of the four.
"""
import re

CLASSES = ("target", "stop", "invalid-quote", "time", "trend", "daily-stop")

# A fill this far from the quoted breach price, on the profitable side of the level, is a quote
# artefact rather than ordinary slippage. 0.10% of the fill: on a $680 stock that is 68 cents.
DRIFT_TOLERANCE = 0.001


def _f(v):
    try:
        return float(v)
    except Exception:
        return None


def _breach_price(reason):
    """The price the record quotes as having crossed the level, e.g. 'stop-loss hit (680.00 <= 680.44)'.

    That number is the quote the engine saw at the decision, not the fill. Comparing it with the
    fill is what separates a real level exit (fill lands on the breach price, plus or minus normal
    slippage) from an exit taken on a quote the market never traded at.
    """
    m = re.search(r"\(\s*([0-9]+(?:\.[0-9]+)?)\s*(?:<=|>=)", reason or "")
    return float(m.group(1)) if m else None


def _from_reason(reason):
    r = (reason or "").lower()
    if "daily stop" in r or "daily_stop" in r:
        return "daily-stop"      # checked first: "daily stop hit - flatten" also contains "flat"
    if "take-profit" in r or "target" in r:
        return "target"
    if "stop-loss" in r or "stop loss" in r:
        return "stop"
    if "flat" in r or "time stop" in r or "تصفية" in r:
        return "time"
    if "vwap" in r or "trend" in r:
        return "trend"
    return None


def classify(rec, entry_levels=None):
    """Classify one exit record from the blotter.

    Returns (classification, evidence). evidence is one sentence naming the numbers the call rests
    on, so a reader can check it without opening the log.

    Order of evidence:
      1. an explicit exit_validity on the record wins: invalid_quote -> invalid-quote; valid -> the
         rule code stands, because a real stop can fill a little above its level when the price
         bounces in the second the market order takes (sell_all records it since 12 Dec 2026);
      2. otherwise the fill against the level it claims, and against the price the record quotes as
         having crossed it: a stop that filled ABOVE its level, well away from the quoted breach
         price, was not reached by any trade, so the level was crossed on a quote nobody could have
         traded on -> invalid-quote;
      3. otherwise the rule code, or the recorded reason text when the code is generic.
    """
    sym = rec.get("sym") or rec.get("symbol") or "?"
    code = str(rec.get("code") or rec.get("rule") or "").strip().lower()
    px = _f(rec.get("px") if rec.get("px") is not None else rec.get("exit"))
    level = _f(rec.get("level"))
    if level is None and entry_levels:
        if code == "stop":
            level = _f(entry_levels.get("stop"))
        elif code == "target":
            level = _f(entry_levels.get("target"))
    explicit = str(rec.get("exit_validity") or "").strip().lower().replace("_", "-")

    if explicit in ("invalid-quote", "invalidquote"):
        return "invalid-quote", (
            f"{sym}: recorded with exit_validity=invalid_quote; fill {px} on a quote outside the "
            f"0.30% spread cap, so the level was crossed on a bid nobody could have traded on.")

    if code in ("daily_stop", "daily-stop"):
        code = "daily-stop"
    kind = code if code in ("target", "stop", "time", "trend", "daily-stop") else _from_reason(rec.get("reason"))
    if kind in ("target", "stop") and explicit == "valid":
        return kind, (
            f"{sym}: {kind}" + (f" at {level:.2f}" if level is not None else "")
            + f", filled {px}; the quote was inside the spread cap at the decision (exit_validity=valid), "
            f"so this is a real level exit.")
    if kind in ("target", "stop") and px is not None and level is not None:
        breach = _breach_price(rec.get("reason"))
        wrong_side = (kind == "stop" and px > level) or (kind == "target" and px < level)
        drift = abs(px - breach) / px if (px and breach) else 0.0
        if wrong_side and drift > DRIFT_TOLERANCE:
            return "invalid-quote", (
                f"{sym}: labelled a {kind} at {level:.2f} on a quote of {breach:.2f}, but filled at "
                f"{px:.2f} ({px - level:+.2f} to the level, {drift * 100:.2f}% away from the quoted "
                f"breach price). No trade reached the level; the fill landed on the profitable side.")
        return kind, (
            f"{sym}: {kind} at {level:.2f}, breach quoted at {breach if breach else px:.2f}, filled "
            f"{px:.2f} ({px - level:+.2f} to the level), a real level exit.")
    if kind == "daily-stop":
        return "daily-stop", f"{sym}: liquidated by the daily stop (equity under the day's floor); filled {px}."
    if kind == "time":
        return "time", f"{sym}: exit by the 15:50 flat rule, not a level; filled {px}."
    if kind == "trend":
        return "trend", f"{sym}: exit on the VWAP trend rule at {level}, filled {px}."
    return "unclassified", f"{sym}: no rule code and no level in the record; needs a human read."


def annotate(blotter):
    """Classify every exit in a blotter, carrying the entry's stop and target onto its exit row.

    The AVGO exit row was written by the reconcile path with sl/tp null, so the CSV showed an exit
    with no levels at all. The levels live on the entry row for the same symbol; this carries them
    across instead of leaving the exit row blank.
    """
    entries = {}
    for b in blotter:
        if str(b.get("side") or "").upper() == "BUY":
            entries[b.get("sym")] = {"stop": b.get("sl"), "target": b.get("tp"), "t": b.get("t"),
                                     "px": b.get("px")}
    out = []
    for b in blotter:
        row = dict(b)
        if str(b.get("side") or "").upper() == "SELL":
            ent = entries.get(b.get("sym")) or {}
            if row.get("sl") is None:
                row["sl"] = ent.get("stop")
            if row.get("tp") is None:
                row["tp"] = ent.get("target")
            cls, why = classify(row, ent)
            row["classification"] = cls
            row["classification_evidence"] = why
        else:
            row["classification"] = "entry"
            row["classification_evidence"] = ""
        out.append(row)
    return out


def tally(annotated):
    """Counts by classification, for the report and the summary."""
    counts = {c: 0 for c in CLASSES}
    counts["unclassified"] = 0
    for r in annotated:
        if str(r.get("side") or "").upper() == "SELL":
            k = r.get("classification") or "unclassified"
            counts[k] = counts.get(k, 0) + 1
    counts["exits"] = sum(v for k, v in counts.items() if k in CLASSES or k == "unclassified")
    counts["real_level_exits"] = counts["target"] + counts["stop"]
    return counts
