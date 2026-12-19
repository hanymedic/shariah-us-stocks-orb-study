#!/bin/bash
# The four pictures the two-tab rebuild has to be judged on: each tab with nothing on disk, and
# each tab with data.
#
#   ./shoot-tabs.sh
#
# The empty half runs against an empty directory, which is the state he opened the page in when it
# showed him nothing. The data half is the shipped synthetic fixture, banner-marked on the page, so
# no picture here shows an account that trades.
#
# The times in the strip are printed in the reader's own zone, so the picture depends on TZ:
# `TZ=<the viewer's zone> ./shoot-tabs.sh` shows what a viewer outside New York sees.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/screenshots"
EMPTY=/tmp/portal-tabs-empty
PORT_A=8861
PORT_B=8862

mkdir -p "$OUT"
rm -rf "$EMPTY"
mkdir -p "$EMPTY/replay"

shoot () {  # name port width height hash
  local name="$1" port="$2" w="$3" h="$4" hash="$5"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,$h" --virtual-time-budget=8000 \
    --screenshot="$OUT/$name.png" "http://127.0.0.1:$port/#/$hash" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$OUT/$name.png" "$w"
}

# nothing on disk: the shell, the two tabs, and both empty states
python3 "$HERE/serve.py" --home "$EMPTY" --sessions "$EMPTY" --replay-dir "$EMPTY/replay" \
  --port $PORT_A >/tmp/shoot-tabs-empty.log 2>&1 &
A=$!
sleep 1.6
shoot tabs-empty-live       $PORT_A 1440 1500 live
shoot tabs-empty-historical $PORT_A 1440 1100 historical
kill $A 2>/dev/null
wait $A 2>/dev/null

# data: the shipped fixture, which the page marks as not engine output on every screen
python3 "$HERE/serve.py" --fixture --port $PORT_B >/tmp/shoot-tabs-data.log 2>&1 &
B=$!
sleep 1.8
shoot tabs-data-live        $PORT_B 1440 2000 live
shoot tabs-data-historical  $PORT_B 1440 3400 historical
kill $B 2>/dev/null
wait $B 2>/dev/null

echo "shot into $OUT"
