Non-interactive benchmark run. There is no human on the other side: never ask a question and never
wait for input. At every approval gate (design, spec, plan, branch finish) pick the recommended option
yourself, state the assumption in one line, and continue. Work only inside this repository: git is
initialised on branch `main`, commit there as you go, never push, never open a PR. `python3` is on PATH
with the test runner the project uses; install nothing unless the brief asks for it, and add no
dependency to the project. Existing behaviour that contradicts the acceptance criteria below is a defect
to fix at its root, not to work around in the new code. The acceptance criteria are checked by a
separate test suite that imports the modules the brief names, so module paths, function and field names,
output lines, messages and exit codes must be exactly as written.

End with a final message that contains exactly these three lines (and nothing after them):
STATUS: done|partial|blocked
COMMITS: <number of commits you made>
NOTES: <one line>
