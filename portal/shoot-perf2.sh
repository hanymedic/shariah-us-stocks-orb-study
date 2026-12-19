#!/bin/bash
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/screenshots"
python3 "$HERE/serve.py" --fixture --port 8831 >/tmp/p2.log 2>&1 &
SRV=$!
sleep 1.6
shoot () {
  local name="$1" url="$2" w="$3" h="$4"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,$h" --virtual-time-budget=6000 \
    --screenshot="$OUT/$name.png" "$url" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$OUT/$name.png" "$w"
}
shoot v2-light-desktop "http://127.0.0.1:8831/#/performance?source=replay" 1440 3800
shoot v2-dark-desktop  "http://127.0.0.1:8831/#/performance?source=replay&theme=dark" 1440 3800
shoot v2-light-phone   "http://127.0.0.1:8831/#/performance?source=replay" 390 9000
shoot v2-dark-phone    "http://127.0.0.1:8831/#/performance?source=replay&theme=dark" 390 9000
shoot v2-scrub-aug      "http://127.0.0.1:8831/#/performance?source=replay&asof=2025-08-15" 1440 3400
shoot v2-scrub-jul      "http://127.0.0.1:8831/#/performance?source=replay&asof=2025-07-10" 1440 3400
kill $SRV 2>/dev/null
wait $SRV 2>/dev/null
