Non-interactive benchmark run. There is no human on the other side: never ask a question and never
wait for input. At every approval gate (design, spec, plan, branch finish) pick the recommended option
yourself, state the assumption in one line, and continue. Work only inside this repository: git is
initialised on branch `main`, commit there as you go, never push, never open a PR. Xcode, `swift`,
`xcodegen` and `xcrun` are on PATH; install nothing else unless the brief asks for it. Run one
`xcodebuild` at a time. When a simulator test run does not start or hangs, run the unit-level logic on
macOS instead (for a package `swift test`) and say so in NOTES. Existing behaviour that contradicts the
acceptance criteria below is a defect to fix at its root, not to work around in the new code. The
acceptance criteria are checked by a separate XCTest class that calls the types the brief names, so type
names, signatures, cases, labels and texts must be exactly as written.

End with a final message that contains exactly these three lines (and nothing after them):
STATUS: done|partial|blocked
COMMITS: <number of commits you made>
NOTES: <one line>
