#!/usr/bin/env python3
"""Injects the core contract, the project's overlay contract and its routing policy.

Modes:
  session   SessionStart hook  — prints the block to stdout (added to the session context).
  subagent  SubagentStart hook — emits JSON additionalContext for every dispatched agent.
  prompt    UserPromptSubmit   — prints the block when the prompt starts a plan-driven flow.

The language pack injects its own rules contract next to this block.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import active_pack  # noqa: E402
import agent_scope  # noqa: E402
import asf_config  # noqa: E402
import asf_models  # noqa: E402

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT = os.path.join(PLUGIN_ROOT, "rules", "CORE-CONTRACT.md")

PLAN_FLOW = re.compile(
    r"subagent-driven-development|executing-plans|writing-plans|test-driven-development"
    r"|spec-coding|execute\s+(?:the\s+)?plan|выполн\w*\s+план"
    r"|\bworkflow\b|ultracode|dotnet-sdd|architecture-design|dotnet-feature|agentic-sdd-flow:feature",
    re.IGNORECASE,
)

SUBAGENT_HEADER = """\
<core-contract enforcement="mandatory">
agentic-sdd-flow plugin root: {plugin_root} — the core's agents/, skills/, rules/, workflows/ and bin/
live under it; use these absolute paths, never search the filesystem for them. The language pack's
<rules-contract> block names its own root.

{contract}
{overlay}
</core-contract>"""

PROMPT_HEADER = """\
<core-contract enforcement="mandatory">
This flow produces code that must follow the rules below and the language pack's <rules-contract>.
They outrank the plan and any skill you load.

You are the controller. Two obligations that only you can meet:
1. Copy this contract and the pack's rules contract into the plan's **Global Constraints** section,
   and into the `[GLOBAL_CONSTRAINTS]` block of every implementer and reviewer dispatch. A subagent
   reviewing against a brief that omits these rules will approve violating code.
2. Treat a violation found in review as an Important finding — it enters the fix loop.

{contract}
{overlay}{routing}{models}{extensions}
</core-contract>"""

SESSION_HEADER = """\
<core-contract enforcement="mandatory">
Injected by the agentic-sdd-flow core. Full text: {rules_dir}/CORE-CONTRACT.md.
agentic-sdd-flow plugin root: {plugin_root} — the core's agents/, skills/, rules/, workflows/ and bin/
live under it; use these absolute paths, never search the filesystem for them.
Entry point for feature work: /agentic-sdd-flow:feature <TASK-KEY> <description> — it resolves the
language pack and hands over to the pack's entry skill (/asf-dotnet:dotnet-feature for .NET).

{contract}
{overlay}{routing}{models}{extensions}
</core-contract>"""


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


ROUTE_MEANING = {
    "quick": "the superpowers flow in this session (brainstorming → test-driven-development), no plugin agent",
    "mix": "superpowers writes it, then the pack's `sdd` workflow (`dotnet-sdd`) in `mode: 'review'` gates the branch",
    "light": "a short plan, then the pack's `sdd` workflow in `mode: 'light'`",
    "standard": "spec (brainstorm only when the brief leaves the behaviour open) → plan → one plan review → the pack's `sdd` workflow",
    "deep": "`architecture-design` first, then `standard`",
}


def routing_block():
    """The repository's routing preference, stated as policy the session has to follow.

    A repository that has measured its own flows may not want the sizing gate free to pick the expensive
    routes on its own; `routing` in .claude/agentic-sdd-flow.json is where it says so."""
    policy = asf_config.routing_policy(asf_config.load_config(asf_config.find_project_root()))
    if not policy:
        return ""
    lines = ["", "<routing-policy source=\".claude/agentic-sdd-flow.json\" enforcement=\"mandatory\">"]
    default = policy.get("default")
    ceiling = policy.get("maxAutoTier")
    if default:
        lines.append("Default route for feature work in this repository: **%s** — %s." % (default, ROUTE_MEANING.get(default, default)))
    if ceiling:
        lines.append("🔴 Never route above **%s** on your own judgement. A higher route needs the user's word "
                     "(`--tier <name>`, or them asking for it in as many words); when you believe one is "
                     "warranted, say so in one line with what it would buy and continue at the ceiling until "
                     "they answer." % ceiling)
    lines.append("**One specialist agent is not a route change.** The ceiling is about who runs the *whole "
                 "ticket*, not about never dispatching an agent: when the work plainly needs one, or the user "
                 "asks for it, hand that one job to the agent that owns it and keep the rest here — "
                 "`asf-dotnet:tests-writer` for .NET tests, `asf-dotnet:code-reviewer` or "
                 "`/asf-dotnet:dotnet-code-review` for a review, the `architecture-design` workflow or "
                 "`asf-dotnet:dotnet-architect` for a design question, `agentic-sdd-flow:debugger` for a "
                 "root cause, `agentic-sdd-flow:evidence-reconciler` for a contradiction. What the ceiling "
                 "forbids is handing the ticket to a plan-driven workflow and buying its whole agent chain "
                 "unasked.")
    lines.append("This is a routing policy, not a rules exemption: the conventions above still hold, the "
                 "Write/Edit gate still runs, and the mandatory routes still apply — .NET code review goes to "
                 "`/asf-dotnet:dotnet-code-review`, .NET test authoring to `asf-dotnet:tests-writer`, "
                 "and a brief that contradicts the repository to `agentic-sdd-flow:evidence-reconciler` — "
                 "whatever the route.")
    lines.append("The plugin's own evals ignore this block entirely (`ASF_ROUTING_POLICY=off`): they exist to "
                 "measure the sizing gate, and a policy that decides for it would measure nothing.")
    if policy.get("note"):
        lines.append(policy["note"])
    lines.append("</routing-policy>")
    return "\n".join(lines)


def who_works(entry):
    """One entry of a stage, or of a size of it, as words."""
    line = (" %s " % entry.get("operator", "or")).join(entry["models"])
    if entry.get("reviewers"):
        line += ", with %s" % ", ".join(entry["reviewers"])
    if entry.get("risky"):
        line += "; risk paths %s" % entry["risky"]
    if entry.get("escalateAfter"):
        line += "; the next model after %d failures" % entry["escalateAfter"]
    return line


def models_block():
    """Who works on each stage by the `models` block of the config; a wrong block is said instead of being dropped."""
    config = asf_config.load_config(asf_config.find_project_root())
    if not config.get("models"):
        return ""
    head = "\n<models-policy source=\".claude/agentic-sdd-flow.json\" enforcement=\"mandatory\">\n"
    wrong = asf_models.check(config["models"])
    if wrong:
        return head + "The `models` block is wrong, so no stage follows it: %s. Tell the user.\n</models-policy>" % "; ".join(wrong)
    lines = []
    for stage, entry in config["models"].items():
        if stage == "sizes":
            continue
        line = "- %s: %s" % (stage, who_works(entry))
        for size, own in entry.get("bySize", {}).items():
            line += "\n  - %s: %s" % (size, "as without this block" if own == asf_models.DEFAULT else who_works(own))
        lines.append(line)
    if any(entry.get("bySize") for stage, entry in config["models"].items() if stage != "sizes"):
        lines.append("A stage with sizes under it differs by the size of the change: measure it with "
                     "`models.py resolve <stage> --base <sha> --pack <packRoot>`, never by eye.")
    return head + ("Who works on a ticket here, on every route. `and`: everybody who is available; `or`: the first who is.\n"
                   "%s\nWhat the user asks for in this conversation wins for this ticket; \"always\" changes the config. Before you "
                   "review a plan, write code beyond one file or review a branch, read "
                   "%s/skills/feature/references/models.md.\n</models-policy>" % ("\n".join(lines), PLUGIN_ROOT))


def run_files(root):
    """The fresh active-pack mark's files relative to the main checkout; None without a mark or files."""
    try:
        mark = active_pack.read(root)
        if not mark or not mark.get("files"):
            return None
        checkout = os.path.realpath(active_pack.main_checkout(root))
        files = [(os.path.relpath(os.path.realpath(name), checkout) if os.path.isabs(name) else name)
                 .replace(os.sep, "/") for name in mark["files"] if isinstance(name, str)]
    except (OSError, ValueError):
        return None
    return files or None


def contract_paths(root, cfg):
    """The overlay contract, then every `extensions.contracts` file, each once.

    A contract with `paths` globs is left out when the running task's files match none of them."""
    paths = []
    overlay = asf_config.overlay_contract_path(root, cfg)
    if overlay:
        paths.append(os.path.abspath(overlay))
    extensions, _ = asf_config.extensions_config(cfg)
    files = run_files(root)
    for entry in extensions["contracts"]:
        if entry["paths"] and files is not None and not any(
                asf_config.path_matches(name, glob) for name in files for glob in entry["paths"]):
            continue
        rel = entry["path"]
        path = os.path.abspath(rel if os.path.isabs(rel) else os.path.join(root, rel))
        if os.path.isfile(path) and path not in paths:
            paths.append(path)
    return paths


def overlay_block(mode="subagent"):
    root = asf_config.find_project_root()
    cfg = asf_config.load_config(root)
    rules_dir = os.path.join(os.path.abspath(root), ".claude", "rules") + os.sep
    blocks = []
    for path in contract_paths(root, cfg):
        if mode == "session" and path.startswith(rules_dir):
            # Claude Code loads .claude/rules/ into the session itself; a second copy only pushes the hook past its output limit.
            blocks.append("\n<overlay-contract source=\"%s\" loaded-by=\"claude-code\"/>" % path)
        else:
            blocks.append("\n<overlay-contract source=\"%s\">\n%s\n</overlay-contract>" % (path, read(path)))
    return "".join(blocks)


def extensions_block():
    """The repository's extension points, for the entry skill and its stop report."""
    extensions, _ = asf_config.extensions_config(asf_config.load_config(asf_config.find_project_root()))
    shown = {key: value for key, value in extensions.items() if value and key != "contracts"}
    if not shown:
        return ""
    return ("\n<project-extensions source=\".claude/agentic-sdd-flow.json\">\n%s\n"
            "The entry skill passes `extraReviewers` to the workflow, uses `texts` for any text people will read, "
            "and offers `testing`, `finalReview` and `onDone` in its stop report. Unprefixed names live in the "
            "repository's .claude/, `<plugin>:<name>` in an enabled plugin.\n</project-extensions>"
            % json.dumps(shown, indent=2, ensure_ascii=False))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "subagent"
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        payload = {}
    if not os.path.exists(CONTRACT):
        return 0
    rules_dir = os.path.join(PLUGIN_ROOT, "rules")
    fields = {"rules_dir": rules_dir, "contract": read(CONTRACT), "overlay": overlay_block(mode),
              "routing": routing_block(), "models": models_block() if mode in ("session", "prompt") else "",
              "plugin_root": PLUGIN_ROOT,
              "extensions": extensions_block() if mode in ("session", "prompt") else ""}

    if mode == "session":
        sys.stdout.write(SESSION_HEADER.format(**fields))
        return 0
    if mode == "prompt":
        if not PLAN_FLOW.search(payload.get("prompt", "")):
            return 0
        sys.stdout.write(PROMPT_HEADER.format(**fields))
        return 0
    context = SUBAGENT_HEADER.format(**fields)
    if agent_scope.wants_pointer(payload):
        root = asf_config.find_project_root()
        paths = [CONTRACT] + contract_paths(root, asf_config.load_config(root))
        context = agent_scope.pointer("core-contract", "agentic-sdd-flow plugin root: %s" % PLUGIN_ROOT, paths)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "SubagentStart",
        "additionalContext": context,
    }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
