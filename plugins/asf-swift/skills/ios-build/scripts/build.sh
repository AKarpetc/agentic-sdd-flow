#!/bin/bash
# Builds an iOS app for the simulator from the settings ios_config.py resolves:
#   build.sh <project-dir> [--clean] [--generate] [--device] [-- extra xcodebuild args]
# --clean drops Build/ in derived data, --generate reruns XcodeGen (also automatic when project.yml is newer than the
# .pbxproj), --device builds for generic iOS without signing. DERIVED_DATA=<dir> overrides the derived data path
# (another session building the same project locks it). Full log: <ios>/build/logs/build-<time>.log.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
[ $# -ge 1 ] || { sed -n '2,7p' "$0"; exit 2; }
ROOT="$(cd "$1" && pwd)"; shift
CLEAN=0; GENERATE=0; DEVICE=0; EXTRA=()
while [ $# -gt 0 ]; do
  case "$1" in
    --clean) CLEAN=1 ;; --generate) GENERATE=1 ;; --device) DEVICE=1 ;;
    --) shift; EXTRA=("$@"); break ;;
    *) EXTRA+=("$1") ;;
  esac
  shift
done
CONFIG="$(python3 "$HERE/ios_config.py" "$ROOT")" || exit 1
eval "$CONFIG"
DD="$IOS_DERIVED_DATA"
[ -n "$IOS_DISCOVERED" ] && echo "discovered (not configured): $IOS_DISCOVERED"

if [ -n "${IOS_XCODEGEN:-}" ]; then
  PBX="${IOS_PROJECT:-}/project.pbxproj"
  if [ "$GENERATE" = 1 ] || [ ! -f "$PBX" ] || [ "$IOS_XCODEGEN" -nt "$PBX" ]; then
    (cd "$(dirname "$IOS_XCODEGEN")" && xcodegen generate --quiet --spec "$IOS_XCODEGEN") || exit 1
  fi
fi
[ "$CLEAN" = 1 ] && rm -rf "$DD/Build"

mkdir -p "$IOS_DIR/build/logs"
LOG="$IOS_DIR/build/logs/build-$(date +%Y-%m-%d_%H-%M-%S).log"
if [ -n "${IOS_BUILD_SCRIPT:-}" ] && [ "$DEVICE" = 0 ] && [ -z "${DERIVED_DATA:-}" ]; then
  echo "build: $IOS_BUILD_SCRIPT"
  # shellcheck disable=SC2086
  $IOS_BUILD_SCRIPT "${EXTRA[@]+"${EXTRA[@]}"}" >"$LOG" 2>&1
else
  if [ -n "${IOS_WORKSPACE:-}" ]; then C=(-workspace "$IOS_WORKSPACE"); else C=(-project "$IOS_PROJECT"); fi
  if [ "$DEVICE" = 1 ]; then DEST=(-destination "generic/platform=iOS" CODE_SIGNING_ALLOWED=NO)
  elif [ -n "$IOS_UDID" ]; then DEST=(-destination "platform=iOS Simulator,id=$IOS_UDID")
  else DEST=(-destination "generic/platform=iOS Simulator"); fi
  echo "build: $IOS_SCHEME ($IOS_CONFIGURATION) on ${IOS_SIMULATOR} ${IOS_UDID}"
  xcodebuild "${C[@]}" -scheme "$IOS_SCHEME" -configuration "$IOS_CONFIGURATION" "${DEST[@]}" \
    -derivedDataPath "$DD" build "${EXTRA[@]+"${EXTRA[@]}"}" >"$LOG" 2>&1
fi
STATUS=$?
grep -E "error:|\*\* BUILD (SUCCEEDED|FAILED) \*\*|database is locked" "$LOG" | sort -u | head -40
WARN=$(grep -c "warning:" "$LOG" || true)
echo "warnings: $WARN"
echo "log: $LOG"
if [ $STATUS -eq 0 ]; then echo "Build succeeded"; else echo "Build failed (exit $STATUS)"; fi
exit $STATUS
