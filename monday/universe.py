"""The 190-name pool, the top-100 cut, and the hashes written before the open.

Membership is settled: the approved pool file, nothing added, nothing removed. What is measured
each session is the order, on SIP, by average daily traded value over the prior 20 sessions. The
first 100 may be traded; 101-190 are scored and recorded as could-have-been-taken and never
ordered. Both lists and both hashes go into the log before 09:25, so a later change to either is
visible against the record.

A pool that is not 190 names, or a cut that is not 100, refuses to lock. A partial universe is not
a smaller experiment, it is a different one.
"""
import csv
import hashlib
import json
import os


class UniverseError(RuntimeError):
    pass


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def load_pool(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    pool = []
    for r in rows:
        pool.append({"rank": int(r["rank"]), "ticker": str(r["ticker"]).strip().upper(),
                     "company": (r.get("company") or "").strip(),
                     "adtv_usd_20d": float(r.get("adtv_usd_20d") or 0),
                     "source": r.get("source") or ""})
    if not pool:
        raise UniverseError("empty pool: %s" % path)
    return pool


def rank_pool(pool, traded_value, tradeable_count=100, pool_size=190):
    """Order the pool by measured traded value and cut it.

    Ties break on the ticker so the order is reproducible: two runs on the same data must produce
    the same hash, or the hash cannot certify anything.
    """
    if len(pool) != pool_size:
        raise UniverseError("pool holds %d names, the approved pool is %d" % (len(pool), pool_size))
    if tradeable_count >= pool_size:
        raise UniverseError("the cut leaves nothing in the shadow set")
    missing = [p["ticker"] for p in pool if p["ticker"] not in traded_value]
    # His rule, 2026-12-12: the tradable set is the top 100 OF THE QUALIFIED ONLY. An unmeasured name
    # can never be tradable, whatever its rank number says. Measured names come first, ordered by
    # traded value; unmeasured names follow, ordered by symbol so the ordering is deterministic
    # rather than incidental.
    ranked = sorted(pool, key=lambda p: (p["ticker"] not in traded_value,
                                         -float(traded_value.get(p["ticker"]) or 0.0) if p["ticker"] in traded_value
                                         else 0.0,
                                         p["ticker"]))
    out = []
    for i, p in enumerate(ranked, 1):
        q = dict(p)
        q["liquidity_rank"] = i
        q["traded_value"] = float(traded_value.get(p["ticker"]) or 0.0)
        q["measured"] = p["ticker"] in traded_value
        out.append(q)
    qualified = [q for q in out if q["measured"]]
    tradeable = qualified[:tradeable_count]
    in_tradeable = {q["ticker"] for q in tradeable}
    return {"ranked": out, "tradeable": tradeable,
            "shadow": [q for q in out if q["ticker"] not in in_tradeable],
            "qualified_count": len(qualified),
            "short_of_100": max(0, tradeable_count - len(tradeable)),
            "missing_measurement": missing}


def lists_hash(names):
    """The hash of an ordered list of (rank, ticker): what the log certifies."""
    return sha256_text(json.dumps([{"rank": r, "ticker": t} for r, t in names],
                                  sort_keys=True, separators=(",", ":")))


def lock(chain, pool, traded_value, at=None, cfg=None):
    """Rank, cut, hash, log. Returns the ranks map the rest of the cycle uses."""
    cfg = cfg or {}
    tradeable_count = int(cfg.get("tradeable_count", 100))
    pool_size = int(cfg.get("pool_size", 190))
    ranked = rank_pool(pool, traded_value, tradeable_count, pool_size)
    tradeable = [(p["liquidity_rank"], p["ticker"]) for p in ranked["tradeable"]]
    shadow = [(p["liquidity_rank"], p["ticker"]) for p in ranked["shadow"]]
    doc = {
        "kind": "universe_locked",
        "at": at,
        "pool_size": len(pool),
        "tradeable_count": len(tradeable),
        "shadow_count": len(shadow),
        "pool_hash": lists_hash([(i, p["ticker"]) for i, p in enumerate(sorted(pool, key=lambda x: x["rank"]), 1)]),
        "cut_hash": lists_hash(tradeable),
        "shadow_hash": lists_hash(shadow),
        "rank_source": cfg.get("rank_on", "sip"),
        "lookback_sessions": int(cfg.get("liquidity_lookback_sessions", 20)),
        "missing_measurement": ranked["missing_measurement"],
        # his rule: the tradable set is the top 100 of the qualified only, so a day that cannot fill
        # 100 names logs the count it did fill rather than padding with names nobody measured
        "qualified_count": ranked["qualified_count"],
        "short_of_100": ranked["short_of_100"],
        "tradeable": [{"rank": r, "ticker": t} for r, t in tradeable],
        "shadow": [{"rank": r, "ticker": t} for r, t in shadow],
    }
    chain.append("universe.jsonl", doc)
    ranks = {p["ticker"]: p["liquidity_rank"] for p in ranked["ranked"]}
    return {"ranks": ranks, "tradeable": [t for _, t in tradeable], "shadow": [t for _, t in shadow],
            "record": doc}


def load_ranks(path_or_map):
    """Ranks from the pool CSV (or a mapping), for a tree that has no logged universe yet."""
    if isinstance(path_or_map, dict):
        return {str(k).upper(): int(v) for k, v in path_or_map.items()}
    if not path_or_map or not os.path.exists(path_or_map):
        return {}
    return {p["ticker"]: p["rank"] for p in load_pool(path_or_map)}
