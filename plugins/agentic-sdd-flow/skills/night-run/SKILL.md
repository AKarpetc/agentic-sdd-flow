---
name: night-run
description: >
  Use when the user wants an agent session to start by itself at a time on their own machine, with nobody at the keyboard —
  "run the tests at 00:00", "do this tonight", "every weekday at 07:00 check …", "в 00:00 прогони тесты", "ночью прогони",
  "запланируй прогон", "что запланировано", "отмени ночной прогон". Not for cloud agents, and not for a reminder in this session.
argument-hint: '"<when>" <KEY> <task>'
---

# night-run

The session hub starts the task at its time as a worker session of the owner: it works alone, asks in Telegram, writes a
report and leaves a note in the hub. `asf-hub` below means `"${CLAUDE_PLUGIN_ROOT}/bin/asf-hub"`; reference:
[docs/night-runs.md](https://github.com/AKarpetc/agentic-sdd-flow/blob/main/docs/night-runs.md).

## Schedule one

1. **Only on the user's word.** Schedule what the user asked for, at the time they named. Do not pick a time or a shared
   environment's slot yourself. A task that pushes, merges, deploys or loads a shared environment needs the user's yes to that
   very action, and the task text says it was given.
2. **Write the task for somebody who has not seen this conversation:** what to do step by step, the folder, commands and
   documents by absolute path, which environment and until when, how to tell success, what to do when a step fails, what
   to clean up. No passwords or tokens: say where they are kept. Longer than a few lines → a file and `--brief`.
3. **Try it by day.** Run the first cheap step now — the host answers, the credentials work, the command starts — and
   write what you found into the task. A mistake found at night costs the night.
4. Schedule:

   ```
   asf-hub schedule add --as <your session> --at "00:00" --key <KEY> --brief <file> --project-dir <project root> --repo <repo>
   ```

   `--at "YYYY-MM-DD HH:MM"` for one date, `--every day|weekdays|mon,thu` to repeat, `--late 30m` when a late start is worse
   than none (default 2h), `--worktree` when it changes code, `--model` for another model.
5. `asf-hub schedule check`. A line with `!` would keep the run from starting: tell the user the line and the command in it.
   `asf-hub schedule alarm` prints a `sudo` command; the user runs it, never you.
6. Tell the user the start time from the output, where the report will be, and what the check said.

## Afterwards

- What waits: `asf-hub schedule list`; take one out: `asf-hub schedule cancel <id> --as <your session>`; start it now:
  `asf-hub schedule run <id>`.
- "How did the night go?" → `asf-hub schedule list --all` names the last run and its report: read the report and answer from
  it. A run that never started leaves the note "… did not run" with the reason.
- A run in progress is a worker of `owner`: `asf-hub runs`, `asf-hub events <run id>`, `asf-hub stop <worker> --as owner`
  from the user's own terminal.
