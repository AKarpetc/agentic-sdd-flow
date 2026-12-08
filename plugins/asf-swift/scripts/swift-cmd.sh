#!/bin/bash
# The asf-swift pack's commands for an XcodeGen/Xcode app or a SwiftPM package:
#   swift-cmd.sh build    <project-dir>
#   swift-cmd.sh test     <project-dir> [unit|ui|all|Class[/test]|unit:Class ...]   (default: unit; a package runs
#                                                                                   `swift test [--filter <arg>]`)
#   swift-cmd.sh lint     <project-dir>
#   swift-cmd.sh coverage <project-dir> --base <rev> [--out <dir>]   changed-line coverage as JSON
#   swift-cmd.sh mutation <project-dir> --base <rev> [--out <dir>]   Muter on the changed files, or "not run"
# A directory with project.yml, an .xcodeproj or an .xcworkspace (itself or under ios/) is an app; one with only
# Package.swift is a package. One xcodebuild at a time: the pack's maxParallel is 1.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SKILLS="$(cd "$HERE/../skills" && pwd)"
[ $# -ge 2 ] || { sed -n '2,10p' "$0"; exit 2; }
ACTION="$1"; ROOT="$(cd "$2" && pwd)"; shift 2
BASE=""; OUT=""; REST=()
while [ $# -gt 0 ]; do
  case "$1" in
    --base) BASE="$2"; shift ;; --out) OUT="$2"; shift ;;
    *) REST+=("$1") ;;
  esac
  shift
done
OUT="${OUT:-$ROOT/build/asf}"

kind() {
  local dir
  for dir in "$ROOT" "$ROOT/ios"; do
    if [ -f "$dir/project.yml" ] || compgen -G "$dir/*.xcodeproj" >/dev/null || compgen -G "$dir/*.xcworkspace" >/dev/null; then
      echo app; return
    fi
  done
  [ -f "$ROOT/Package.swift" ] && { echo package; return; }
  echo none
}
KIND="$(kind)"
[ "$KIND" = none ] && { echo "swift-cmd: no project.yml, Xcode project or Package.swift in $ROOT" >&2; exit 2; }

changed_files() {
  git -C "$ROOT" diff --name-only --diff-filter=AM "$BASE" -- '*.swift' | grep -v -E '(^|/)[^/]*Tests(/|\.swift$)' |
    while read -r f; do [ -f "$(git -C "$ROOT" rev-parse --show-toplevel)/$f" ] && echo "$f"; done
}

case "$ACTION" in
  build)
    if [ "$KIND" = app ]; then exec "$SKILLS/ios-build/scripts/build.sh" "$ROOT"; fi
    cd "$ROOT" && exec swift build ;;
  test)
    if [ "$KIND" = app ]; then
      [ ${#REST[@]} -eq 0 ] && REST=(unit)
      exec "$SKILLS/ios-e2e/scripts/e2e.sh" "$ROOT" "${REST[@]}"
    fi
    cd "$ROOT" || exit 2
    FILTER=()
    for sel in ${REST[@]+"${REST[@]}"}; do
      case "$sel" in unit|all) ;; ui) echo "swift-cmd: a package has no UI tests" >&2; exit 2 ;;
        *) FILTER+=(--filter "${sel#unit:}") ;; esac
    done
    exec swift test ${FILTER[@]+"${FILTER[@]}"} ;;
  lint)
    exec python3 "$HERE/check-swift.py" --scan "$ROOT" ;;
  coverage)
    [ -n "$BASE" ] || { echo "swift-cmd coverage: --base <rev> is required" >&2; exit 2; }
    mkdir -p "$OUT"
    if [ "$KIND" = app ]; then
      RESULT_BUNDLE="$OUT/coverage.xcresult" "$SKILLS/ios-e2e/scripts/e2e.sh" "$ROOT" unit -- -enableCodeCoverage YES >&2
      [ -d "$OUT/coverage.xcresult" ] || {
        echo '{"coverage": "not run", "reason": "the unit tests produced no result bundle"}'; exit 0; }
      exec python3 "$HERE/coverage_diff.py" --repo "$ROOT" --base "$BASE" --xcresult "$OUT/coverage.xcresult"
    fi
    cd "$ROOT" || exit 2
    swift test --enable-code-coverage >&2 || true
    PROFILE="$(swift test --show-codecov-path 2>/dev/null | xargs dirname)/default.profdata"
    BINARY="$(find .build/debug/ -maxdepth 1 -name '*PackageTests.xctest' | head -1)"
    [ -d "$BINARY" ] && BINARY="$BINARY/Contents/MacOS/$(basename "$BINARY" .xctest)"
    if [ ! -f "$PROFILE" ] || [ ! -f "$BINARY" ]; then
      echo '{"coverage": "not run", "reason": "swift test produced no coverage profile"}'; exit 0
    fi
    xcrun llvm-cov export -format=lcov -instr-profile "$PROFILE" "$BINARY" >"$OUT/coverage.lcov" 2>/dev/null
    exec python3 "$HERE/coverage_diff.py" --repo "$ROOT" --base "$BASE" --lcov "$OUT/coverage.lcov" ;;
  mutation)
    [ -n "$BASE" ] || { echo "swift-cmd mutation: --base <rev> is required" >&2; exit 2; }
    if ! command -v muter >/dev/null 2>&1; then
      echo '{"mutation": "not run", "reason": "no mutation tool: muter is not installed"}'; exit 0
    fi
    if [ ! -f "$ROOT/muter.conf.yml" ]; then
      echo '{"mutation": "not run", "reason": "no muter.conf.yml: run `muter init` in the project once"}'; exit 0
    fi
    FILES="$(changed_files | paste -sd, -)"
    [ -n "$FILES" ] || { echo '{"mutation": "pass", "reason": "no changed production files"}'; exit 0; }
    mkdir -p "$OUT"
    cd "$ROOT" && muter run --files-to-mutate "$FILES" --format json --output "$OUT/muter.json" >&2
    echo "{\"mutation\": \"see report\", \"report\": \"$OUT/muter.json\"}" ;;
  *)
    sed -n '2,10p' "$0"; exit 2 ;;
esac
