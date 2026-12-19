#!/bin/bash
# Screenshots of the performance view: the live session, the synthetic replay fixture, and a box
# with nothing on it yet. Desktop and phone width, full page, cropped to the footer.
#   ./shoot-perf.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/screenshots"
mkdir -p "$OUT" /tmp/perf-empty-sessions /tmp/perf-empty-replay

shoot () {  # name url width height
  local name="$1" url="$2" w="$3" h="$4"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,$h" --virtual-time-budget=6000 \
    --screenshot="$OUT/$name.png" "$url" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$OUT/$name.png" "$w"
}

start () {  # port flags...
  local port="$1"; shift
  python3 "$HERE/serve.py" --port "$port" "$@" >/tmp/perf-shoot-$port.log 2>&1 &
  echo $!
}

P1=$(start 8801 --home "$HERE/sample" --sessions "$HERE/sample" --replay)
P2=$(start 8802 --fixture)
P3=$(start 8803 --home /tmp/perf-empty-sessions --sessions /tmp/perf-empty-sessions --replay-dir /tmp/perf-empty-replay --replay)
sleep 1.6

shoot perf-live-desktop   "http://127.0.0.1:8801/#/performance" 1440 3800
shoot perf-live-phone     "http://127.0.0.1:8801/#/performance" 390 9000
shoot perf-replay-desktop "http://127.0.0.1:8802/#/performance?source=replay" 1440 3800
shoot perf-replay-phone   "http://127.0.0.1:8802/#/performance?source=replay" 390 11000
shoot perf-empty-desktop  "http://127.0.0.1:8803/#/performance" 1440 2000
shoot perf-empty-phone    "http://127.0.0.1:8803/#/performance" 390 3000
shoot perf-replay-range   "http://127.0.0.1:8802/#/performance?source=replay&from=2025-08-01&to=2025-10-31" 1440 3400

kill $P1 $P2 $P3 2>/dev/null
wait $P1 $P2 $P3 2>/dev/null
