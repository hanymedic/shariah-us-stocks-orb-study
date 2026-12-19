#!/bin/bash
# Every shipped screenshot, taken from the synthetic replay fixture and nothing else.
#
# There is no real session in this tree: the fixture is the only source, it is marked synthetic in
# the file and banner-marked on the page, so no picture here shows an account that trades.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/screenshots"
PORT=8851
python3 "$HERE/serve.py" --fixture --port $PORT >/tmp/shoot-all.log 2>&1 &
SRV=$!
sleep 1.6
shoot () {  # name url width height
  local name="$1" url="$2" w="$3" h="$4"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,$h" --virtual-time-budget=7000 \
    --screenshot="$OUT/$name.png" "$url" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$OUT/$name.png" "$w"
}
B="http://127.0.0.1:$PORT"
shoot fixture-dashboard   "$B/#/dashboard"                       1440 3200
shoot fixture-stock       "$B/#/stock"                           1240 3000
shoot fixture-system      "$B/#/system"                          1440 3200
shoot v2-light-desktop    "$B/#/performance?source=replay"       1440 3800
shoot v2-dark-desktop     "$B/#/performance?source=replay&theme=dark" 1440 3800
shoot v2-light-phone      "$B/#/performance?source=replay"        390 9000
shoot v2-dark-phone       "$B/#/performance?source=replay&theme=dark" 390 9000
shoot v2-scrub-aug        "$B/#/performance?source=replay&asof=2025-08-15" 1440 3400
shoot v2-scrub-jul        "$B/#/performance?source=replay&asof=2025-07-10" 1440 3400
kill $SRV 2>/dev/null
wait $SRV 2>/dev/null
echo "shot into $OUT"
grep -c "api/performance" /tmp/shoot-all.log
