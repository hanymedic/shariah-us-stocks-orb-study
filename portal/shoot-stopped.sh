#!/bin/bash
# One extra capture: the same payload served in live mode, whose heartbeat is a day old, so the
# stop rule can be seen working at the top of the page.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PORT=8795
python3 "$HERE/serve.py" --home "$HERE/sample" --port $PORT > /tmp/portal-live.log 2>&1 &
SRV=$!
sleep 1.4
google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
  --force-device-scale-factor=1 --window-size=1440,2600 --virtual-time-budget=5000 \
  --screenshot="$HERE/screenshots/sample-dashboard-engine-stopped.png" \
  "http://127.0.0.1:$PORT/#/dashboard" >/dev/null 2>&1
python3 "$HERE/trim.py" "$HERE/screenshots/sample-dashboard-engine-stopped.png" 1440
kill $SRV 2>/dev/null
wait $SRV 2>/dev/null
