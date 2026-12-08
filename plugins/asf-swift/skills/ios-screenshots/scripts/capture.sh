#!/bin/bash
# Captures one screen of an installed app in a clean store look:
#   capture.sh <udid> <bundle-id> <out.png> [--dark] [--wait=N] [-- launch args]
# Boots the simulator, overrides the status bar (9:41, full battery, full signal), sets the appearance, launches the
# app with the given arguments (e.g. the project's demo_args), waits N seconds (default 4) and saves a PNG.
set -uo pipefail
[ $# -ge 3 ] || { sed -n '2,5p' "$0"; exit 2; }
UDID="$1"; BUNDLE="$2"; OUT="$3"; shift 3
APPEARANCE=light; WAIT=4; ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in --dark) APPEARANCE=dark ;; --wait=*) WAIT="${1#*=}" ;; --) shift; ARGS=("$@"); break ;; esac
  shift
done
xcrun simctl boot "$UDID" >/dev/null 2>&1 || true
xcrun simctl bootstatus "$UDID" -b >/dev/null
xcrun simctl status_bar "$UDID" override --time 9:41 --dataNetwork wifi --wifiMode active --wifiBars 3 \
  --cellularMode active --cellularBars 4 --batteryState charged --batteryLevel 100
xcrun simctl ui "$UDID" appearance "$APPEARANCE"
xcrun simctl launch --terminate-running-process "$UDID" "$BUNDLE" ${ARGS[@]+"${ARGS[@]}"} >/dev/null || exit 1
sleep "$WAIT"
mkdir -p "$(dirname "$OUT")"
xcrun simctl io "$UDID" screenshot --type=png "$OUT" >/dev/null && echo "$OUT"
