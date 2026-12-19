#!/usr/bin/env python3
"""Generate fixtures/index.json: a synthetic replay grid, for the drawing check only.

It exists because the performance view has code paths the live payload never reaches (eight
curves on one axis, a comparison with bands, a drawdown band, near misses, a bad-data session),
and untested drawing code is how a dashboard ends up quietly wrong.

It carries data_source "synthetic", which is what makes the page shout that it is not a result.
Regenerate deterministically:  python3 fixtures/make_replay_index.py
"""
import json
import os
import random
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
START = date(2025, 6, 2)
SESSIONS = 120
START_EQUITY = 100000.0

# book -> (drift in $ per day, noise in $ per day, mean trades, mean $ risk per trade)
BOOKS = [
    ("V0", "V0 baseline", 6.0, 120.0, 3.0, 900.0),
    ("V1", "V1 entry 10 s", 9.0, 118.0, 2.8, 900.0),
    ("V2", "V2 stop 20% wider", 14.0, 150.0, 2.6, 1180.0),
    ("V3", "V3 target 1.3%", 11.0, 132.0, 2.9, 900.0),
    ("V4", "V4 no cooldown", 7.0, 140.0, 3.4, 880.0),
    ("V5", "V5 two slots", 4.0, 110.0, 2.1, 910.0),
    ("V6a", "V6a last-trade stop", 12.0, 126.0, 2.9, 940.0),
    ("V6b", "V6b bid stop", -3.0, 138.0, 2.7, 960.0),
]


def weekdays(n, start):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def main():
    rnd = random.Random(20261212)
    days = weekdays(SESSIONS, START)
    books = [{"id": b, "label": label, "kind": "book", "start_equity": START_EQUITY}
             for b, label, _d, _n, _t, _r in BOOKS]
    rows = []
    # V6b sat three sessions out in the middle. The writer seeds an idle row for a declared book on
    # every session, so they are pnl 0 / trades 0 with the equity it carried in, not a gap: a gap
    # would turn the range mean into a mean over 117 sessions while the page printed 120.
    gaps = {days[57].isoformat(), days[58].isoformat(), days[59].isoformat()}
    running = {b: START_EQUITY for b, _l, _d, _n, _t, _r in BOOKS}
    for i, d in enumerate(days):
        rec = {}
        for b, _label, drift, noise, trades_mu, risk_mu in BOOKS:
            if b == "V6b" and d.isoformat() in gaps:
                rec[b] = {"pnl": 0.0, "trades": 0, "wins": 0, "r": 0.0, "risk_sum": 0.0,
                          "entries": 0, "filled": 0, "ambiguous": 0, "r_values": [],
                          "end_equity": round(running[b], 2)}
                continue
            trades = max(0, int(round(rnd.gauss(trades_mu, 1.2))))
            pnl = round(rnd.gauss(drift, noise), 2)
            # a per-trade R for each trade: mostly a stop at -1, a target near +1.7, and a tail
            rs = []
            for _ in range(trades):
                u = rnd.random()
                if u < 0.38:
                    rs.append(round(rnd.gauss(-1.0, 0.05), 3))
                elif u < 0.46:
                    rs.append(round(rnd.uniform(-0.9, 0.0), 3))
                else:
                    rs.append(round(rnd.uniform(0.0, 1.75), 3))
            risk = round(sum(rnd.gauss(risk_mu, 90.0) for _ in range(trades)), 2) if trades else 0.0
            wins = sum(1 for v in rs if v > 0)
            r = round(sum(rs), 4) if rs else 0.0
            running[b] = round(running[b] + pnl, 2)
            rec[b] = {"pnl": pnl, "trades": trades, "wins": wins, "r": r,
                      "risk_sum": risk, "entries": trades + rnd.choice([0, 0, 1]),
                      "filled": trades, "ambiguous": rnd.choice([0, 0, 0, 1]),
                      "r_values": rs, "end_equity": running[b]}
        six = rnd.randint(0, 9)
        cond = {"c%d" % k: rnd.randint(0, six) for k in (2, 3, 4, 5, 6, 7)}
        near = {"six_of_seven": six, "by_condition": cond, "names_scored": rnd.randint(40, 100),
                "top": [{"symbol": rnd.choice(["NVDA", "MSFT", "AVGO", "NFLX", "AAPL", "AMD"]),
                         "rank": rnd.randint(1, 40), "score": 6,
                         "failed": ["c%d" % rnd.randint(1, 7)]} for _ in range(3)]}
        bad = i == 74
        quality = {"p95_ms": round(rnd.uniform(40, 130), 1), "warn_ms": 250.0,
                   "minutes_untrusted": 0, "feed": "sip", "chain_ok": True}
        if bad:
            quality.update({"p95_ms": 512.0, "minutes_untrusted": 14, "chain_ok": False})
        rows.append({"day": d.isoformat(), "books": rec, "near_miss": near, "quality": quality})
    doc = {
        "schema": "paperdesk.replay-index/1",
        "generated_at": "2026-12-12T02:40:00-05:00",
        "data_source": "synthetic",
        "synthetic": True,
        "start_equity": START_EQUITY,
        "universe": {"label": "Sharia top-100, membership as of 2026-12-12", "survivor_bias": True},
        "rules_sha256": "fixture-not-a-real-hash",
        "ambiguous": {"policy": "stop_first", "trades": 41, "target_first_pnl": 812.44},
        "books": books,
        "days": rows,
        "meta": {"first_day": days[0].isoformat(), "last_day": days[-1].isoformat(),
                 "note": "synthetic fixture; exists to prove the renderer draws"},
    }
    with open(os.path.join(HERE, "index.json"), "w") as f:
        json.dump(doc, f, indent=1)
    print("wrote fixtures/index.json  %d sessions  %d books" % (len(rows), len(books)))


if __name__ == "__main__":
    main()
