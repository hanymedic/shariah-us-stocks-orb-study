"""The seven conditions, the data gates, and the quote rules. One definition, used by every path.

A name is ready only when all seven hold on the same completed one-minute candle:

  c1  a one-minute candle closed above the 09:30-09:34 high, and the ask is above it too
  c2  the price is above the session VWAP
  c3  the price is above EMA9 of the one-minute closes
  c4  the candle is green (close above open)
  c5  the candle's volume is at least 1.5x the same minute's average over the prior 20 sessions
  c6  the stock's gain from its own open is greater than QQQ's at the same moment
  c7  the NBBO spread is not more than 0.30%

Four gates sit outside the seven and keep the score out of 7: data_stale, no_quote,
crossed_quote, quote_stale. A gate is not a failed condition; it says the numbers cannot be read.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    ET = timezone(timedelta(hours=-5))

COND_LABELS = {
    "c1": "candle closed above the opening-range high and the ask is above it",
    "c2": "price above the session VWAP",
    "c3": "price above EMA9",
    "c4": "green candle",
    "c5": "volume at least 1.5x the same minute's 20-session average",
    "c6": "stronger than QQQ from its own open",
    "c7": "spread inside the cap",
}
GATE_LABELS = {
    "data_stale": "last completed candle is older than max_bar_age_sec",
    "no_quote": "no real bid and ask (halted, or the quote dropped out)",
    "crossed_quote": "ask below bid: the quote is inverted and unusable",
    "quote_stale": "quote older than max_quote_age_sec",
}
SEVEN = ("c1", "c2", "c3", "c4", "c5", "c6", "c7")


def parse_iso(s):
    t = str(s or "").strip().replace("Z", "+00:00")
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", t)
    if m:
        frac = (m.group(2) or "")
        if frac:
            frac = (frac + "000000")[:7]
        t = m.group(1) + frac + (m.group(3) or "")
    return datetime.fromisoformat(t)


_BAR_DT = {}
_BAR_DT_MAX = 60000      # about 150 sessions of minute stamps; the cache is cleared when it is full


def bar_dt(b):
    """The bar's timestamp in New York time, or None when it has none that parses.

    The replay calls this for every bar of every name, many times a session, and the same minute
    stamp is shared by every name that traded in it, so each distinct stamp is parsed once and the
    answer kept (a datetime is immutable, so the kept one is the same value a fresh parse gives). The
    replay's own bars carry no "t" (the store keeps none): an absent bar or a dict without a timestamp
    answers None at once, which is what the general path returns for them.
    """
    if b is None or (type(b) is dict and "t" not in b):
        return None
    try:
        raw = b["t"]
    except Exception:
        return None
    if type(raw) is str:
        hit = _BAR_DT.get(raw)
        if hit is not None:
            return hit
    try:
        out = parse_iso(raw).astimezone(ET)
    except Exception:
        return None
    if type(raw) is str:
        if len(_BAR_DT) >= _BAR_DT_MAX:
            _BAR_DT.clear()
        _BAR_DT[raw] = out
    return out


_BAR_KEYS = {}


def _bar_day_and_clock(b):
    """(timestamp in New York, "YYYY-MM-DD", "HH:MM") for a bar, or (None, None, None).

    The ATR window groups every bar of fourteen sessions by its day and its clock minute, every
    session, and the same stamp recurs across names: the two strings are kept with the parsed stamp so
    they are formatted once per distinct stamp. The values are what strftime gives on the stamp.
    """
    raw = b.get("t") if type(b) is dict else None
    if type(raw) is str:
        hit = _BAR_KEYS.get(raw)
        if hit is not None:
            return hit
    t = bar_dt(b)
    out = (t, t.strftime("%Y-%m-%d"), t.strftime("%H:%M")) if t is not None else (None, None, None)
    if type(raw) is str and t is not None:
        if len(_BAR_KEYS) >= _BAR_DT_MAX:
            _BAR_KEYS.clear()
        _BAR_KEYS[raw] = out
    return out


def round_half_up(x, places=2):
    """Round half away from zero, the way a price is written on paper.

    Python's round() is banker's rounding: round(2.675, 2) is 2.67, and a level that should be
    100.01 can come out 100.00. One function, used by the live path and by the replay, so a stop or
    a target cannot sit a cent apart between them.
    """
    if x is None:
        return None
    q = Decimal(1).scaleb(-int(places))
    return float(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP))


ENTRY_RUNWAY_MIN = 20      # the last entry is decided twenty minutes before the sale


def entry_end_hhmm(flat_by):
    """The last minute an entry may be decided: twenty minutes before the session's own sale.

    One rule for both trees and for every consumer. `flat_by` is the minute the session is flattened,
    derived from that session's close by the calendar, so a 16:00 close gives 15:30 and a 13:00 close
    gives 12:30 without a second constant or a half-day branch anywhere.
    """
    hh, mm = str(flat_by).split(":")[:2]
    total = int(hh) * 60 + int(mm) - ENTRY_RUNWAY_MIN
    return "%02d:%02d" % (total // 60, total % 60)


def session_vwap(bars):
    """Cumulative VWAP from the session's first bar up to and including the last completed candle.

    Not the broker's snapshot VWAP: that is a dailyBar figure that includes trades after the candle
    being judged, so it is not the number the conditions are supposed to use.
    """
    num = den = 0.0
    for b in bars or []:
        v = float(b.get("v") or 0)
        if v <= 0:
            continue
        typical = float(b.get("vw") or ((float(b["h"]) + float(b["l"]) + float(b["c"])) / 3.0))
        num += typical * v
        den += v
    if den <= 0:
        return None
    return num / den


def ema(values, period):
    if not values:
        return None
    k = 2.0 / (period + 1.0)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def atr(bars, period=14):
    """Average true range of the session's one-minute bars, from the bars themselves.

    Used only by the volatility-scaled book. It needs no daily history, so it cannot leak a number
    from outside the session into a virtual ledger.
    """
    if len(bars) < 2:
        return None
    trs = []
    prev = bars[0]
    for b in bars[1:]:
        tr = max(float(b["h"]) - float(b["l"]),
                 abs(float(b["h"]) - float(prev["c"])),
                 abs(float(b["l"]) - float(prev["c"])))
        trs.append(tr)
        prev = b
    window = trs[-period:]
    return sum(window) / len(window) if window else None


def quote_prices(snap):
    """Best available price: ask for a buy, bid for a sell, the last trade as a fallback mark."""
    snap = snap or {}
    ask = float(snap.get("ask") or 0)
    bid = float(snap.get("bid") or 0)
    last = float(snap.get("last") or 0)
    return {"ask": ask or last, "bid": bid or last, "last": last,
            "quote_ts": snap.get("quote_ts") or "", "bid_raw": bid, "ask_raw": ask}


def quote_check(snap, cfg, now=None):
    """Is the live quote fit to decide on? (valid, spread_pct, reason).

    A missing side is not a tight spread. An inverted quote is not a negative spread. A quote
    older than max_quote_age_sec is not a live quote. Each of those read as tradeable under the old
    spread test and sent an order into a halted name.
    """
    snap = snap or {}
    try:
        bid, ask = float(snap.get("bid") or 0), float(snap.get("ask") or 0)
    except Exception:
        bid, ask = 0.0, 0.0
    if bid <= 0 or ask <= 0:
        return False, None, "no_quote"
    if ask < bid:
        return False, round((ask - bid) / ((ask + bid) / 2) * 100, 3), "crossed_quote"
    spread = (ask - bid) / ((ask + bid) / 2) * 100
    if now is not None:
        # A timestamp that is missing or will not parse is `quote_stale`, not a live quote. The old
        # code guarded the whole age test with `snap.get("quote_ts")` and swallowed the parse error,
        # so a quote with no timestamp at all, or one reading "not-a-time", passed as live. That is
        # the one gate on the live decision path, and it failed open; books._quote_fresh asks the
        # same question and fails closed (`if not ts: return False`).
        ts = snap.get("quote_ts")
        if not ts:
            return False, round(spread, 3), "quote_stale"
        try:
            age = (now - parse_iso(ts)).total_seconds()
        except Exception:
            return False, round(spread, 3), "quote_stale"
        if age > float(cfg.get("max_quote_age_sec", 60)):
            return False, round(spread, 3), "quote_stale"
    if spread > float(cfg.get("max_spread_pct", 0.3)):
        return False, round(spread, 3), "spread_wide"
    return True, round(spread, 3), "ok"


def opening_range(bars):
    hi = lo = None
    for b in bars:
        t = bar_dt(b)
        if t is None:
            continue
        if t.hour == 9 and 30 <= t.minute < 35:
            h, l = float(b["h"]), float(b["l"])
            hi = h if hi is None else max(hi, h)
            lo = l if lo is None else min(lo, l)
    return hi, lo


def compute_signal(symbol, bars, snap, vol_base, qqq_gain, cfg, now, rank=None, prior_bars=None):
    """Score one name on the last completed candle. Never reads a forming bar."""
    out = {"symbol": symbol, "rank": rank, "score": 0, "of": 7, "cond": {}, "fail": [], "ready": False,
           "signal": "no data", "detail": ""}
    px = quote_prices(snap)
    out.update({"price": px["last"], "ask": px["ask"], "bid": px["bid"], "quote_ts": px["quote_ts"]})
    if not bars:
        out["detail"] = "no completed bars yet"
        return out
    last = bars[-1]
    last_t = bar_dt(last)
    if last_t is None:
        out["detail"] = "unreadable bar timestamp"
        return out
    orh, orl = opening_range(bars)
    closes = [float(b["c"]) for b in bars]
    last_c, last_o, last_v = float(last["c"]), float(last["o"]), float(last.get("v") or 0)
    period = int(cfg.get("ema_period", 9))
    e9 = ema(closes[-40:], period) if len(closes) >= period else None
    # the cumulative VWAP to this candle, from the bars themselves, not the snapshot's dailyBar
    vwap = session_vwap(bars) or snap.get("vwap")
    # the session open by its own 09:30 timestamp, never by position (CL-5). When there is no 09:30
    # candle the open is not knowable, so condition 6 is NOT judged rather than judged against the
    # 09:31 open: a shifted open would decide the benchmark comparison on exactly the names where the
    # open is in question.
    _open_detail = session_open_detail(bars)
    day_open, open_ts = _open_detail["open"], _open_detail["ts"]
    open_exact, late_open = _open_detail["exact"], _open_detail["late_open"]
    # conditions 2, 3 and 6 are judged on the completed candle's close; only 1 and 7 use the
    # decision-time quote, because they are execution conditions (his answer, 2026-12-12)
    live = last_c
    # the owner's answer (Q3, 12 Dec): a late open IS the open, so condition 6 is evaluated on it and
    # `late_open` records how late it came. Only a name with no bars at all has no open.
    stock_gain = (last_c / day_open - 1) * 100 if day_open else None
    q_ok, spread, q_why = quote_check(snap, cfg, now)
    vb = (vol_base.get(symbol) or {}).get(last_t.strftime("%H:%M"))
    c1 = orh is not None and last_c > orh and (px["ask"] or last_c) > orh
    c2 = vwap is not None and live > float(vwap)
    c3 = e9 is not None and live > e9
    c4 = last_c > last_o
    c5 = vb is not None and last_v >= float(cfg.get("volume_mult", 1.5)) * float(vb)
    c6 = stock_gain is not None and qqq_gain is not None and stock_gain > qqq_gain
    c7 = spread is not None and 0 <= spread <= float(cfg.get("max_spread_pct", 0.3))
    cond = {"c1": bool(c1), "c2": bool(c2), "c3": bool(c3), "c4": bool(c4),
            "c5": bool(c5), "c6": bool(c6), "c7": bool(c7)}
    fail = [k for k in SEVEN if not cond[k]]
    out["bar_ts"] = last_t.isoformat() if hasattr(last_t, "isoformat") else str(last_t)
    out.update({"cond": cond, "score": 7 - len(fail), "fail": list(fail),
                # no boolean: the record carries the MINUTE the open traded in, which is the fact
                # that matters (None when it was the 09:30 candle itself)
                "open_late_minute": late_open, "open_ts": open_ts,
                "open_note": ("the 09:30 candle is the open" if open_exact else
                              "no 09:30 candle: the open is the first regular-session trade's open, "
                              "%s minute(s) late" % late_open),
                "orh": round(orh, 2) if orh else None, "orl": round(orl, 2) if orl else None,
                "vwap": round(float(vwap), 2) if vwap else None,
                "ema9": round(e9, 2) if e9 else None, "ema_period": period,
                "day_open": round(day_open, 2) if day_open else None,
                "stock_gain": round(stock_gain, 2) if stock_gain is not None else None,
                "qqq_gain": round(qqq_gain, 2) if qqq_gain is not None else None,
                "spread_pct": spread, "bar_t": last_t.strftime("%H:%M"),
                "bar_o": round(last_o, 2), "bar_c": round(last_c, 2), "bar_v": last_v,
                "vol_base": round(float(vb), 1) if vb else None,
                "vol_ref_minute": last_t.strftime("%H:%M"),
                "vol_ratio": round(last_v / float(vb), 2) if vb else None,
                # SPEC v06 §8: V2's stop is k x ATR(14) on FIVE-minute bars, and k is calibrated on
                # the same series. The one-minute ATR is kept beside it as a reading, never as the
                # number the stop is built from.
                "atr14": round(atr_5min(bars, 14, now=now, prior=prior_bars), 4)
                if atr_5min(bars, 14, now=now, prior=prior_bars) else None,
                "atr_1min": round(atr(bars), 4) if atr(bars) else None,
                "rel_strength": round((stock_gain or 0) - (qqq_gain or 0), 3)
                if stock_gain is not None and qqq_gain is not None else None,
                "quote_check": q_why})
    bar_age = (now - (last_t + timedelta(seconds=60))).total_seconds()
    out["bar_age_sec"] = round(bar_age, 1)
    gates = []
    if bar_age > float(cfg.get("max_bar_age_sec", 180)):
        gates.append("data_stale")
    if q_why in ("no_quote", "crossed_quote", "quote_stale"):
        gates.append(q_why)
    out["fail"] = fail + gates
    out["ready"] = not fail and not gates
    labels = dict(COND_LABELS, **GATE_LABELS)
    out["signal"] = "LONG SETUP" if out["ready"] else (
        "NO VALID DATA" if set(gates) else "%d/7" % out["score"])
    out["detail"] = "all seven met" if out["ready"] else "missing: " + "; ".join(labels.get(k, k) for k in out["fail"])
    return out


def session_open(bars):
    """(open, late_open) - the shared contract, one function in both trees.

    The session's opening price is the first regular-session trade's open, found by the bar's own
    timestamp and never by its position (CL-5: a missing minute is a gap). `late_open` is None when the
    09:30 candle is the open, and otherwise the number of minutes after 09:30 of the first bar that
    traded. A late open IS the open and is exact (owner's answer to question 3, 12 Dec); it is recorded
    so the report can say how late, and a name that traded is never refused for it.
    """
    detail = session_open_detail(bars)
    return detail["open"], detail["late_open"]


def session_open_detail(bars):
    """The same reading with the timestamp and the exact flag, for logging.

    Returns {open, ts, late_open, exact}. `exact` is True when the open is the 09:30 candle itself;
    `late_open` is None in that case and otherwise the minutes after 09:30 of the first bar.
    """
    if not bars:
        return {"open": None, "ts": None, "late_open": None, "exact": False}
    for b in bars:
        if b is None or (type(b) is dict and "t" not in b):
            continue                      # no timestamp: bar_dt would answer None for it
        t = bar_dt(b)
        if t is not None and t.strftime("%H:%M") == "09:30":
            return {"open": float(b["o"]), "ts": b.get("t"), "late_open": None, "exact": True}
    # no 09:30 candle: the open is the first regular-session trade, which is the first bar that
    # TRADED - never bars[0] by position, because on a minute-indexed list bars[0] is None (this
    # raised TypeError there) and on a live list it is simply the first trade.
    first = next((b for b in bars if b is not None), None)
    if first is None:
        return {"open": None, "ts": None, "late_open": None, "exact": False}
    t = bar_dt(first)
    late = None
    if t is not None:
        late = max(0, (t.hour * 60 + t.minute) - (9 * 60 + 30))
    return {"open": float(first["o"]), "ts": first.get("t"), "late_open": late, "exact": False}


def qqq_gain_from(bars):
    """The benchmark's gain from its own session open to the last completed candle.

    Same rule as a name: the first regular-session trade's open is the open, and a late open is
    recorded rather than refused, so the benchmark is comparable to the names it is compared with.
    """
    if not bars:
        return None
    o, _late = session_open(bars)
    c = float(bars[-1]["c"])
    if not o:
        return None
    return (c / o - 1) * 100


# ---------------------------------------------------------------- volume baseline
def split_factor_asof(splits, day):
    """The cumulative share-count multiplier from splits effective on or before `day`.

    splits: [(effective_date "YYYY-MM-DD", ratio)] with ratio the new-shares-per-old-share (10 for a
    10:1 split). Used by the replay, which keeps raw prices and adjusts each day only by the splits
    that had happened by then: a pre-adjusted pull would embed splits that had not happened yet.
    """
    factor = 1.0
    for d, ratio in splits or ():
        if str(d) <= str(day):
            factor *= float(ratio)
    return factor


def restate_factor(day, splits):
    """The multiplier that carries a bar dated `day` into today's share terms.

    Every split that happened after that day multiplies the share count and divides the price, so a
    bar from before a 10:1 carries a tenth of the shares at ten times the price and needs x10 on its
    volume and /10 on its price to sit beside a post-split bar.
    """
    factor = 1.0
    for d, ratio in splits or ():
        if str(d) > str(day):
            factor *= float(ratio)
    return factor


def apply_splits(rows_by_symbol, splits_by_symbol):
    """Restate raw bars in today's share terms: volume divided, price multiplied, by the cumulative factor.

    A bar from before a 10:1 split carries a tenth of the shares at ten times the price. Dividing its
    volume and multiplying its price puts every session of the window on one footing, which is what a
    same-minute average and an ATR both need.
    """
    out = {}
    for sym, rows in (rows_by_symbol or {}).items():
        splits = (splits_by_symbol or {}).get(sym) or []
        if not splits:
            out[sym] = rows
            continue
        fixed = []
        for b in rows:
            t = bar_dt(b)
            day = t.strftime("%Y-%m-%d") if t else str(b.get("t"))[:10]
            f = restate_factor(day, splits)
            if f == 1.0:
                fixed.append(b)
                continue
            c = dict(b)
            for k in ("o", "h", "l", "c", "vw"):
                if c.get(k) is not None:
                    c[k] = round(float(c[k]) / f, 4)
            c["v"] = round(float(c.get("v") or 0) * f, 2)
            c["split_factor"] = f
            fixed.append(c)
        out[sym] = fixed
    return out


def baseline_over_sessions(days, byday, sessions=20):
    """The same minute's average volume over the last `sessions` SESSIONS, missing minutes as zero.

    R5: a session with no bar in that minute is a session with zero volume in it, not a session that
    does not exist. Taking only the days that traded in the minute and dividing by how many there were
    compared a thin minute against a thinner history: a name that traded at 11:03 in 15 of the last 20
    sessions was measured against 15 sessions' volume, which makes its baseline a third too high and
    condition 5 too easy to pass.

    days: every session date in the window, oldest first. byday: {day: [volumes in that minute]}, with
    a day absent when the name did not trade in it. Returns None when the window holds fewer than
    `sessions` sessions, because then there is no 20-session average to compute.
    """
    days = sorted(days)
    if len(days) < sessions:
        return None
    window = days[-sessions:]
    total = 0.0
    for d in window:
        total += sum(byday.get(d) or [])
    return total / float(sessions)


def within_sessions(rows_by_symbol, closes, default_close="16:00"):
    """Each symbol's bars kept only inside their own session: 09:30 up to that day's close (B4, §2.7).

    `closes` is {date: "HH:MM"} from the exchange calendar. A bar is stamped at its start, so the
    last session minute of a 13:00 close is the 12:59 bar and the last five-minute bar is 12:55. A
    day the calendar does not name is a 16:00 session, the same default the replay takes.
    """
    out = {}
    for sym, rows in (rows_by_symbol or {}).items():
        keep = []
        for b in rows or []:
            t = bar_dt(b)
            if t is None:
                continue
            hh = t.strftime("%H:%M")
            if "09:30" <= hh < (closes or {}).get(t.strftime("%Y-%m-%d"), default_close):
                keep.append(b)
        out[sym] = keep
    return out


def ranking_traded_value(rows_by_symbol, session_days, before, sessions=20):
    """The universe ranking's figure, computed the way the replay computes it (§3.1, §11.1, RK).

    For each name: the average, over the `sessions` market sessions before `before`, of that session's
    regular-hours traded value, which is the sum over its minutes of the minute's price (the bar's own
    `vw`, else the typical price) times its volume. A name ranks only when it traded in every one of
    those sessions; otherwise it has no figure and does not rank. `session_days` is the exchange
    calendar's session dates, so a session the name did not trade in is a missing session and not a
    shorter window. `rows_by_symbol` must already be cut to each session's own hours
    (`within_sessions`), as the replay's store is.

    One implementation: the per-session sum is the replay's own `tradable_value`, so live and replay
    cannot rank the same tape differently. Daily bars are not used: they may carry extended-hours
    prints, which the replay's minutes do not.
    """
    from .replay.signals import tradable_value
    window = sorted(d for d in (session_days or []) if d < str(before))[-sessions:]
    out = {}
    if len(window) < sessions:
        return out
    wanted = set(window)
    for sym, rows in (rows_by_symbol or {}).items():
        per_day = {}
        for b in rows or []:
            t = bar_dt(b)
            if t is None:
                continue
            d = t.strftime("%Y-%m-%d")
            if d in wanted:
                per_day.setdefault(d, []).append(b)
        present = [per_day[d] for d in window if per_day.get(d)]
        if len(present) < sessions:
            continue
        out[sym] = round(sum(tradable_value(day) for day in present) / len(present), 2)
    return out


def build_vol_baseline(rows_by_symbol, sessions=20, splits_by_symbol=None):
    """Same-minute average volume over the prior `sessions` sessions, per symbol.

    rows_by_symbol is what fetch_bars returned for the history window. Grouping is by minute of the
    day, and the last `sessions` distinct dates are used, so a holiday gap does not shift the
    reference to an older regime.

    Two readings of "twenty sessions" meet here, and this is the second one. The live path takes its
    session list from the bars it actually fetched, so a day on which the symbol had no bar at all is
    not in the window and is not counted as a zero; a day the symbol traded but not in this minute IS
    counted as a zero for that minute, which is baseline_over_sessions' rule. The replay counts the
    sessions it is handed and treats a missing minute as zero the same way. The difference is only the
    day with no data for the symbol at all, and it is stated rather than left to be discovered.
    """
    if splits_by_symbol:
        rows_by_symbol = apply_splits(rows_by_symbol, splits_by_symbol)
    base = {}
    for sym, rows in rows_by_symbol.items():
        per = {}
        all_days = set()
        for b in rows:
            t = bar_dt(b)
            if t is None:
                continue
            hh = t.strftime("%H:%M")
            if not ("09:30" <= hh <= "15:59"):
                continue
            day = t.strftime("%Y-%m-%d")
            all_days.add(day)
            per.setdefault(hh, {}).setdefault(day, []).append(float(b.get("v") or 0))
        base[sym] = {}
        for hh, byday in per.items():
            v = baseline_over_sessions(all_days, byday, sessions)
            if v is not None:
                base[sym][hh] = v
    return base


def preopen_record(symbol, prev_close, day_open, premarket_volume, avg_premarket_volume, earnings=None):
    """The pre-open measurement: logged only, never an entry rule."""
    gap = round((day_open / prev_close - 1) * 100, 3) if prev_close and day_open else None
    ratio = round(premarket_volume / avg_premarket_volume, 2) if avg_premarket_volume else None
    return {"symbol": symbol, "prev_close": prev_close, "open": day_open, "gap_pct": gap,
            "premarket_volume": premarket_volume, "premarket_avg": avg_premarket_volume,
            "premarket_ratio": ratio, "earnings_today": earnings,
            "earnings_source": "unavailable" if earnings is None else "provided",
            "logging_only": True}


def open5_volumes(rows):
    """Per symbol: today's first-five-minute volume and the mean of the prior 14 sessions.

    rows_by_symbol comes from fetch_bars over the history window. The output is the measurement the
    stocks-in-play filter will be chosen from, so it is recorded before any threshold exists.
    """
    out = {}
    for sym, bars in rows.items():
        per_day = {}
        for b in bars:
            t = bar_dt(b)
            if t is None:
                continue
            hh = t.strftime("%H:%M")
            if "09:30" <= hh <= "09:34":
                per_day.setdefault(t.strftime("%Y-%m-%d"), 0.0)
                per_day[t.strftime("%Y-%m-%d")] += float(b.get("v") or 0)
        days = sorted(per_day)[-14:]
        vals = [per_day[d] for d in days]
        out[sym] = {"sessions": len(vals), "mean_open5_volume": (sum(vals) / len(vals)) if vals else None}
    return out


def _bucket_minute(bucket):
    """The session minute a bucket start names: a clock bucket, or an index bucket from a replay."""
    if isinstance(bucket, int):
        return bucket * 5
    return (bucket.hour * 60 + bucket.minute) - (9 * 60 + 30)


def five_minute_bars(bars, now=None):
    """Aggregate one-minute bars into five-minute bars, keyed by the bucket start.

    Two different things are called "incomplete" and they are not the same:

    * a SPARSE but FINISHED bucket - some minutes had no trade, so it holds fewer than five bars. It is
      a real five-minute bar and it is KEPT (SPEC v06 §2, CL-5: a missing minute is a gap).
    * a bucket still IN PROGRESS at the decision moment - its last minutes have not happened yet. It is
      excluded when `now` is given, because §8 asks for the most recent COMPLETED five-minute bars and
      a bucket that is still forming would put a partial high and low into the ATR.

    `now` is the decision moment. Without it every bucket in the list is treated as finished, which is
    the right reading for a history pull that ends before the open.
    """
    out = []
    cur = None
    for b in bars:
        if b is None:
            continue                  # a minute the name did not trade in is a gap, not a bar
        t = bar_dt(b)
        if t is None:
            # no timestamp: the bar's own session minute, when it carries one. The replay's lists
            # are minute-indexed (None where the name did not trade) and a fixture may carry only
            # "i"; a bar with neither is refused rather than placed by its position.
            i = (b or {}).get("i")
            if i is None:
                raise ValueError("a bar with neither a timestamp nor an index has no session "
                                 "minute; its position in the list is not its minute")
            bucket = int(i) // 5
        else:
            bucket = t.replace(minute=(t.minute // 5) * 5, second=0, microsecond=0)
        if cur is None or cur["_b"] != bucket:
            if cur is not None:
                out.append(cur)
            cur = {"_b": bucket,
                   "t": bucket.isoformat() if hasattr(bucket, "isoformat") else None,
                   "i": (bucket if isinstance(bucket, int)
                         else (bucket.hour * 60 + bucket.minute - (9 * 60 + 30)) // 5),
                   "o": float(b["o"]), "h": float(b["h"]), "l": float(b["l"]),
                   "c": float(b["c"]), "v": float(b.get("v") or 0), "bars": 1}
        else:
            cur["h"] = max(cur["h"], float(b["h"]))
            cur["l"] = min(cur["l"], float(b["l"]))
            cur["c"] = float(b["c"])
            cur["v"] += float(b.get("v") or 0)
            cur["bars"] += 1
    if cur is not None:
        out.append(cur)
    if now is not None:
        if hasattr(now, "replace"):
            now_min = now.replace(second=0, microsecond=0)
            out = [b for b in out if (b["_b"] + timedelta(minutes=5)) <= now_min]
        else:
            # the replay's decision moment: a session-minute index. A bucket is finished when all
            # five of its minutes have elapsed at that close.
            out = [b for b in out if (_bucket_minute(b["_b"]) + 4) <= int(now)]
    for b in out:
        b.pop("_b", None)
    return out


def _median(values):
    s = sorted(float(v) for v in values)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def atr_5min(bars, atr_bars=14, now=None, prior=None):
    """ATR over the most recent completed FIVE-minute bars of the session so far (SPEC v06 §8).

    V2's stop is k x ATR(14) on five-minute bars, and k is calibrated on the same series. Computing it
    on one-minute bars instead would multiply a k fitted to five-minute ranges by a one-minute range,
    and the stop would be neither 0.65% nor k x ATR5. The bucket still forming at the decision moment
    is excluded; sparse finished buckets are kept.
    """
    fives = five_minute_bars(bars or [], now=now)
    if prior:
        # EA-29: the calibration is fourteen true ranges spanning into the previous session when the
        # last one is short. Measuring the stop on today's bars alone gave it one or two true ranges at
        # 09:45 - the same count of ranges and a different series, which is the defect, not the fix.
        # The prior bars come first so the window is the same one the calibration measured.
        fives = five_minute_bars(prior or []) + fives
    return atr(fives, atr_bars)


def five_minute_buckets(bars, now_minute=None):
    """The replay's name for five_minute_bars with a session-minute decision moment."""
    return five_minute_bars(bars, now=now_minute)


def atr_of_buckets(buckets, period=14):
    """The replay's name for the ATR over a list of completed five-minute bars."""
    return atr(list(buckets or []), period)


def atr_at_decision(today_bars, history_rows, now_minute, period=14, sessions=14):
    """ATR(14) of the 14 most recent COMPLETED five-minute bars at the close of minute `now_minute`.

    SPEC §8: the stop's ATR is the 14 most recent completed five-minute bars at the decision moment,
    spanning the previous session where needed. Today's finished buckets come first; the window
    reaches back into the previous sessions only when today has fewer than `period` of them.
    history_rows is [(day, bars)], split-adjusted, oldest first. One implementation of the bucketing
    and one of the ATR: this function only chooses the window.
    """
    buckets = five_minute_bars(today_bars, now=now_minute)
    need = int(period) + 1 - len(buckets)
    if need > 0 and history_rows:
        prior = sorted(history_rows, key=lambda r: str(r[0]))[-int(sessions):]
        older = []
        for _d, bars in prior:
            older.extend(five_minute_bars(bars, now=None))
        buckets = (older[-need:] if need <= len(older) else older) + buckets
    return atr(buckets[-(int(period) + 1):], period)


def atr_window(bars, atr_bars=14, sessions=14, exclude_day=None):
    """The 14 most recent completed five-minute bars ending at the last bar's close.

    SPEC v06 §8 (DECIDED 12 Dec): the ATR uses the 14 most recent completed 5-minute bars, spanning
    the previous session where needed. So the window is the tail of the history, not the first
    `atr_bars` of a session: opening-range volatility is a different regime from the close, and a
    stop width calibrated on it is a silent change to every V2 stop. A short last session (a half
    day, an early close) reaches back into the session before it.
    """
    per_day = {}
    for b in bars or []:
        t, day_key, clock = _bar_day_and_clock(b)
        if t is None:
            continue
        if exclude_day and day_key == exclude_day:
            continue                      # §8's window is the previous sessions, not today's open
        # A2B-26: §8 measures the ATR at the previous session's CLOSE. A feed that carries 16:00-16:59
        # rows put post-close prices into the 14 five-minute bars and moved k for the whole pool (the
        # auditor's reproduction: 0.325 -> 0.073387 for the same regular session). The regular session
        # is what the window is measured on, the same filter the session-open code uses.
        if not ("09:30" <= clock <= "15:59"):
            continue
        per_day.setdefault(day_key, []).append(b)
    days = sorted(per_day)[-max(1, int(sessions)):]
    fives = []
    for day in days:
        fives.extend(five_minute_bars(per_day[day]))
    # EA-29: `atr(fives, n)` measures n true ranges from n+1 bars. Handing it exactly `atr_bars` bars
    # measured 13 true ranges while the live stop measured 14 - the same name, two ATRs. One extra bar
    # is what makes the calibration and the stop the same series.
    return fives[-int(atr_bars) - 1:]


def calibrate_atr(bars_by_symbol, atr_bars=14, stop_pct=0.65, sessions=14, splits_by_symbol=None,
                  exclude_day=None):
    """The ATR multiplier that makes the median stop width equal the approved 0.65% stop.

    SPEC v06 §8, DECIDED 12 Dec, in two parts, and both parts are load-bearing:

    (a) k = 0.65% / median(ATR%) over the names. k is one constant, so the median of k x ATR% is
        0.65% only when k is the stop divided by the median ATR%. The median of the ratio is not the
        ratio of the medians, and taking the median of the ratio produces a median width that is not
        0.65%. The widths are reported beside k so the calibration is visible, not asserted.
    (b) Each name's ATR is measured at the previous session's close, over the 14 most recent
        completed five-minute bars, spanning into the previous session when the last one is short.

    Measured from history before the session and logged every day; never fitted to trades.
    """
    if splits_by_symbol:
        bars_by_symbol = apply_splits(bars_by_symbol, splits_by_symbol)
    atr_pcts = []
    for sym, rows in (bars_by_symbol or {}).items():
        fives = atr_window(rows, atr_bars, sessions, exclude_day=exclude_day)
        # EA-29: a name with three five-minute bars was calibrated on two true ranges and its k went
        # into the pool median. The window is 14 true ranges, so a name without 15 completed bars has
        # no ATR at the previous close and is not part of the calibration at all.
        a = atr(fives, atr_bars) if len(fives) >= int(atr_bars) + 1 else None
        if not a or a <= 0:
            continue
        price = float(fives[-1]["c"])
        if price <= 0:
            continue
        atr_pcts.append(a / price * 100.0)
    if not atr_pcts:
        return {"k": None, "n": 0, "source": "insufficient history"}
    med = _median(atr_pcts)
    if not med or med <= 0:
        return {"k": None, "n": 0, "source": "insufficient history"}
    k = round(float(stop_pct) / med, 6)
    ws = sorted(w * k for w in atr_pcts)
    def pct(p):
        return round(ws[min(len(ws) - 1, int(len(ws) * p))], 3)
    wider = len([w for w in ws if w > float(stop_pct)])
    return {"k": k, "n": len(atr_pcts),
            "median_atr_pct": round(med, 4),
            "source": "calibrated: k = 0.65%% / median five-minute ATR%d%% over the pool at the "
                      "previous close (the last %d completed bars, spanning the prior session); "
                      "never fitted to trades" % (int(atr_bars), int(atr_bars)),
            "median_stop_width_pct": round(_median(ws), 4),
            "stop_width_pct": {"p10": pct(0.10), "median": pct(0.50), "p90": pct(0.90)},
            "wider_than_daily_stop": wider, "width_n": len(ws),
            "daily_stop_pct": float(stop_pct)}
