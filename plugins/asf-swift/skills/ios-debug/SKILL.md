---
name: ios-debug
description: >
  Self-healing build loop for an iOS app — build, read the errors, fix the Swift code or project.yml, rebuild until
  green, optionally run the app and fix crashes from its log. Use when the build is broken or a change must compile
  and launch — "fix the build", "it does not compile", "build and fix", «почини сборку», «не собирается». Settings
  from the ios-build skill.
argument-hint: "<project-dir> [--run] [--max=N] [--timeout=N]"
model: opus
context: fork
agent: general-purpose
allowed-tools: Bash, Read, Edit, Grep, Glob
disable-model-invocation: true
---

# iOS debug

Options from `$ARGUMENTS`: `--run` — after a green build, run the app and check its log; `--timeout=N` — seconds of
log (default 20); `--max=N` — fix iterations (default 5).

When another session works in the same repository, work in your own git worktree of it.

## Phase 1: build loop

1. Build: `bash <asf-swift root>/skills/ios-build/scripts/build.sh <project-dir>`.
2. Green → Phase 2 with `--run`, else Phase 3.
3. Red:
   - take the `error:` lines and read each file around the line;
   - fix the cause, not the symptom, within the injected Swift rules contract: no force unwraps, no `try!`, no
     `@preconcurrency` or `nonisolated(unsafe)` to silence strict concurrency unless the type is truly safe (then a
     one-line reason on the declaration);
   - a missing or renamed file in an XcodeGen project: fix `project.yml` or rerun with `--generate`;
   - signing or provisioning errors are not code: stop and report (simulator builds need no signing);
   - `database is locked`: another build runs; rerun with `DERIVED_DATA=<dir>`;
   - iteration + 1; below max → step 1, else stop.

## Phase 2: run and check (only with `--run`)

1. Keywords from the task plus error patterns: `--include="<keyword>|error|crash|fatal"`.
2. `bash <asf-swift root>/skills/ios-run/scripts/run.sh <project-dir> --no-build --timeout=20 --include="…" [-- <demo_args for the screen>]`.
3. Grep the log (crashes, `$3=="E"`/`"F"` lines, the app subsystem). A crash report from the run → read the crashed
   thread.
4. No issue → Phase 3. Issue → fix → Phase 1.

## Phase 3: report

```
## Debug complete
Result: build green | still failing after N iterations
Iterations: N
Fixes:
1. path/File.swift:42 — what and why
Run: no crash, 0 app errors | crash in … (log path)
Next: … (only if something remains)
```

## Safeguards

- Max 5 iterations by default; the same error three times in a row → stop, it needs the user.
- Show every change. Do not commit: the session that called this skill commits with its tests (tests go to the
  `swift-tests-writer` agent).
- Never touch secrets, `.env` files, secret `.xcconfig` files or signing settings.
