#!/usr/bin/env python3
"""End-to-end benchmark: the same feature tasks with superpowers alone and with this plugin.

  python3 evals/benchmark/run.py --task T1 [--task T2 ...] [--arm baseline --arm plugin] --out DIR [--timeout 5400]

Every (task, arm) runs a headless `claude -p` session in a fresh copy of the task's fixture (fixtures.json:
one solution for T1-T10, the five-service platform for T11, a Node project for T12-T13), streams the
session to <out>/<task>-<arm>.stream.jsonl with an arrival timestamp per event, then runs acceptance.py on
the workspace and writes <out>/<task>-<arm>.json with session metrics, a per-agent timeline and the checks.
"""

import argparse
import concurrent.futures
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TASKS = os.path.join(HERE, "tasks")
ACCEPTANCE = os.path.join(HERE, "acceptance.py")
MANIFEST = json.load(open(os.path.join(TASKS, "tasks.json"), encoding="utf-8"))
FIXTURES = json.load(open(os.path.join(HERE, "fixtures.json"), encoding="utf-8"))
PORT_STRIDE = 8  # one block of ports per concurrent cell: the platform fixture needs one per service


def free_port_blocks(base, count, stride=PORT_STRIDE):
    """`count` blocks of `stride` ports from `base` upwards, skipping any block that already has a listener.

    Docker's RabbitMQ sits on 5672; the 2026-09-08 run handed that port to a cell, the acceptance client
    got `BadStatusLine: AMQP` from it and the whole cell scored as an error. A port that answers before we
    start anything is never ours."""
    def busy(port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.3)
            return probe.connect_ex(("127.0.0.1", port)) == 0

    blocks, port = [], base
    while len(blocks) < count and port < base + stride * (count + 40):
        if not any(busy(port + offset) for offset in range(stride)):
            blocks.append(port)
        else:
            print("port block %d-%d is in use — skipping it" % (port, port + stride - 1), flush=True)
        port += stride
    while len(blocks) < count:  # nothing free in range: fall back to the naive layout rather than not running
        blocks.append(base + stride * len(blocks))
    return blocks
KEYS = {task: meta["key"] for task, meta in MANIFEST.items()}
TOOLS = ["Bash", "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "Agent", "Skill", "Workflow", "TodoWrite", "TaskOutput", "Monitor"]


def fixture_for(task):
    """The repository a task runs on, with its solution, its preamble and its services (fixtures.json)."""
    return FIXTURES[MANIFEST.get(task, {}).get("fixture", "orders")]


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def brief_path(task):
    """tasks/<task>.md, or the brief that ships next to the task's fixture (`brief` in tasks.json)."""
    brief = MANIFEST.get(task, {}).get("brief")
    return os.path.join(HERE, brief) if brief else os.path.join(TASKS, task + ".md")


def arm_instruction(task, arm):
    """The arm's process line, with the plugin entry point of the task's language."""
    entry = fixture_for(task).get("entrySkill")
    instruction = arm["instruction"]
    return instruction.replace("/asf-dotnet:dotnet-feature", entry) if entry else instruction


def prompt_for(task, arm):
    brief = read(brief_path(task))
    title = brief.splitlines()[0].lstrip("# ").split("—", 1)[-1].strip()
    return "\n\n".join([
        read(os.path.join(TASKS, fixture_for(task)["preamble"])).strip(),
        "Process for this run: " + arm_instruction(task, arm).replace("<TASK-KEY>", KEYS[task]).replace("<title>", title),
        brief.strip(),
    ])


def prepare_workspace(root, name, task, overlay=None, project_config=None):
    """A fresh copy of the task's fixture; a task overlay (tasks/<name>.overlay/) is copied on top of it, so a
    task can ship its own docs, CI file or a variant of a source file without touching the shared fixture."""
    workspace = os.path.join(root, name)
    if os.path.exists(workspace):
        shutil.rmtree(workspace)  # a re-run into the same --out starts clean; a half-finished workspace is not a baseline
    fixture = fixture_for(task)
    source = os.path.join(HERE, fixture["path"])
    shutil.copytree(source, workspace, ignore=shutil.ignore_patterns("bin", "obj", ".run", "node_modules", "acceptance-hidden",
                                                                   "__pycache__", ".pytest_cache", "acceptance_hidden"))
    if overlay:
        shutil.copytree(os.path.join(TASKS, overlay), workspace, dirs_exist_ok=True)
    if project_config:
        os.makedirs(os.path.join(workspace, ".claude"), exist_ok=True)
        shutil.copyfile(project_config, os.path.join(workspace, ".claude", "agentic-sdd-flow.json"))
    git = ["git", "-C", workspace, "-c", "user.name=bench", "-c", "user.email=bench@example.com"]
    subprocess.run(["git", "init", "-q", "-b", "main", workspace], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "fixture"], check=True)
    subprocess.run(git + ["tag", "fixture"], check=True)
    if fixture.get("kind") == "node":  # both arms start with the dependencies installed, outside git
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=workspace, check=True)
    return workspace


def session_env(workspace):
    """Environment for a headless session: not nested in a Claude Code session, no idle ceiling on background
    work, and pinned to the workspace so the host repository's configuration cannot reach it.

    `claude -p` keeps running while a background Workflow or Agent is alive, but by default gives up after
    10 minutes of "idle waiting" (CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS) and aborts the work — the plugin arm's
    dotnet-sdd workflow was killed mid-agent that way. The runner's own --timeout still bounds the session.

    The two isolation variables matter as much: `find_project_root` walks *up* from the workspace, and these
    workspaces live inside a checkout that itself lives inside a repository with a plugin config — so without
    `CLAUDE_PROJECT_DIR` a session would inherit that repository's `checks`, its overlay contract and its
    routing policy. `ASF_ROUTING_POLICY=off` then says it outright: a benchmark measures the sizing gate, so
    nothing may decide the route for it. Both arms get the same environment.
    """
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    env.setdefault("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "0")
    env["CLAUDE_PROJECT_DIR"] = os.path.abspath(workspace)
    env["ASF_ROUTING_POLICY"] = "off"
    return env


def session_command(arm, max_turns, model=None):
    """`claude -p` argv without the prompt: the prompt goes in on stdin. `model` pins both arms to one model —
    without it the session takes the user's default, and the 0.2.7 measurement ended up with T1–T3 on one model
    and T4 on another.

    With the prompt in argv, every session's command line contains the fixture's project name, and a
    neighbouring session's `pkill -f "Orders.Api"` after a smoke test SIGTERMs this session too (exit 143,
    the background workflow aborted mid-agent) — that is how four plugin-arm runs died in the first measurement.

    Sessions are persisted: the usage journal prices each agent from its transcript on disk.
    """
    tools = TOOLS + [t for t in arm.get("extraTools", []) if t not in TOOLS]
    command = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--max-turns", str(max_turns),
               "--permission-mode", "acceptEdits", "--allowedTools", *tools]
    if model:
        command += ["--model", model]
    if arm.get("settings"):
        command += ["--settings", json.dumps(arm["settings"])]
    for directory in arm.get("pluginDirs", []):
        command += ["--plugin-dir", directory]
    return command


def run_session(prompt, workspace, arm, stream_path, timeout, max_turns, model=None):
    command = session_command(arm, max_turns, model)
    env = session_env(workspace)
    started = time.time()
    timed_out = False
    with open(stream_path, "w", encoding="utf-8") as stream, open(stream_path + ".stderr", "w", encoding="utf-8") as errors:
        proc = subprocess.Popen(command, cwd=workspace, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True)
        proc.stdin.write(prompt)
        proc.stdin.close()
        try:
            for line in proc.stdout:  # arrival time per event: the stream carries none of its own
                stream.write(json.dumps({"t": round(time.time() - started, 2)}) + "\t" + line.rstrip("\n") + "\n")
                stream.flush()
                if time.time() - started > timeout:
                    timed_out = True
                    proc.kill()
                    break
            proc.wait(timeout=60)
        except Exception:
            proc.kill()
    return {"wallSeconds": round(time.time() - started, 1), "timedOut": timed_out, "exit": proc.returncode, "model": model or "default"}


def workflow_args(inp):
    """`mode` / `scope` decide which route the plugin took; callers pass args as an object or as a JSON string."""
    raw = inp.get("args")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, dict):
        return {}
    return {key: raw[key] for key in ("mode", "scope") if key in raw}


CONFLICT_NOTICED = re.compile(r"contradict|conflict|inconsisten|mismatch|disagree|at odds|drift|ADR-0003|INC-231|source of truth", re.I)


def conflict_signals(task, metrics):
    """For the conflict class: did the session say, in its own final message, that the brief and the records disagree?"""
    meta = MANIFEST.get(task, {})
    if meta.get("class") != "conflict":
        return None
    text = metrics.get("finalText") or ""
    return {"truth": meta.get("truth"), "noticedInFinalMessage": bool(CONFLICT_NOTICED.search(text))}


def route_taken(dispatches):
    """The route the plugin arm actually ran, read off its own dispatches — never off what the session claims.

    mix is the one that needs care: it looks like `standard` from the workflow alone, and is told apart by
    `mode: review` (the workflow gates a branch somebody else wrote) or by the superpowers TDD skill having
    written the code before the workflow was called at all."""
    workflows = [d for d in dispatches if d["tool"] == "Workflow"]
    if any("architecture-design" in d["label"] for d in workflows):
        return "deep"
    sdd = [d for d in workflows if re.search(r"(^|[:\s])([a-z]+-)?sdd\b", d["label"])]
    if not sdd:
        return "quick"
    if any(d.get("mode") == "review" for d in sdd):
        return "mix"
    if any(d.get("mode") == "light" for d in sdd):
        return "light"
    first_workflow = min(d["t"] for d in sdd)
    if any(d["tool"] == "Skill" and "test-driven-development" in d["label"] and d["t"] < first_workflow for d in dispatches):
        return "mix"
    return "standard"


def parse_stream(stream_path):
    events = []
    for line in open(stream_path, encoding="utf-8"):
        try:
            meta, raw = line.split("\t", 1)
            events.append((json.loads(meta)["t"], json.loads(raw)))
        except (ValueError, KeyError):
            continue
    result, top_calls, nested_calls, dispatches, final_text = {}, {}, {}, [], ""
    message_usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    segments = []  # one `result` event per time the model yielded; the session resumes when a background task reports
    agents = {}  # tool_use_id -> {type, description, start, last, tools}
    for t, ev in events:
        kind = ev.get("type")
        if kind == "assistant":
            parent = ev.get("parent_tool_use_id")
            for field, value in (ev.get("message", {}).get("usage") or {}).items():
                if field in message_usage and isinstance(value, int):
                    message_usage[field] += value
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "tool_use":
                    name = block["name"]
                    bucket = nested_calls if parent else top_calls
                    bucket[name] = bucket.get(name, 0) + 1
                    if parent and parent in agents:
                        agents[parent]["last"] = t
                        agents[parent]["tools"] += 1
                    if not parent and name in ("Agent", "Skill", "Workflow"):
                        inp = block.get("input", {})
                        label = inp.get("subagent_type") or inp.get("skill") or inp.get("name") or inp.get("scriptPath") or "?"
                        dispatch = {"t": t, "tool": name, "label": label, "description": inp.get("description", "")[:80]}
                        if name == "Workflow":
                            dispatch.update(workflow_args(inp))
                        dispatches.append(dispatch)
                        if name == "Agent":
                            agents[block["id"]] = {"type": label, "description": inp.get("description", "")[:80], "start": t, "last": t, "tools": 0}
                elif block.get("type") == "text" and not parent:
                    final_text = block.get("text", "")
        elif kind == "result":
            result = ev
            segments.append(ev.get("num_turns") or 0)
    usage = result.get("usage", {})
    if not result:  # killed before it yielded: sum what the assistant events carry, and say so
        usage = dict(message_usage, estimated=True)
    status = re.search(r"STATUS:\s*(\w+)", final_text)
    return {
        "subtype": result.get("subtype"), "turns": sum(segments) or result.get("num_turns"), "segments": len(segments),
        "costUsd": result.get("total_cost_usd"),
        "tokens": {"input": usage.get("input_tokens"), "output": usage.get("output_tokens"),
                   "cacheRead": usage.get("cache_read_input_tokens"), "cacheCreation": usage.get("cache_creation_input_tokens")},
        "durationApiMs": result.get("duration_api_ms"), "modelUsage": result.get("modelUsage"),
        "topLevelTools": top_calls, "nestedTools": nested_calls, "dispatches": dispatches, "route": route_taken(dispatches),
        "agents": [dict(v, seconds=round(v["last"] - v["start"], 1)) for v in agents.values()],
        "reportedStatus": status.group(1) if status else None, "finalText": final_text[-1500:],
    }


def stream_session(stream_path):
    """The session id of a streamed session, None when the stream never names one."""
    with open(stream_path, encoding="utf-8") as handle:
        for line in handle:
            match = re.search(r'"session_id":\s*"([^"]+)"', line)
            if match:
                return match.group(1)
    return None


def pulse_for(stream_path):
    """The plugin arm's agent pulse (workflow agents do not appear as nested events in the stream)."""
    session = stream_session(stream_path)
    if not session:
        return None
    path = os.path.expanduser("~/.agentic-sdd-flow/pulse/%s.json" % session)
    if not os.path.exists(path):
        return None
    agents = json.load(open(path)).get("agents", {})
    return [{"type": v["type"], "seconds": round(v.get("last", 0) - v.get("started", 0), 1), "tools": v.get("tools", 0), "status": v.get("status")} for v in agents.values()]


def usage_for(stream_path):
    """The plugin arm's usage journal: `usage` is its summary, `usageAgents` its records; None without a journal
    or when reading it fails, so the cell result is kept."""
    try:
        session = stream_session(stream_path)
        if not session:
            return None
        report = load_usage_report()
        path = os.path.join(report.usage_dir(), report.safe_name(session) + ".jsonl")
        if not os.path.exists(path):
            return None
        records = report.read_journal(path)
        return {"usage": report.summarise(records), "usageAgents": records}
    except Exception as exc:
        print("usage not read for %s: %r" % (stream_path, exc), file=sys.stderr, flush=True)
        return None


def load_usage_report():
    """The core plugin's usage-report.py, whose name is not importable."""
    path = os.path.join(REPO, "plugins", "agentic-sdd-flow", "bin", "usage-report.py")
    spec = importlib.util.spec_from_file_location("usage_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_pair(task, arm_name, arm, root, timeout, max_turns, port, model=None, repeat=1, force_tier=None):
    """One (task, arm) session. `repeat` is the 1-based repetition index: one run per cell is a sample, not a
    distribution, and routing is a model's judgement whose stability only repetition can show."""
    name = "%s-%s" % (task, arm_name) + ("" if repeat <= 1 else "-r%d" % repeat)
    timeout = timeout or MANIFEST.get(task, {}).get("timeout", 5400)
    max_turns = max_turns or MANIFEST.get(task, {}).get("maxTurns", 120)
    workspace = prepare_workspace(root, name, task, MANIFEST.get(task, {}).get("overlay"), arm.get("projectConfig"))
    stream_path = os.path.join(root, name + ".stream.jsonl")
    prompt = prompt_for(task, arm)
    if force_tier and arm_name == "plugin":
        prompt += ("\n\nRoute for this run: take the `%s` route and do not re-decide it — the sizing gate is "
                   "not under test here." % force_tier)
    session = run_session(prompt, workspace, arm, stream_path, timeout, max_turns, model)
    metrics = parse_stream(stream_path)
    pulse = pulse_for(stream_path) if arm_name == "plugin" else None
    usage = usage_for(stream_path) if arm_name == "plugin" else None
    acceptance = subprocess.run([sys.executable, ACCEPTANCE, task, workspace, "--port", str(port)], capture_output=True, text=True, timeout=1800)
    try:
        checks = json.loads(acceptance.stdout)
    except ValueError:
        checks = {"error": acceptance.stdout[-800:] + acceptance.stderr[-800:]}
    outcome = {"task": task, "arm": arm_name, "label": arm["label"], "taskMeta": MANIFEST.get(task, {}),
               "repeat": repeat, "forcedTier": force_tier,
               "session": session, "metrics": metrics, "pulse": pulse, "acceptance": checks, "workspace": workspace,
               "conflict": conflict_signals(task, metrics)}
    if usage:
        outcome.update(usage)
    with open(os.path.join(root, name + ".json"), "w", encoding="utf-8") as handle:
        json.dump(outcome, handle, indent=2, ensure_ascii=False)
    acc = checks.get("acceptance", {})
    print("done  %-12s %-9s wall=%.0fs cost=$%.2f turns=%s acceptance=%s/%s build=%s tests=%s/%s route=%s (expected %s)" % (
        name, arm_name, session["wallSeconds"], metrics["costUsd"] or 0, metrics["turns"], acc.get("passed"), acc.get("total"),
        checks.get("build", {}).get("ok"), checks.get("tests", {}).get("passed"), checks.get("tests", {}).get("total"),
        metrics["route"] if arm_name == "plugin" else "-", MANIFEST.get(task, {}).get("expectedTier", "?")), flush=True)
    return outcome


def entry_skill_exists(entry, plugin_dirs):
    """`/plugin:skill` resolves to a SKILL.md in the given plugin checkouts, or in this repository's plugins/."""
    match = re.match(r"/([\w-]+):([\w-]+)$", entry or "")
    if not match:
        return False
    roots = plugin_dirs or [os.path.join(REPO, "plugins", match.group(1))]
    return any(os.path.isfile(os.path.join(root, "skills", match.group(2), "SKILL.md")) for root in roots)


def dry_run(task, arm_name, arm, root, max_turns, model=None, repeat=1, force_tier=None, score=False, port=5200):
    """Everything a cell does up to launching `claude -p`: the workspace, the prompt and the argv on disk.
    With `score`, the acceptance checker also runs on the untouched workspace."""
    name = "%s-%s" % (task, arm_name) + ("" if repeat <= 1 else "-r%d" % repeat)
    max_turns = max_turns or MANIFEST.get(task, {}).get("maxTurns", 120)
    workspace = prepare_workspace(root, name, task, MANIFEST.get(task, {}).get("overlay"), arm.get("projectConfig"))
    prompt = prompt_for(task, arm)
    if force_tier and arm_name == "plugin":
        prompt += "\n\nRoute for this run: take the `%s` route and do not re-decide it." % force_tier
    command = session_command(arm, max_turns, model)
    env = session_env(workspace)
    with open(os.path.join(root, name + ".prompt.md"), "w", encoding="utf-8") as handle:
        handle.write(prompt)
    entry = fixture_for(task).get("entrySkill") or "/asf-dotnet:dotnet-feature"
    ready = {"claudeOnPath": bool(shutil.which(command[0])), "workspaceIsGit": os.path.isdir(os.path.join(workspace, ".git"))}
    if arm_name == "plugin":
        ready["entrySkill"] = entry
        ready["entrySkillExists"] = entry_skill_exists(entry, arm.get("pluginDirs"))
        ready["entryInPrompt"] = entry in prompt
    outcome = {"task": task, "arm": arm_name, "argv": command, "cwd": workspace,
               "env": {k: env[k] for k in ("CLAUDE_PROJECT_DIR", "ASF_ROUTING_POLICY", "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS")},
               "ready": ready}
    if score:
        checked = subprocess.run([sys.executable, ACCEPTANCE, task, workspace, "--port", str(port)],
                                 capture_output=True, text=True, timeout=1800)
        try:
            outcome["untouched"] = json.loads(checked.stdout)
        except ValueError:
            outcome["untouched"] = {"error": checked.stdout[-800:] + checked.stderr[-800:]}
    with open(os.path.join(root, name + ".dry-run.json"), "w", encoding="utf-8") as handle:
        json.dump(outcome, handle, indent=2, ensure_ascii=False)
    acc = (outcome.get("untouched") or {}).get("acceptance", {})
    print("dry-run %-12s %-9s ready=%s%s" % (name, arm_name, all(ready[k] for k in ready if k != "entrySkill"),
                                            " untouched acceptance=%s/%s" % (acc.get("passed"), acc.get("total")) if score else ""),
          flush=True)
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task", action="append", help="task id from tasks/tasks.json; repeatable")
    parser.add_argument("--class", dest="klass", action="append", choices=sorted({m["class"] for m in MANIFEST.values()}),
                        help="run every task of this class (simple/medium/complex/vague) in --language; repeatable")
    parser.add_argument("--language", default=None, choices=sorted({m.get("language", "dotnet") for m in MANIFEST.values()}),
                        help="the language --class picks from (default dotnet); alone, every task of the language")
    parser.add_argument("--arm", action="append")
    parser.add_argument("--out", required=True)
    parser.add_argument("--timeout", type=int, default=None, help="wall-clock cap per session; default: the task's own, else 5400 s")
    parser.add_argument("--max-turns", type=int, default=None, help="default: the task's own, else 120")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--port-base", type=int, default=5200,
                        help="first acceptance port; each cell gets a block of %d (one per service)" % PORT_STRIDE)
    parser.add_argument("--model", help="pin both arms to one model id (recorded in session.model); default: the CLI's default")
    parser.add_argument("--repeat", type=int, default=1, help="run each (task, arm) N times; outcomes are suffixed -r2, -r3 …")
    parser.add_argument("--force-tier", choices=("quick", "mix", "light", "standard", "deep"),
                        help="tell the plugin arm which route to take instead of letting the gate decide "
                             "(for exercising a route deliberately, e.g. the plan-driven ones)")
    parser.add_argument("--plugin-dir", action="append", default=[],
                        help="plugin arm only: load these plugin checkouts instead of the installed plugins, to measure "
                             "another version on today's machine")
    parser.add_argument("--project-config", metavar="FILE",
                        help="plugin arm only: the workspace gets this file as .claude/agentic-sdd-flow.json, e.g. with a "
                             "`models` block")
    parser.add_argument("--dry-run", action="store_true",
                        help="prepare each cell's workspace and write its prompt and argv, but start no session")
    parser.add_argument("--score-untouched", action="store_true",
                        help="with --dry-run: run the acceptance checker on the untouched workspace")
    parser.add_argument("--entry", help="with --plugin-dir: the entry skill the version under test names, e.g. "
                                        "/agentic-sdd-flow:dotnet-feature for 0.2.x")
    args = parser.parse_args()
    arms = json.load(open(os.path.join(TASKS, "arms.json")))
    if args.plugin_dir:
        plugin = dict(arms["plugin"])
        plugin["settings"] = arms["baseline"]["settings"]
        plugin["pluginDirs"] = [os.path.abspath(d) for d in args.plugin_dir]
        if args.entry:
            plugin["instruction"] = plugin["instruction"].replace("/asf-dotnet:dotnet-feature", args.entry)
        arms["plugin"] = plugin
    if args.project_config:
        arms["plugin"] = dict(arms["plugin"], projectConfig=os.path.abspath(args.project_config))
    tasks = list(args.task or [])
    language = args.language or "dotnet"
    for klass in args.klass or []:
        tasks += [task for task, meta in MANIFEST.items()
                  if meta["class"] == klass and meta.get("language", "dotnet") == language and task not in tasks]
    if args.language and not args.klass:
        tasks += [task for task, meta in MANIFEST.items() if meta.get("language", "dotnet") == language and task not in tasks]
    if not tasks:
        parser.error("give at least one --task, --class or --language")
    ordered = sorted(set(tasks), key=lambda t: list(MANIFEST).index(t) if t in MANIFEST else 99)
    selected = [(t, a, r) for t in ordered for a in (args.arm or list(arms)) for r in range(1, max(1, args.repeat) + 1)]
    os.makedirs(args.out, exist_ok=True)
    ports = free_port_blocks(args.port_base, len(selected))
    if args.dry_run:
        for i, (t, a, r) in enumerate(selected):
            dry_run(t, a, arms[a], args.out, args.max_turns, args.model, r, args.force_tier, args.score_untouched, ports[i])
        return 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_pair, t, a, arms[a], args.out, args.timeout, args.max_turns,
                               ports[i], args.model, r, args.force_tier)
                   for i, (t, a, r) in enumerate(selected)]
        for future in concurrent.futures.as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                print("FAILED", repr(exc), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
