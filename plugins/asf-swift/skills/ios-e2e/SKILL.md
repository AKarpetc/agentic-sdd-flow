---
name: ios-e2e
description: >
  Run an iOS app's UI tests (XCUITest) and unit tests on its simulator and summarise passed and failed tests with
  failure messages and screenshots from the result bundle. Use for "run the UI tests", "run the app's tests", "are the
  tests green", «прогони UI-тесты», «запусти e2e». Settings from the ios-build skill (.claude/asf-swift.json, the
  "## iOS" section of CLAUDE.md, project.yml).
argument-hint: "<project-dir> [ui|unit|all|Class[/testMethod]|unit:Class ...] [--generate]"
model: sonnet
context: fork
agent: general-purpose
allowed-tools: Bash, Read, Grep, Glob
---

# iOS tests

```bash
bash <asf-swift root>/skills/ios-e2e/scripts/e2e.sh <project-dir> [selection ...] [--generate] [-- <xcodebuild args>]
```

Selection (several allowed):
- nothing or `ui` — the whole `ui_tests` target;
- `unit` — the `unit_tests` target; `all` — the scheme's test action;
- `CheckoutUITests` or `CheckoutUITests/testPaysWithACard` — a class or one test in `ui_tests`;
- `unit:PriceTests` — a class in `unit_tests`; `<Target>/<Class>[/<test>]` — explicit.

The script regenerates an XcodeGen project when `project.yml` is newer (or with `--generate`), builds what the tests
need, runs them on the project simulator with the configured `test_plan` and `test_flags` (or through `test_script`),
and mutes the XCTest log subsystem on the simulator (long UI runs on iOS 17 crash otherwise). `SIMULATOR=<name|UDID>`
and `DERIVED_DATA=<dir>` override the settings; then `test_script` is skipped. `RESULT_BUNDLE=<path>` writes the
result bundle there. Run one test command at a time: two xcodebuild runs on one simulator fail each other.

Flaky UI tests: pass `-- -retry-tests-on-failure -test-iterations 3`.

## Report

From the script output:
- `result: Passed|Failed  passed N, failed N, skipped N, expected failures N`;
- each `FAIL <target>/<test>: <message>`;
- `WARNING: no tests ran` means the selection matched nothing — fix the names, never report green;
- the failure attachments folder — open the PNG of each failed test and say what the screen shows;
- the result bundle and log paths (`<ios>/build/e2e/`).

For a failure, read the test source around the failing line before guessing a cause. A known bug gets
`XCTExpectFailure` / `withKnownIssue` with a one-line reason, never a deleted assertion.
