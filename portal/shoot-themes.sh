#!/bin/bash
# Both themes, desktop and phone, against the synthetic replay fixture. The dark shots go through
# the same theme path the header button uses, with the theme in the hash so the link carries it.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/screenshots"
python3 "$HERE/serve.py" --fixture --port 8811 >/tmp/theme-shoot.log 2>&1 &
SRV=$!
sleep 1.6
shoot () {
  local name="$1" url="$2" w="$3" h="$4"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size="$w,$h" --virtual-time-budget=6000 \
    --screenshot="$OUT/$name.png" "$url" >/dev/null 2>&1
  python3 "$HERE/trim.py" "$OUT/$name.png" "$w"
}
shoot perf-replay-light-desktop "http://127.0.0.1:8811/#/performance?source=replay" 1440 4600
shoot perf-replay-light-phone   "http://127.0.0.1:8811/#/performance?source=replay" 390 9000
shoot perf-replay-dark-desktop  "http://127.0.0.1:8811/#/performance?source=replay&theme=dark" 1440 4600
shoot perf-replay-dark-phone    "http://127.0.0.1:8811/#/performance?source=replay&theme=dark" 390 9000
shoot perf-live-light-desktop   "http://127.0.0.1:8811/#/performance" 1440 3000
shoot perf-empty-dark-desktop   "http://127.0.0.1:8811/#/performance?source=live&theme=dark" 1440 2600
kill $SRV 2>/dev/null
wait $SRV 2>/dev/null
