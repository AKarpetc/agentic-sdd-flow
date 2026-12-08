---
name: ios-run
description: >
  Build, install and launch an iOS app on its simulator with launch arguments, record its log, then report crashes
  and errors. Use to see a change running or to collect logs for a bug — "run the app", "launch on simulator",
  "show the logs", «запусти приложение», «открой экран». Settings from the ios-build skill (.claude/asf-swift.json,
  the "## iOS" section of CLAUDE.md, project.yml).
argument-hint: "<project-dir> [--no-build] [--logs-only] [--reinstall] [--timeout=N] [--include=REGEX] [-- launch args]"
model: sonnet
context: fork
agent: general-purpose
allowed-tools: Bash, Read, Grep, Glob
---

# iOS run

```bash
bash <asf-swift root>/skills/ios-run/scripts/run.sh <project-dir> --timeout=15 [options] [-- launch args]
```

- Always pass `--timeout`; 15 s unless the user says otherwise. The user may act in the Simulator window meanwhile.
- Launch arguments after `--` replace the configured `launch_args`. A demo screen: the project's `demo_args`, e.g.
  `-- -demo -screen settings -AppleLocale en_US`.
- `--no-build` reuses the last build; `--reinstall` uninstalls first (clean app data); `--logs-only` records the log
  of an app that is already running.
- `--include=REGEX` keeps matching lines plus every error, fault, crash and exception line; take the keywords from
  the task (`--include="checkout|purchase"`).
- `SIMULATOR=<name|UDID>` and `DERIVED_DATA=<dir>` override the project settings (another session's simulator or build).

Output: the launch line, line counts, the number of E/F (error/fault) entries, whether the app still runs, new crash
reports from `~/Library/Logs/DiagnosticReports`, and the log path. Two files in `<ios>/build/logs/`:
`<time>.raw.log` (the app's subsystem or process, debug level) and `<time>.log` (filtered).

## After the run

Never read the whole log. Grep it:
- crashes: `grep -i -E "fatal|crash|exception|SIGABRT|SIGSEGV" <log>`
- errors: `awk '$3=="E" || $3=="F"' <log>`
- app messages only: `grep "\[<log_subsystem>" <log>`
- network: `grep -i -E "nsurl|http|task <" <log>`

A crash report (`.ips`) is JSON: read `exception`, `termination` and the first frames of the crashed thread.

Report: the log path, crash or not, the errors related to the task (deduplicated), anything visible about the
scenario. For a visual check take `xcrun simctl io <udid> screenshot <file>.png` and read the PNG.
