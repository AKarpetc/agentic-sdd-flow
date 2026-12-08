# Acceptance criteria, plan tasks and tests

Every route that writes a design or a spec (brainstorming in `quick`, `mix` and `standard`, the spec of `deep`)
ends it with an **`## Acceptance criteria`** section: one list item per criterion, numbered, in EARS form —

```
## Acceptance criteria
- AC-1: When <trigger>, the <system> shall <response>.
- AC-2: While <state>, the <system> shall <response>.
- AC-3: If <unwanted condition>, then the <system> shall <response>.
- AC-4: The <system> shall <response>.                  (always)
- AC-5: Where <feature is enabled>, the <system> shall <response>.
```

- A criterion is a behaviour a test can observe. A rule about the process — the test suite passes, the commit
  message format, a convention every change follows — goes into the plan's Global Constraints, or, when the spec
  must list it, is marked `(process)`: `- AC-9 (process): The whole test suite passes.` `trace.py` skips a
  process criterion in both modes and names it on stderr; no task needs it on its `AC:` line and no test carries
  its tag. Never write one as an ordinary criterion: it becomes a test-tag finding no test can honestly close.
- Every plan task carries an `AC:` line naming the criteria it implements (`AC: AC-1, AC-3`); every id of the
  spec appears on at least one task. The plan reviewer runs `trace.py --plan` and blocks on a missing one.
- Every test written for a criterion carries its id in the pack's tag form, which the entry skill names;
  `workflowArgs.acTag` is the pattern the scripts match.
- Pass the spec to the workflow as `spec`: Analyze stops the run before Implement when it has no `AC-` ids,
  and the final review reports each criterion without a tagged test as an important finding.
- `requireAc: false` goes into the workflow args only when the user says the spec has no criteria to number.

## Trace before the commit

On the routes that write code in this session (`quick`, and `mix` before its review), stage the change and run:

```
python3 <coreRoot>/bin/trace.py --spec <design file> --diff <base> --project-dir <projectDir> \
  --pattern '<workflowArgs.acTag>' --tests <workflowArgs.testGlobs…>
```

Each printed `AC-n has no test` gets its test first; exit 0 means every criterion has one.

The plan reviewer traces the plan the same way: `python3 <coreRoot>/bin/trace.py --spec <spec> --plan <plan>`;
on exit code 1 each printed line is an important finding of area `traceability`.
