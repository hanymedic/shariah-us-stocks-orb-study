"""The seven entry conditions of §4 and the guards of §5, computed from bars up to the minute.

Nothing here reads beyond the current bar: every series is a prefix over bars[0..i]. The volume
baseline is the same minute's average over the prior 20 sessions and never includes today (§11.1,
11.2).
"""
import math

EMA_PERIOD = 9
VOL_MULT = 1.5
MAX_SPREAD_PCT = 0.30
MAX_BAR_AGE_S = 180.0
ENTRY_FIRST_I = 8      # the bar closing at 09:39

# R7: the last entry is decided this many minutes before the SALE, not at a fixed index. The sale is
# flat_i - ten minutes before whatever close that session has - so on a normal day the last entry is at
# 15:30, on a 13:00 session at 12:30, and on a session whose close nobody has listed yet it is still
# twenty minutes before that session's own sale. The owner's rule, 13 Dec: "the last entry is twenty
# minutes before the sale on every session." Two hard-coded indices (a normal one and a short one) would
# satisfy today's calendar and fall outside it the first time a session closes at a time nobody wrote
# down - a scheduled early close, a halt-driven close, a calendar change.
from ..signals import ENTRY_RUNWAY_MIN      # one constant for both trees
from ..signals import ema as _live_ema      # A2B-51: the warm-up rule and the value come from live


def entry_last_i(flat_i):
    """The bar whose close carries the last entry: twenty minutes before the flatten.

    `flat_i` is the bar the session is sold on, and it is derived from the session's own close
    (`close_i - FLATTEN_BEFORE_CLOSE_MIN`), so this needs to know nothing about the session's length.
    """
    return int(flat_i) - ENTRY_RUNWAY_MIN
# The session's last bar and the flatten are both derived from the exchange's close, not declared as
# constants of their own: a normal session closes at 16:00 (bar 389) and the flatten is ten minutes
# before the close, at the bar closing 15:50 (379). A half day closes at 13:00 (bar 209), so the same
# rule flattens at 12:50 (199). One number in one place: a third session length needs no third constant.
SESSION_CLOSE_I = 389   # the bar closing at 16:00 (bar i closes at 09:30 + i + 1 minutes)
FLATTEN_BEFORE_CLOSE_MIN = 10
FLAT_I = SESSION_CLOSE_I - FLATTEN_BEFORE_CLOSE_MIN    # 379: the bar closing at 15:50


def typical(b):
    """The price a minute's volume is weighted by, the same way in both trees.

    R4: the store's own `vw` when the bar carries it, and the typical price only when it does not. The
    live `session_vwap` reads `vw` first; computing (h+l+c)/3 here made the replay's VWAP a different
    number from the live one on every bar that had a VWAP, so a five-year replay measured a condition
    the live engine never applies.
    """
    vw = b.get("vw")
    if vw:
        return float(vw)
    return (b["h"] + b["l"] + b["c"]) / 3.0


EMA_WINDOW = 40        # the EMA is over the last 40 closes, not the whole prefix from the open


class Series:
    """Prefix series for one symbol's day: ORH, VWAP, EMA9.

    EMA9 is the last EMA_WINDOW closes, not the whole session. The two differ by the seed's residual
    weight, which is small but is still a different definition from the one the spec names, and the
    difference is largest right after the open where the entry window lives.
    """

    def __init__(self, bars):
        self.bars = bars
        self.orh = None
        self.vwap = []
        self.ema = []
        pv = 0.0
        vv = 0.0
        k = 2.0 / (EMA_PERIOD + 1.0)
        q = 1.0 - k
        # The EMA is over the last EMA_WINDOW closes. That is the same recursion restarted at the
        # window's first close, which equals S_n - q^w * S_(n-w) + q^w * c_(n-w+1) where
        # S_n = sum over j <= n of k * c_j * q^(n-j): O(1) per bar, exactly, rather than O(window).
        S = []            # S over the closes seen so far, in order
        closes = []
        for b in bars:
            if b is None:                    # a minute the name has no bar in: absent, not zero
                self.vwap.append(pv / vv if vv > 0 else None)
                self.ema.append(None)
                continue
            pv += typical(b) * b["v"]
            vv += b["v"]
            self.vwap.append(pv / vv if vv > 0 else b["c"])
            closes.append(b["c"])
            n = len(closes) - 1
            S.append(k * b["c"] + q * (S[-1] if S else 0.0))
            if len(closes) < EMA_WINDOW:
                # A2B-51: EMA9 is not available until NINE present closes, which is what the live engine
                # requires (`len(closes) >= period`) - a missing minute is not a close and does not count
                # toward the warm-up. The recursion used to be seeded at the first close, so the replay
                # emitted a number at the eighth close and could judge condition 3 on a minute live would
                # not judge: with eight closes live gives None and the replay gave 100.39732736000003.
                # The spec does not settle the warm-up period; this is the owner's ruling (
                # 2026-12-13): wait for nine actual closes, because the replay exists to answer whether
                # live could have entered with the data available at that moment, and it could not.
                # The value below the 40-close window is live's own function, so the two cannot drift.
                self.ema.append(float(_live_ema(closes, EMA_PERIOD))
                                if len(closes) >= EMA_PERIOD else None)
            else:
                self.ema.append(S[n] - (q ** EMA_WINDOW) * S[n - EMA_WINDOW]
                                + (q ** EMA_WINDOW) * closes[n - EMA_WINDOW + 1])
        # The opening range is 09:30-09:34 and only those candles, computed from the candles that
        # exist in that window (§2, CL-5): a missing minute is an absence, not a gap, so a name with
        # four of the five trades on the four. A name with NO candle in the window has no range,
        # condition 1 cannot hold and it does not trade that day (§4) - starting its range at its
        # first available minute would be a different strategy (the owner, 2026-12-12).
        first = [bars[i] if i < len(bars) else None for i in range(5)]
        present = [b for b in first if b is not None]
        if present:
            self.orh = max(b["h"] for b in present)

    def at(self, i):
        v = self.vwap[i] if i < len(self.vwap) else None
        e = self.ema[i] if i < len(self.ema) else None
        return {"orh": self.orh, "vwap": v, "ema9": e}


VOLUME_SESSIONS = 20


def volume_baseline(history, symbol, i, sessions=VOLUME_SESSIONS):
    """Mean volume of the same minute over the prior `sessions` sessions, or None.

    SPEC §4 condition 5 asks for the same minute's average over the prior 20 sessions. Averaging
    whatever happens to be there made the first 20 sessions of the run and every mid-run listing
    compare against a shorter history than the rule allows, while the ranking in the same engine
    enforced the full 20.
    """
    from .. import signals as live
    rows = [(d, bars) for d, bars in (history.get(symbol) or [])]
    if len(rows) < sessions:
        return None
    byday = {}
    for d, bars in rows:
        b = bars[i] if i < len(bars) else None
        if b is not None:
            byday.setdefault(str(d), []).append(float(b.get("v") or 0))
    # R5: the same function the live tree uses. A session with no bar in this minute is a session with
    # zero volume in it, and the average is over the 20 sessions, not over the ones that happened to
    # trade; None only when the window holds fewer than 20 sessions.
    return live.baseline_over_sessions([str(d) for d, _b in rows], byday, sessions)


def gain_from_open(bars, i):
    """Gain from the session's open, through the one session_open both trees share.

    bars[0] can be None (no trade in the first minute), so the open comes from the first bar that
    traded - which is the day's open, since a stock's open is its first regular-session trade.
    monday.signals.session_open also reports the minute that trade happened in.
    """
    from .. import signals as live
    o, _late_open = live.session_open(bars)
    b = bars[i] if i < len(bars) else None
    return b["c"] / o - 1.0 if (o and b is not None) else 0.0


def bar_checks(bars, i, series, base_vol, qqq_bars):
    """Conditions 1-6 with the ask half of condition 1 deferred: the bar half of the seven.

    Split out so the candidate dump can score every minute of every name against a baseline it
    already holds, without a quote and without the entry-window test. evaluate() is the same maths
    plus the guards; there is one implementation of each condition.
    """
    out = {"c1": False, "c2": False, "c3": False, "c4": False, "c5": False, "c6": False}
    if i >= len(bars) or bars[i] is None:
        return out
    s = series.at(i)
    b = bars[i]
    if s["orh"] is None or s["vwap"] is None or s["ema9"] is None:
        return out
    out["c1"] = b["c"] > s["orh"]
    out["c2"] = b["c"] > s["vwap"]
    out["c3"] = b["c"] > s["ema9"]
    out["c4"] = b["c"] > b["o"]
    out["c5"] = base_vol is not None and base_vol > 0 and b["v"] >= VOL_MULT * base_vol
    # condition 6 compares the two gains from their own opens; both sides can be missing 09:30, so
    # each open comes from the first minute that traded
    if (qqq_bars and len(qqq_bars) > i and qqq_bars[i] is not None and b is not None):
        out["c6"] = gain_from_open(bars, i) > gain_from_open(qqq_bars, i)
    return out


def evaluate(sym, bars, i, series, history, quote, qqq_bars, halted=False, bar_only=False,
             entry_last=None):
    """The seven conditions plus the guards at bar i. Returns (ok, checks, reason).

    bar_only=True is the prefilter that decides which minutes are worth a quote at all (§11.3):
    conditions 1-6 on bars, with the ask half of c1 and the spread c7 deferred to the quote.
    """
    checks = {"c1": False, "c2": False, "c3": False, "c4": False, "c5": False, "c6": False, "c7": False}
    if halted:
        return False, checks, "halted"
    if i < ENTRY_FIRST_I or i > (entry_last if entry_last is not None else entry_last_i(FLAT_I)):
        return False, checks, "window"
    if i >= len(bars) or bars[i] is None:
        return False, checks, "no_bar"          # the name has no candle in this minute
    s = series.at(i)
    b = bars[i]
    if s["orh"] is None:
        return False, checks, "no_orh"
    # 1-6, the bar half of condition 1 (the ask half is applied below)
    checks.update(bar_checks(bars, i, series, volume_baseline(history, sym, i), qqq_bars))
    # 1. close > ORH and ask > ORH
    checks["c1"] = checks["c1"] and (bar_only or (quote is not None and quote.ask > s["orh"]))
    # 7. NBBO spread <= 0.30%
    checks["c7"] = True if bar_only else (quote is not None and quote.spread_pct is not None
                                          and quote.spread_pct <= MAX_SPREAD_PCT)
    n = sum(1 for v in checks.values() if v)
    if n == 7:
        return True, checks, None
    return False, checks, "conditions %d/7" % n


def tradable_value(bars):
    """Session traded value: the 20-session average of price x volume, for the universe ranking.

    bars is minute-indexed and a minute the name did not trade in is None, not zero (CL-5): a
    missing minute contributes nothing rather than raising, and a name with no bars at all is 0.
    """
    return sum(typical(b) * b["v"] for b in (bars or []) if b is not None)


def first_five_minute_volume(bars):
    """Volume traded in 09:30-09:34, the denominator of the in-play ranking at 09:35.

    A missing minute is an absence, not a zero (CL-5), so the volume of the minutes that exist is
    summed: a name with four of the five still has a figure, exactly as it still has an opening
    range and still trades. None only when the name traded in none of the five, which is the one
    case where there is nothing to compare. (the owner's rule for the range, applied here for the same
    reason. If he wants all five present instead, this is the one line to change.)
    """
    first = [b for b in (bars or [])[:5] if b is not None]
    if not first:
        return None
    return sum(b["v"] for b in first)


def atr14(five_min_bars):
    """ATR over the 14 most recent completed 5-minute bars. One implementation, in monday.signals."""
    from ..signals import atr
    rows = list(five_min_bars or [])
    if len(rows) < 15:
        return None
    return atr(rows[-15:], 14)


def five_minute_bars(bars, now=None):
    """Five-minute bars keyed by each bar's own minute. One implementation, in monday.signals."""
    from ..signals import five_minute_bars as _fmb
    return _fmb(bars, now=now)


def atr_k_for_target(atr_pct_by_symbol, target_pct=0.0065):
    """V2's k: set so the median of k x ATR% over the tradable names equals 0.65% (§8)."""
    vals = sorted(v for v in atr_pct_by_symbol.values() if v and v > 0)
    if not vals:
        return None
    mid = len(vals) // 2
    median = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0
    return target_pct / median if median else None


def finite(x):
    return isinstance(x, (int, float)) and not math.isnan(x) and not math.isinf(x)
