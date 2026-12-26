# Worker console

`asf-console` is a local web page over the session hub: every worker the hub launched on this machine and on
any number of others reached over ssh, what it is doing, its whole conversation, and the owner's actions on it. Russian: [console.ru.md](console.ru.md).

## Start

```
claude plugin install asf-console@agentic-sdd-flow      # needs the core 0.14.0 or newer
asf-console install                                     # macOS: starts the service now and at every login
asf-console open                                        # opens the page
```

`asf-console` is in the plugin's `bin/`: Claude Code sessions have it on their `PATH`; for your own terminal link it
into a folder on yours. On Linux keep `asf-console run` alive yourself.

| Command | What it does |
|---|---|
| `asf-console run` | serves the page in this terminal until Ctrl-C |
| `asf-console install` | writes the launchd agent `com.agentic-sdd-flow.console` and starts it; again: restarts it |
| `asf-console uninstall` | stops the service; the settings stay |
| `asf-console open [--print]` | opens the page, or prints its address with the token |
| `asf-console hosts check` | asks every machine of `hosts.json` what keeps it from taking workers |
| `asf-console projects` | which machines each project may run on |
| `asf-console projects place PROJECT\|'*' MACHINE…\|all` | changes that for one project, or for all the others, and restarts the service |
| `asf-console projects clone PROJECT --host NAME` | clones a project onto a machine it may run on |
| `asf-console dispatch --as NAME --project P --key KEY --brief FILE [--host auto\|NAME] [--model M] [--base REF] [--reuse]` | launches a worker on one of the machines |
| `asf-console tell WORKER --as NAME [--now] TEXT` | writes to a worker on any machine; a finished one goes on |
| `asf-console stop WORKER --as NAME` | stops a worker on any machine |
| `asf-console collect WORKER` | fetches a worker's branch and report again |
| `asf-console team [--all]` | the machines and their workers |

The last five go through the running service and take `--json`. `WORKER` is the name `team` prints: a worker launched by
hand on another machine has the machine at its end, `acme-api-abc-7-claude.pc`.

The service keeps the `PATH` that `install` was called with, so call it where `claude` and `git` are found. Workers do
not depend on the service: they go on while it is stopped or restarted.

## The page

Workers that need you come first, then those at work, then those finished in the last 24 hours; "Show older" adds the
rest.

| State | Meaning |
|---|---|
| needs you | an open question, a permission request, or a worker that reported itself waiting or blocked and got no answer yet |
| starting, working | its process is alive |
| done | it ended and reported `done` |
| ended without a result | it ended without `done` |
| stopped, process is gone | stopped by somebody; or its process vanished, for example after a reboot |

- **Conversation.** The brief, the worker's messages and steps, and its hub messages, in order. A Claude worker's comes
  from Claude Code's own transcript; an Antigravity worker's from its run log; in a log written before core 0.13.0 the
  events have no times, so hub messages stand after the events of their run. The last 200 events load first. Tokens and passwords are shown as `***`.
- **Send.** A running worker reads the message at its next tool call; "Interrupt its current step" ends its turn. A
  finished worker resumes its conversation, and its orchestrator is told.
- **Allow, Deny.** Only Antigravity workers ask: Claude workers run in `auto` mode and ask in words.
- **Stop.** Ends the process. Commits, files and the conversation stay. Until the process has ended the worker takes no
  message; `asf-hub stop` again kills it.
- **Launch a worker.** Writes the brief to `<orchestration.dir>/<ticket>/brief.md` of the project (`brief-2.md` when
  there is one already) and launches the worker under the orchestrator name `owner`. The project needs an
  `orchestration` block in its `.claude/agentic-sdd-flow.json`, as for [`asf-hub dispatch`](orchestrate.md).

- **Notes.** What sessions left in the hubs of the connected machines ([Notes](orchestrate.md#notes)), with a search by
  words. A machine that did not answer is named.

Everything on the page is done as `owner`, so a worker takes it as the owner's word.

## Settings

`$ASF_CONSOLE_DIR` when set, else `~/.agentic-sdd-flow/console/`:

| File | What it holds |
|---|---|
| `hosts.json` | this machine's name, the port and the projects the page can launch workers in |
| `token` | the page's permanent token, readable by you only |
| `console.log` | the service's output |
| `console.db` | tickets, mail and branches of workers on other machines |
| `agent.db` | on another machine: the requests it has answered |

```json
{
  "home": "mac",
  "port": 8766,
  "hosts": {
    "mac": {
      "projects": { "acme-api": "~/src/acme-api" },
      "tools": ["claude", "antigravity"]
    }
  }
}
```

A machine's name is up to 16 lowercase letters, digits and `-`. `port` and `tools` may be left out. After a change run
`asf-console install` again.

## Other machines

Each machine has its own hub: a worker there goes on while the connection is down or this machine sleeps. The service
holds one ssh connection to each and speaks to the `asf-console` installed there; no port is opened.

```json
"pc": {
  "ssh": ["ssh", "-i", "~/.ssh/pc_key", "user@pc"],
  "shell": "MSYS_NO_PATHCONV=1 exec wsl.exe -d Ubuntu-24.04 -u user --",
  "projects": { "acme-api": "/home/user/src/acme-api" }
}
```

| Key | Meaning |
|---|---|
| `ssh` | the command that connects without a password prompt |
| `shell` | what the login shell runs under; for WSL as above, for Linux and macOS leave it out |
| `projects` | the clones there by project name |
| `roots` | folders there with clones, see below |
| `agent` | the command that starts the console there; without it the installed plugin is found |

On the machine: install the plugins, sign in to Claude, clone the projects and give them an `orchestration` block. Only
Claude workers run there: nobody would answer the permission requests of Antigravity. `asf-console hosts check` names
what is missing. A machine's name must not be that of a git remote of a project.

### Which project runs where

```json
"placement": { "*": ["mac"], "acme-api": ["mac", "pc"], "acme-web": ["pc"], "blog": "all" },
"hosts": {
  "mac": { "roots": ["~/src"] },
  "pc":  { "ssh": ["ssh", "user@pc"], "roots": ["~/src"] }
}
```

`placement` names the machines of a project; `*` stands for all the others, `"all"` for every machine. Without a rule a
project runs where `projects` lists it. `auto` picks among the machines of the project, and a launch on another one is
refused.

`roots` are folders with clones, looked through three levels deep. On this machine a project is called like its folder;
on another one the clone is found by the address of its `origin`, whatever its folder is called. A path in `projects`
wins over what is found. When a machine has no clone, `asf-console projects clone` makes one in the first of its `roots`
with the git access of that machine.

### What happens

- **Launch.** `auto` takes the machine with the most room, this one last. The worker starts from the commit of the clone
  here, which must be on `origin`, or from `--base`. Its brief gets a section about the other computer; `.env` files are
  not copied. A branch or folder of the ticket that is already there refuses the launch, unless `--reuse`.
- **Ticket.** This hub holds the ticket's lock while the worker runs there, also while the machine is unreachable. While
  it does not answer, "Free the ticket" on the page gives it up. The service keeps the lock: when it has been stopped
  for more than 2 hours, another session can take the ticket.
- **Mail.** Messages of the workers there come into this hub marked `[pc#123]`, with their state; messages to them go
  there. Nobody there can write as the owner or as a worker of this machine.
- **Branch.** On `done` the branch arrives as `refs/remotes/pc/<branch>` of the clone here and the report as
  `report-pc.md` beside the brief; nothing is pushed. The message says how many uncommitted files stay there. When it
  fails, the message says why and "Fetch the branch" tries again.
- **Lost connection.** The service tries again after 5 seconds, then less often, up to a minute. The page keeps the last
  known state and switches the actions off. An action cut off midway is repeated under the same number and done once.

## Access

The service listens on `127.0.0.1` only and refuses requests under another host name or from another site. The page's
files are open; everything else needs the token. `asf-console open` first checks that the program on
the port is this console, then passes the token after `#`, which browsers do not send; the page keeps it for its own address and takes it out of the address bar. To replace the token delete the file, run
`asf-console install`, then `asf-console open`.

A worker (`ASF_HUB_WORKER=1`) may not use `asf-console`. This guards against mistakes, not malice: a worker runs as the
same user and can read the hub's files.

## The other hub page

`asf-hub ui` stays: it shows one hub's feed, sessions and locks, and takes no installation.
