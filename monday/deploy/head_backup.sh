#!/bin/sh
# The specification asks for the last hash and the record count every 15 minutes, per file, so a
# deleted tail shows. This writes the copy; wiring it to the mail relay is the deployment step.
set -eu
HOME_DIR="${1:-/opt/pt-sessions/current}"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT="$HOME_DIR/backup/head-$STAMP.json"
mkdir -p "$HOME_DIR/backup"
python3 - "$HOME_DIR" "$OUT" <<'PY'
import json, sys
home, out = sys.argv[1], sys.argv[2]
head = json.load(open(home + "/log/head.json"))
doc = {"head": head.get("head"), "carry": head.get("carry"), "files": head.get("files") or {}}
json.dump(doc, open(out, "w"), indent=1, sort_keys=True)
print(out)
PY
# the mail relay: mail -s "chain head $STAMP" <the alert address configured on the VPS> < "$OUT"
