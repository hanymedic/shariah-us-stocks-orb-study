#!/bin/bash
# Take the three screenshots against a session directory, full page, then crop the empty tail.
#   ./shoot.sh <session-dir> <out-prefix> [extra server flags...]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SESSION="$1"; shift
PREFIX="$1"; shift
PORT="${PORT:-8791}"
FLAGS="${*:-}"

python3 "$HERE/serve.py" --home "$SESSION" --port "$PORT" $FLAGS > /tmp/portal-shoot.log 2>&1 &
SRV=$!
sleep 1.4

shoot () {  # name hash width
  local name="$1" hash="$2" w="$3"
  local out="$HERE/screenshots/$PREFIX-$name.png"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,2600" --virtual-time-budget=5000 \
    --screenshot="$out" "http://127.0.0.1:$PORT/#/$hash" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$out" "$w"
}

shoot dashboard dashboard 1440
shoot stock stock 1240
shoot system system 1440

kill $SRV 2>/dev/null
wait $SRV 2>/dev/null
