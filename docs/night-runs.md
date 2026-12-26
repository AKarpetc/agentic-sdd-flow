# Night runs

A task the session hub starts at its time, with nobody at the keyboard: tests in a booked slot, a nightly check, long work
that needs the machine to itself. Русский: [night-runs.ru.md](night-runs.ru.md).

Say it to a session — "at 00:00 run the load tests" — and the `night-run` skill writes the task and schedules it. By hand:

```
asf-hub schedule add --as shop-dev-claude --at "00:00" --key ABC-7 "Run tests/load, compare with docs/load.md"
asf-hub schedule
```

The project needs the `orchestration` block ([orchestrate.md](orchestrate.md)).

## Turn it on

```
asf-hub schedule install     # the minute timer
asf-hub schedule alarm       # prints the command that lets the hub wake this Mac
asf-hub schedule check       # what would keep a run from starting
```

`install` writes a launchd agent that runs `asf-hub schedule tick` every minute and catches up right after a wake. It keeps
the `PATH` of the shell you run it from. On Linux and in WSL it prints the line for `crontab -e` instead.

`alarm` is for a Mac that sleeps: only root may set `pmset schedule wake`. It prints the `sudo` command that installs a
`sudoers` rule; run it once. The rule allows setting and cancelling wakes tagged `asf-schedule`, nothing else.
Remove it with `sudo rm /etc/sudoers.d/asf-schedule`. Without it a run starts only while the Mac is awake.

In the night the clocks go back, a run shortly after the repeated hour may find the Mac asleep again: the alarm rings an
hour early.

For the night leave the Mac on its charger, with the lid open and you logged in. After a restart nothing runs until
you log in.

## What happens

| When | What the hub does |
|---|---|
| a run is scheduled | checks what a launch checks and sets the wake alarm 2 minutes before its time |
| its time comes | starts a worker session named after the key, date and time: `shop-abc-7-1227-0000-claude` |
| from 5 minutes before until the run ends | keeps the Mac awake |
| the start is refused: no room on the machine, the last run of this schedule still works | tries every minute until `--late` has passed |
| it is too late | misses the run and leaves the note "… did not run" with the reason |

The session gets a brief with the task and the rules of working alone:

- a question goes to Telegram; until you answer with `/tell`, it goes on with another part or takes the option that is easiest
  to undo, and gives up only when none is left and a wrong choice would be costly;
- a call the permission check refuses is not reached another way;
- nothing it started keeps running after it;
- the report is at `<orchestration.dir>/<KEY>-<date>-<time>/report.md`, and a note in the hub links it.

`/status` in Telegram and `asf-hub brief` show what is scheduled and what was missed in the last day.

## Commands

| Command | What it does |
|---|---|
| `asf-hub schedule add --as NAME --at T --key KEY "task"` | schedule a task; `--at` is `HH:MM`, its next occurrence in local time, or `YYYY-MM-DD HH:MM` |
| `… --every day\|weekdays\|mon,thu` | repeat it |
| `… --brief FILE` | take the task from a file; it is read at once |
| `… --late 30m` | how long after its time it may still start; default `2h` |
| `… --worktree [--base REF]` | work in a worktree and branch of its own; without it, in the repository itself |
| `… --tool`, `--model`, `--repo`, `--project-dir` | as for `asf-hub dispatch` |
| `asf-hub schedule [list] [--all]` | what waits; `--all` adds what is over |
| `asf-hub schedule cancel ID --as NAME` | take one out; a run it started goes on |
| `asf-hub schedule run ID` | start its task now, unless its last run still works; its own time stays |
| `asf-hub schedule check` | the timer, the alarm, the charger, the lid; exit code 1 when something is missing |
| `asf-hub schedule uninstall` | stop the timer |

A worker session cannot schedule, start or cancel runs. The timer's log is `~/.agentic-sdd-flow/hub/schedule.log`.
