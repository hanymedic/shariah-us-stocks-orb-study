# -*- coding: utf-8 -*-
"""Builds the on-page rules block: parameters, rules in evaluation order, changes,
deviations and the approval list, with a version that increments only when the content changes.
Run it after any change to a rule, parameter, change entry or deviation."""
import json, os, hashlib, datetime, re, sys
from zoneinfo import ZoneInfo

sys.path.insert(0, "/downloads/trader/doc")
import rules_data as D

BASE = "/downloads/trader"
OUT = f"{BASE}/out"
ET = ZoneInfo("America/New_York")
NOW = datetime.datetime.now(ET).strftime("%Y-%m-%d %H:%M:%S ET")
ENGINE_SHA = hashlib.sha256(open(f"{BASE}/engine.py", "rb").read()).hexdigest()
ENGINE_LINES = open(f"{BASE}/engine.py").read().count("\n")
VFILE = f"{BASE}/doc/rules_version.json"


def strip_html(t):
    return re.sub(r"<[^>]+>", "", str(t))


def split_title(t):
    m = re.match(r"<b>(.*?)</b>\s*(.*)", str(t), re.S)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", strip_html(t)


params = [{"name": p[0], "value": strip_html(p[1]), "source": p[2], "where": p[3]} for p in D.PARAMS]
rules = [{"n": i + 1, "section": r[0], "title": r[1], "cond": strip_html(r[2]), "code": D.loc(r[3], r[4]),
          "source": r[5], "why": strip_html(r[6])} for i, r in enumerate(D.R)]
changes = [{"at": c.get("at", ""), "what": c.get("what", ""), "why": c.get("why", "")} for c in (D.st.get("changes") or [])]
deviations = []
for d in D.devs:
    t, b = split_title(d)
    deviations.append({"title": t, "body": b})
approvals = [{"name": a[0], "what": strip_html(a[1]), "effect": strip_html(a[2])} for a in D.approve]
sections = [{"key": k, "title": v} for k, v in D.SEC.items()]

payload = {"params": params, "rules": rules, "changes": changes,
           "deviations": deviations, "approvals": approvals, "sections": sections}
content = json.dumps(payload, sort_keys=True, ensure_ascii=False) + ENGINE_SHA
content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]

try:
    v = json.load(open(VFILE))
except Exception:
    v = {"version": "v1.0", "hash": None, "history": []}

prev_hash = v.get("hash")
if prev_hash is None:
    version = "v1.0"
    what = "First version on the page: the full rules set as it stands."
elif prev_hash == content_hash and v.get("engine_sha") == ENGINE_SHA:
    version = v["version"]
    what = None
else:
    major, minor = v["version"].lstrip("v").split(".")
    version = "v%s.%d" % (major, int(minor) + 1)
    latest = changes[-1] if changes else {"at": "", "what": ""}
    changed = []
    old = v.get("sections") or {}
    for k, val in payload.items():
        if json.dumps(old.get(k), sort_keys=True, ensure_ascii=False) != json.dumps(val, sort_keys=True, ensure_ascii=False):
            changed.append(k)
    what = "Changed: %s. Latest change entry %s - %s." % (", ".join(changed) or "content", latest["at"], latest["what"])

history = v.get("history") or []
if what:
    history.append({"version": version, "at": NOW, "engine_sha": ENGINE_SHA, "what": what})

meta = {"version": version, "generated_at": NOW, "engine_sha": ENGINE_SHA, "engine_lines": ENGINE_LINES,
        "counts": {"params": len(params), "rules": len(rules),
                   "spec": sum(1 for r in rules if r["source"] == "spec"),
                   "engine": sum(1 for r in rules if r["source"] == "engine"),
                   "changes": len(changes), "deviations": len(deviations), "approvals": len(approvals)},
        "history": history[-12:]}

os.makedirs(OUT, exist_ok=True)
half = (len(rules) + 1) // 2
for name, obj in [("rules_meta", meta), ("rules_params", {"rows": params}),
                  ("rules_list_a", {"rows": rules[:half]}), ("rules_list_b", {"rows": rules[half:]}),
                  ("rules_changes", {"rows": changes}), ("rules_deviations", {"rows": deviations}),
                  ("rules_approvals", {"rows": approvals}), ("rules_sections", {"rows": sections})]:
    json.dump(obj, open(f"{OUT}/{name}.json", "w"), ensure_ascii=False)

json.dump({"version": version, "hash": content_hash, "engine_sha": ENGINE_SHA,
           "history": history, "sections": payload}, open(VFILE, "w"), ensure_ascii=False)

if what:
    open(f"{OUT}/rules_dirty.flag", "w").write(version)

print(json.dumps({"version": version, "generated_at": NOW, "engine_sha": ENGINE_SHA[:16],
                  "changed": bool(what), "what": what,
                  "sizes": {n: os.path.getsize(f"{OUT}/{n}.json") for n in
                            ("rules_meta", "rules_params", "rules_list_a", "rules_list_b", "rules_changes", "rules_deviations", "rules_approvals")}}))
