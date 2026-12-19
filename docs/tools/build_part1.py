import json, os, hashlib, datetime, subprocess, html as H
from zoneinfo import ZoneInfo

BASE = "/downloads/trader"
ET = ZoneInfo("America/New_York")
cfg = json.load(open(f"{BASE}/config.json"))
st = json.load(open(f"{BASE}/state.json"))
live = json.load(open(f"{BASE}/portal_live.json"))
src_txt = open(f"{BASE}/engine.py").read()
src = src_txt.split("\n")
now = datetime.datetime.now(ET)
GEN = now.strftime("%Y-%m-%d %H:%M:%S ET")

def sha(path, n=16):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()[:n]

def loc(anchor, nth=1):
    c = 0
    for i, l in enumerate(src, 1):
        if anchor in l:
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
    return "\u2066" + str(s) + "\u2069"

start_capital = float(cfg.get("start_capital", 100000))
stop_level = start_capital * (1 - float(cfg.get("daily_stop_pct", 2.0)) / 100.0)
pos_pct = float(cfg["position_pct"])
tp_pct = float(cfg["take_profit_pct"])
sl_pct = float(cfg["stop_loss_pct"])
win_pct = pos_pct * tp_pct / 100.0
loss_pct = pos_pct * sl_pct / 100.0
trades_to_target = int(round(10.0 / win_pct))
blotter = st.get("blotter") or []
notional_total = sum(float(b.get("qty") or 0) * float(b.get("px") or 0) for b in blotter)
shares_total = sum(float(b.get("qty") or 0) for b in blotter)
comm_total = shares_total * float(cfg["commission_per_share"])
slip_total = notional_total * float(cfg["slippage_pct"]) / 100.0
rule_changes = st.get("rule_changes") or []
cycles = st.get("cycles")
last_cycle = st.get("last_cycle")
closed = st.get("closed") or []
shadow_closed = st.get("shadow_closed") or []
rej = st.get("rej_counts") or {}
rej_total = sum(rej.values()) if rej else 0

# cycle spacing for today, from the equity log
gaps = []
try:
    stamps = []
    for line in open(f"{BASE}/log/equity.jsonl"):
        r = json.loads(line)
        ts = r.get("ts_et") or ""
        if ts.startswith(st.get("session_date", "")):
            stamps.append(datetime.datetime.strptime(ts.replace(" ET", ""), "%Y-%m-%d %H:%M:%S"))
    for a, b in zip(stamps, stamps[1:]):
        gaps.append((b - a).total_seconds() / 60.0)
    sess = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])
            if a.hour >= 9 and (a.hour > 9 or a.minute >= 30) and b.hour < 16]
    pre = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])
           if not (a.hour >= 9 and (a.hour > 9 or a.minute >= 30) and b.hour < 16)]
except Exception:
    pass
gap_max = max(gaps) if gaps else None
sess_sorted = sorted(sess) if sess else []
gap_sess_max = max(sess) if sess else None
gap_med_sess = (sess_sorted[len(sess_sorted)//2] if len(sess_sorted) % 2 else
                (sess_sorted[len(sess_sorted)//2-1] + sess_sorted[len(sess_sorted)//2]) / 2) if sess_sorted else None
gap_pre_max = max(pre) if pre else None
gap_med = sorted(gaps)[len(gaps)//2] if gaps else None
gap_over7 = sum(1 for g in gaps if g > 7)
bl_ = st.get("blotter") or []
comm = sum(float(b.get("qty") or 0) * float(cfg["commission_per_share"]) for b in bl_)
slip = sum(float(b.get("qty") or 0) * float(b.get("px") or 0) * float(cfg["slippage_pct"]) / 100.0 for b in bl_)
realized = float(st.get("realized") or 0)
json.dump({"net_realized": realized - comm - slip, "gross_realized": realized,
           "comm": comm, "slip": slip, "GEN": GEN, "stop_level": stop_level, "win_pct": win_pct, "loss_pct": loss_pct,
           "trades_to_target": trades_to_target, "comm_total": comm_total, "slip_total": slip_total,
           "notional_total": notional_total, "shares_total": shares_total, "rej_total": rej_total,
           "gap_max": gap_max, "gap_med": gap_med, "gap_over7": gap_over7,
           "gap_sess_max": gap_sess_max, "gap_sess_med": gap_med_sess, "gap_pre_max": gap_pre_max,
           "engine_sha": sha(f"{BASE}/engine.py"), "config_sha": sha(f"{BASE}/config.json"),
           "lines": len(src)}, open("/downloads/trader/doc/facts.json", "w"), indent=1)
print(open("/downloads/trader/doc/facts.json").read())
