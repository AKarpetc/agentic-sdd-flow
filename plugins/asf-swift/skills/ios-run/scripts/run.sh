#!/bin/bash
# Builds, installs and launches an iOS app on its simulator and records the app's log:
#   run.sh <project-dir> [--no-build] [--logs-only] [--reinstall] [--timeout=N] [--include=REGEX] [-- launch args]
# Settings from ios-build/scripts/ios_config.py. Launch args default to launch_args. Logs: <ios>/build/logs/<time>.raw.log (subsystem or process) and <time>.log (filtered by --include).
set -uo pipefail
SKILLS="$(cd "$(dirname "$0")/../.." && pwd)"
[ $# -ge 1 ] || { sed -n '2,5p' "$0"; exit 2; }
ROOT="$(cd "$1" && pwd)"; shift
BUILD=1; LOGS_ONLY=0; REINSTALL=0; TIMEOUT=15; INCLUDE=""; ARGS=(); HAVE_ARGS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --no-build) BUILD=0 ;; --logs-only) LOGS_ONLY=1; BUILD=0 ;; --reinstall) REINSTALL=1 ;;
    --timeout=*) TIMEOUT="${1#*=}" ;; --include=*) INCLUDE="${1#*=}" ;;
    --) shift; ARGS=("$@"); HAVE_ARGS=1; break ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done
CONFIG="$(python3 "$SKILLS/ios-build/scripts/ios_config.py" "$ROOT" --boot)" || exit 1
eval "$CONFIG"
[ -n "$IOS_UDID" ] || { echo "no simulator, see the message above" >&2; exit 1; }
[ -n "${IOS_BUNDLE_ID:-}" ] || { echo "no bundle_id: set "bundle_id" in .claude/asf-swift.json" >&2; exit 1; }
if [ "$HAVE_ARGS" = 0 ] && [ -n "${IOS_LAUNCH_ARGS:-}" ]; then
  # shellcheck disable=SC2206
  ARGS=($IOS_LAUNCH_ARGS)
fi
open -a Simulator --args -CurrentDeviceUDID "$IOS_UDID" 2>/dev/null || true

if [ "$BUILD" = 1 ]; then
  "$SKILLS/ios-build/scripts/build.sh" "$ROOT" | tail -4 || exit 1
fi
if [ "$LOGS_ONLY" = 0 ]; then
  DD="$IOS_DERIVED_DATA"
  APP=""
  for candidate in "$DD/Build/Products/$IOS_CONFIGURATION-iphonesimulator"/*.app; do
    [ -d "$candidate" ] || continue
    id=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$candidate/Info.plist" 2>/dev/null)
    [ "$id" = "$IOS_BUNDLE_ID" ] && { APP="$candidate"; break; }
  done
  [ -n "$APP" ] || { echo "no built .app with $IOS_BUNDLE_ID in $DD (build first)" >&2; exit 1; }
  xcrun simctl terminate "$IOS_UDID" "$IOS_BUNDLE_ID" >/dev/null 2>&1 || true
  [ "$REINSTALL" = 1 ] && xcrun simctl uninstall "$IOS_UDID" "$IOS_BUNDLE_ID" >/dev/null 2>&1
  xcrun simctl install "$IOS_UDID" "$APP" || exit 1
  EXE=$(/usr/libexec/PlistBuddy -c "Print :CFBundleExecutable" "$APP/Info.plist")
else
  EXE=""
fi

mkdir -p "$IOS_DIR/build/logs"
STAMP=$(date +%Y-%m-%d_%H-%M-%S)
RAW="$IOS_DIR/build/logs/$STAMP.raw.log"; OUT="$IOS_DIR/build/logs/$STAMP.log"
PRED="subsystem BEGINSWITH \"${IOS_LOG_SUBSYSTEM:-$IOS_BUNDLE_ID}\""
[ -n "$EXE" ] && PRED="$PRED OR process == \"$EXE\""
xcrun simctl spawn "$IOS_UDID" log stream --style compact --level debug --predicate "$PRED" >"$RAW" 2>&1 &
LOGPID=$!
START=$(date +%s)
sleep 1
if [ "$LOGS_ONLY" = 0 ]; then
  echo "launch: $IOS_BUNDLE_ID ${ARGS[*]+"${ARGS[*]}"} on $IOS_SIMULATOR ($IOS_UDID)"
  xcrun simctl launch --terminate-running-process "$IOS_UDID" "$IOS_BUNDLE_ID" ${ARGS[@]+"${ARGS[@]}"} || {
    kill $LOGPID 2>/dev/null; exit 1; }
fi
sleep "$TIMEOUT"
kill $LOGPID 2>/dev/null; wait $LOGPID 2>/dev/null

if [ -n "$INCLUDE" ]; then grep -E -i "$INCLUDE|error|fault|crash|fatal|exception" "$RAW" >"$OUT" || true
else cp "$RAW" "$OUT"; fi
RUNNING=$(xcrun simctl spawn "$IOS_UDID" launchctl list 2>/dev/null | grep -c "UIKitApplication:$IOS_BUNDLE_ID" || true)
CRASHES=$(find "$HOME/Library/Logs/DiagnosticReports" -name "${EXE:-none}*.ips" -newermt "@$START" 2>/dev/null)
echo "lines: raw $(wc -l <"$RAW" | tr -d ' '), filtered $(wc -l <"$OUT" | tr -d ' ')"
echo "errors and faults (type E/F): $(awk '$3=="E"||$3=="F"' "$OUT" | wc -l | tr -d ' ')"
echo "app subsystem lines: $(grep -c "\[${IOS_LOG_SUBSYSTEM:-$IOS_BUNDLE_ID}" "$OUT" || true)"
echo "app running after ${TIMEOUT}s: $([ "$RUNNING" -gt 0 ] && echo yes || echo no)"
[ -n "$CRASHES" ] && echo "crash reports: $CRASHES"
echo "log: $OUT"
