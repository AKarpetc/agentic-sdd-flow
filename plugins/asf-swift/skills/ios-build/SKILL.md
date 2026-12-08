---
name: ios-build
description: >
  Build an iOS app (XcodeGen or plain Xcode project) for the simulator with xcodebuild and report errors with file
  and line; regenerates the project from project.yml when it is newer. Use after changing Swift code or project.yml —
  "build the app", "does it compile", "xcodebuild", «собери», «проверь что компилируется». Owns the per-project
  settings (.claude/asf-swift.json or the "## iOS" section of CLAUDE.md) that ios-run, ios-e2e, ios-debug and
  ios-screenshots read.
argument-hint: "<project-dir> [--clean] [--generate] [--device]"
model: sonnet
context: fork
agent: general-purpose
allowed-tools: Bash, Read, Grep, Glob
---

# iOS build

```bash
bash <asf-swift root>/skills/ios-build/scripts/build.sh <project-dir> [--clean] [--generate] [--device] [-- <xcodebuild args>]
```

`<asf-swift root>` is the plugin root named in the injected `<rules-contract pack="asf-swift">` block;
`<project-dir>` is the directory holding `project.yml` or the Xcode project (or an `ios/` folder with them).

- Settings are resolved by `scripts/ios_config.py` (below). Keys nobody configured are listed in the first output
  line `discovered (not configured): …`; if discovery picked something wrong (a wrong scheme, a wrong simulator),
  write that key into the project's config and rerun.
- XcodeGen: when `project.yml` is newer than the `.pbxproj`, the project is missing, or with `--generate`, the script
  runs `xcodegen generate` first. A regenerated project is a change: commit it with the code.
- `--clean` deletes `Build/` in derived data (resolved packages stay). `--device` builds for generic iOS without
  signing (a compile check only).
- `DERIVED_DATA=<dir>` before the command builds into another folder. Use it when the log shows
  `database is locked`: another session is building the same project.
- With `build_script` configured, the script runs it instead of plain xcodebuild (not with `--device` or
  `DERIVED_DATA`).
- A SwiftPM package has no Xcode project: build it with `swift build` (or `<asf-swift root>/scripts/swift-cmd.sh build <dir>`,
  which picks the right one).

## Report

- `Build succeeded` and the warning count, or
- `Build failed` and each `error:` line as `file:line: message`, grouped by file; for a linker or signing error, the
  first 20 lines around it from the log.
- Always the log path (`<ios>/build/logs/build-<time>.log`). Never paste the whole log.

## Project settings (all ios-* skills)

`ios_config.py` takes each key from the first source that names it:

1. the environment: `SIMULATOR=<name|name (iOS X.Y)|UDID>`, `DERIVED_DATA=<dir>`;
2. `<project-dir>/.claude/asf-swift.json` — a JSON object of the keys below;
3. the `## iOS` section of `<project-dir>/CLAUDE.md` — one `- key: value` bullet per key, the value optionally in
   backticks;
4. `project.yml` — the project name, the first iOS `application` target (scheme), its `PRODUCT_BUNDLE_IDENTIFIER`
   (or `bundleIdPrefix` + target name), the `bundle.unit-test` and `bundle.ui-testing` targets, the iOS deployment
   target;
5. discovery — the only `.xcworkspace`/`.xcodeproj` under `ios/` or the root, `xcodebuild -list`,
   `-showBuildSettings`, the newest available iPhone simulator on a runtime at least `min_ios`.

Paths are relative to `<project-dir>`. Write only the keys the other sources get wrong.

```json
{
  "scheme": "Notes",
  "simulator": "iPhone 17 (iOS 26.0)",
  "test_flags": "-parallel-testing-enabled NO -retry-tests-on-failure -test-iterations 3",
  "launch_args": "-AppleLocale en_US -AppleLanguages (en)",
  "demo_args": "-demo -screen {screen}"
}
```

| Key | Meaning | When missing |
|---|---|---|
| `project` / `workspace` | the Xcode project or workspace | `project.yml` name, else the only one under `ios/` or the root |
| `scheme` | the app scheme | the `application` target in `project.yml`, else the scheme named like the project, else the first that is not tests or an extension |
| `bundle_id` | the app's bundle identifier | `project.yml`, else `xcodebuild -showBuildSettings` |
| `simulator` | name, `name (iOS X.Y)` or UDID | the newest available iPhone on a runtime ≥ `min_ios` |
| `min_ios` | the lowest runtime a simulator may run | the deployment target in `project.yml`, else `17.0` |
| `configuration` | build configuration | `Debug` |
| `xcodegen` | the XcodeGen spec | `project.yml` in the project dir or `ios/` |
| `derived_data` | derived data folder (keep it git-ignored) | `<ios>/build/DerivedData` |
| `unit_tests` / `ui_tests` | test targets | the `bundle.unit-test` / `bundle.ui-testing` target, else the target ending in `Tests` / `UITests` |
| `test_plan` | `xcodebuild -testPlan` | none |
| `test_flags` | extra `xcodebuild test` flags | `-parallel-testing-enabled NO` |
| `build_script` / `test_script` | the project's own scripts, replacing plain xcodebuild | none |
| `launch_args` | arguments for every launch | none |
| `demo_args` | demo-mode arguments for scenarios and screenshots (`{screen}` placeholder) | none |
| `screenshots_script` / `store_screenshots` | the project's capture and panel scripts (`{udid}`, `{raw}`, `{out}` placeholders) | none |
| `log_subsystem` | the `os.Logger` subsystem `ios-run` filters on | `bundle_id` |

Resolve them yourself: `eval "$(python3 <asf-swift root>/skills/ios-build/scripts/ios_config.py <project-dir>)"`
gives `IOS_*` variables (`--json` prints them, `--boot` boots the simulator). A simulator the project needs and the
machine lacks: `xcrun simctl create "<name>" <device-type> <runtime>`. Facts about one project (a runtime its
StoreKit tests need, a flaky UI suite that needs retries) belong in that project's config or CLAUDE.md, not here.
