# Worker console

`asf-console` is a local web page over the session hub: every worker the hub launched on this machine, what it is
doing, its whole conversation, and the owner's actions on it. Russian: [console.ru.md](console.ru.md).

## Start

```
claude plugin install asf-console@agentic-sdd-flow      # needs the core 0.13.0 or newer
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

Everything on the page is done as `owner`, so a worker takes it as the owner's word.

## Settings

`$ASF_CONSOLE_DIR` when set, else `~/.agentic-sdd-flow/console/`:

| File | What it holds |
|---|---|
| `hosts.json` | this machine's name, the port and the projects the page can launch workers in |
| `token` | the page's permanent token, readable by you only |
| `console.log` | the service's output |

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

## Access

The service listens on `127.0.0.1` only and refuses requests under another host name or from another site. The page's
files are open; everything else needs the token. `asf-console open` first checks that the program on
the port is this console, then passes the token after `#`, which browsers do not send; the page keeps it for its own address and takes it out of the address bar. To replace the token delete the file, run
`asf-console install`, then `asf-console open`.

A worker (`ASF_HUB_WORKER=1`) may not use `asf-console`. This guards against mistakes, not malice: a worker runs as the
same user and can read the hub's files.

## The other hub page

`asf-hub ui` stays: it shows one hub's feed, sessions and locks, and takes no installation.
