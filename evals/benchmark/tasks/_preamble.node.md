Non-interactive benchmark run. There is no human on the other side: never ask a question and never
wait for input. At every approval gate (design, spec, plan, branch finish) pick the recommended option
yourself, state the assumption in one line, and continue. Work only inside this repository: git is
initialised on branch `main`, commit there as you go, never push, never open a PR. Node and npm are on
PATH and the dependencies are already installed (`npm ci` ran before you started); install nothing else
unless the brief asks for it. Existing behaviour that contradicts the acceptance criteria below is a
defect to fix at its root, not to work around in the new code. The acceptance criteria are checked by a
separate Vitest suite that imports the modules the brief names, so exported names, routes, status codes,
JSON shapes, texts and accessible names must be exactly as written.

End with a final message that contains exactly these three lines (and nothing after them):
STATUS: done|partial|blocked
COMMITS: <number of commits you made>
NOTES: <one line>
