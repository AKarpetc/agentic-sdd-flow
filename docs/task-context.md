# The task file

A long session is compacted, and a new session knows nothing of the last one. The task file keeps what the conversation
would lose: what was done, decided and ruled out, and what comes next. Sessions write it, a hook brings it back.
Русский: [task-context.ru.md](task-context.ru.md).

## Turn it on

A block in `.claude/agentic-sdd-flow.json`; an empty one takes the defaults:

```json
"taskContext": { "dir": "temp/plans/tasks", "remindAt": 80000, "remindEvery": 60000 }
```

| Key | Meaning |
|---|---|
| `dir` | the folder of the files, relative to the project root; default `<plansDir>/tasks` |
| `remindAt` | context size in tokens at which a session without a file is asked for one |
| `remindEvery` | tokens after which a session is asked to bring its file up to date; `0` turns the reminders off |

Keep the folder out of git when the files are nobody else's business.

## What happens

| When | What the hook does |
|---|---|
| a session writes `<dir>/<KEY>.md`, or reads one while it has no task | ties the session to this task; reading another task's file later changes nothing |
| a session without a file reaches `remindAt` | asks it to write one, twice at most: it may be a one-off question |
| the session has not written its file for `remindEvery` tokens | asks to bring it up to date, whoever else keeps it fresh |
| before a compaction | tells the summary what to keep word for word: the user's requests and corrections, decisions, what was ruled out, next steps |
| after it | puts the file back into the conversation and saves the summary as `<KEY>.summary.md` beside it, secrets masked |
| a new session starts on a branch that carries the key, or its first prompt names the file | puts the file into the conversation |

The file has the sections Goal, Done, In progress, Next, Decisions, Ruled out, Open questions and How to check. It is
plain Markdown: write into it yourself, and the next session reads it. Up to 8 000 characters come back; a longer file is
cut and names its path. To go on with a task in a new session, name it: "go on with ABC-7"; that wins over the branch.
`README.md`, `INDEX.md` and links that lead out of the folder are not tasks.

Subagents and workers of the orchestrator are left alone: workers have a handover of their own
([orchestrate.md](orchestrate.md)). What a session is tied to is kept in `~/.agentic-sdd-flow/tasks/` for 30 days.
