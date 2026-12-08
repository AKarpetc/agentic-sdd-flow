#!/bin/bash
# Runs an iOS app's tests on its simulator and summarises the result bundle:
#   e2e.sh <project-dir> [ui|unit|all|Class[/testMethod]|unit:Class[/testMethod]|Target/Class[/testMethod] ...] [-- args]
# Default "ui" = the ui_tests target; a bare Class is looked up in ui_tests, unit:Class in unit_tests.
# Settings from ios-build/scripts/ios_config.py. Result bundle and exported failure attachments:
# <ios>/build/e2e/<time>.xcresult (or RESULT_BUNDLE=<path>), <ios>/build/e2e/<time>-attachments/.
# --generate (or project.yml newer than the .pbxproj) reruns XcodeGen first.
set -uo pipefail
SKILLS="$(cd "$(dirname "$0")/../.." && pwd)"
[ $# -ge 1 ] || { sed -n '2,5p' "$0"; exit 2; }
ROOT="$(cd "$1" && pwd)"; shift
SEL=(); EXTRA=(); GENERATE=0
while [ $# -gt 0 ]; do
  case "$1" in --) shift; EXTRA=("$@"); break ;; --generate) GENERATE=1 ;; *) SEL+=("$1") ;; esac
  shift
done
[ ${#SEL[@]} -eq 0 ] && SEL=(ui)
CONFIG="$(python3 "$SKILLS/ios-build/scripts/ios_config.py" "$ROOT" --boot)" || exit 1
eval "$CONFIG"
[ -n "$IOS_UDID" ] || { echo "no simulator, see the message above" >&2; exit 1; }
DD="$IOS_DERIVED_DATA"
if [ -n "${IOS_XCODEGEN:-}" ]; then
  PBX="${IOS_PROJECT:-}/project.pbxproj"
  if [ "$GENERATE" = 1 ] || [ ! -f "$PBX" ] || [ "$IOS_XCODEGEN" -nt "$PBX" ]; then
    (cd "$(dirname "$IOS_XCODEGEN")" && xcodegen generate --quiet --spec "$IOS_XCODEGEN") || exit 1
  fi
fi

ONLY=()
for s in "${SEL[@]}"; do
  case "$s" in
    ui) [ -n "${IOS_UI_TESTS:-}" ] || { echo "no ui_tests target" >&2; exit 1; }; ONLY+=("-only-testing:$IOS_UI_TESTS") ;;
    unit) [ -n "${IOS_UNIT_TESTS:-}" ] || { echo "no unit_tests target" >&2; exit 1; }; ONLY+=("-only-testing:$IOS_UNIT_TESTS") ;;
    all) ;;
    unit:*) ONLY+=("-only-testing:${IOS_UNIT_TESTS:-}/${s#unit:}") ;;
    *)
      first="${s%%/*}"
      if [ "$first" = "${IOS_UI_TESTS:-}" ] || [ "$first" = "${IOS_UNIT_TESTS:-}" ]; then ONLY+=("-only-testing:$s")
      else ONLY+=("-only-testing:${IOS_UI_TESTS:-}/$s"); fi ;;
  esac
done
mkdir -p "$IOS_DIR/build/e2e"
STAMP=$(date +%Y-%m-%d_%H-%M-%S)
R="${RESULT_BUNDLE:-$IOS_DIR/build/e2e/$STAMP.xcresult}"; LOG="${R%.xcresult}.log"
rm -rf "$R"
PLAN=(); [ -n "${IOS_TEST_PLAN:-}" ] && PLAN=(-testPlan "$IOS_TEST_PLAN")
# shellcheck disable=SC2206
FLAGS=(${IOS_TEST_FLAGS:-})
# XCTest logs every accessibility query into the app's log; on long iOS 17 UI runs XCTAutomationSupport then
# crashes. Muting the subsystem on the simulator avoids it.
xcrun simctl spawn "$IOS_UDID" log config --subsystem com.apple.dt.xctest --mode level:off 2>/dev/null || true

if [ -n "${IOS_TEST_SCRIPT:-}" ] && [ -z "${DERIVED_DATA:-}" ] && [ -z "${SIMULATOR:-}" ]; then
  echo "test: $IOS_TEST_SCRIPT ${ONLY[*]+"${ONLY[*]}"}"
  # shellcheck disable=SC2086
  $IOS_TEST_SCRIPT ${ONLY[@]+"${ONLY[@]}"} -resultBundlePath "$R" ${EXTRA[@]+"${EXTRA[@]}"} >"$LOG" 2>&1
else
  if [ -n "${IOS_WORKSPACE:-}" ]; then C=(-workspace "$IOS_WORKSPACE"); else C=(-project "$IOS_PROJECT"); fi
  echo "test: $IOS_SCHEME on $IOS_SIMULATOR ($IOS_UDID) ${ONLY[*]+"${ONLY[*]}"}"
  xcodebuild "${C[@]}" -scheme "$IOS_SCHEME" ${PLAN[@]+"${PLAN[@]}"} -destination "platform=iOS Simulator,id=$IOS_UDID" \
    -derivedDataPath "$DD" -resultBundlePath "$R" ${FLAGS[@]+"${FLAGS[@]}"} ${ONLY[@]+"${ONLY[@]}"} \
    ${EXTRA[@]+"${EXTRA[@]}"} test >"$LOG" 2>&1
fi
STATUS=$?
if [ ! -d "$R" ]; then
  grep -E "error:|\*\* TEST|\*\* BUILD" "$LOG" | sort -u | head -30
  echo "no result bundle, log: $LOG"; exit $STATUS
fi
xcrun xcresulttool get test-results summary --path "$R" --compact >"$R.summary.json" 2>/dev/null
xcrun xcresulttool get test-results tests --path "$R" --compact >"$R.tests.json" 2>/dev/null
python3 - "$R.summary.json" "$R.tests.json" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1]))
print(f"result: {s.get('result')}  passed {s.get('passedTests', 0)}, failed {s.get('failedTests', 0)}, "
      f"skipped {s.get('skippedTests', 0)}, expected failures {s.get('expectedFailures', 0)}")
if not s.get("totalTestCount"):
    print("WARNING: no tests ran - the selection matched nothing (check target and class names)")
for f in s.get("testFailures", [])[:30]:
    print(f"FAIL {f.get('targetName', '')}/{f.get('testName', '')}: {f.get('failureText', '')[:300]}")
try:
    nodes = json.load(open(sys.argv[2])).get("testNodes", [])
except Exception:
    nodes = []
def walk(n, depth=0):
    if n.get("nodeType") == "Test Case" and n.get("result") not in ("Passed", None):
        print(f"  {n.get('result')}: {n.get('nodeIdentifier', n.get('name'))} ({n.get('duration', '')})")
    for c in n.get("children", []):
        walk(c, depth + 1)
for n in nodes:
    walk(n)
EOF
if grep -q '"failedTests" *: *[1-9]' "$R.summary.json" 2>/dev/null; then
  A="$IOS_DIR/build/e2e/$STAMP-attachments"
  xcrun xcresulttool export attachments --path "$R" --output-path "$A" --only-failures >/dev/null 2>&1 &&
    echo "failure attachments: $A"
fi
echo "result bundle: $R"
echo "log: $LOG"
exit $STATUS
