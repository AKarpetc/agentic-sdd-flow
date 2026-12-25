"""The Antigravity worker gate: which tool calls agy must ask the owner about before running them."""
from __future__ import annotations

import re

OWN_SERVERS = ("asf-hub", "agentic-sdd-flow_asf-hub")  # agy names a plugin's server <plugin>_<server>


VALUE = r"""(?:"[^"]*"|'[^']*'|\S+)"""


def _command(tool: str, value_options: str, verbs: str) -> str:
    """`tool`, any options before the subcommand (those in `value_options` take a value), then `verbs`."""
    options = rf"(?:{value_options})(?:\s+{VALUE}|\S+)|" if value_options else ""
    return rf"\b{tool}\b(?:\s+(?:{options}--?[\w-]+(?:=\S+)?))*\s+{verbs}"


KUBE_OPTIONS = r"-n|--namespace|--context|--kube-context|--kubeconfig"
GIT_OPTIONS = r"-C|-c|--git-dir|--work-tree|--namespace"
PACKAGE_OPTIONS = r"--prefix|-C|--cwd|--dir|--directory|--manifest-path|--project|--config"
DEFAULT_ASK = {
    "commands": [
        _command("git", GIT_OPTIONS, r"push\b"),
        _command("git", GIT_OPTIONS, r"merge(?![-\w])"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"(?:pr|mr)\s+(?:create|merge)\b"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"(?:pr|mr|issue)\s+(?:comment|note|review|close|reopen|edit)\b"),
        _command(r"(?:helm|werf)", KUBE_OPTIONS, r"(?:upgrade|install|converge|deploy)\b"),
        _command("kubectl", KUBE_OPTIONS, r"(?:apply|delete|rollout|scale|patch)\b"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"release\s+(?:create|upload|edit|delete)\b"),
        _command(r"(?:gh|glab)", r"-R|--repo", r"api\b(?=[^|;&\n]*\s(?:(?:-X|--method)[\s=]*(?:POST|PUT|PATCH|DELETE)\b"
                 r"|(?:-f|-F|--field|--raw-field|--input)(?:[\s=]|(?<=-[fF])\S)))"),
        _command(r"(?:npm|pnpm|yarn|cargo|twine|poetry|gem|uv)", PACKAGE_OPTIONS, r"publish\b"),
        r"\btwine\s+upload\b",
        r"\b(?:docker|podman|buildah)\s+(?:image\s+)?push\b",
        _command("dotnet", r"-v|--verbosity", r"nuget\s+push\b"),
        r"\basf-hub(?:\.py)?[ \t]+(?:--?[\w-]+(?:=\S+)?[ \t]+)*(?:permit|stop|tell)\b",
    ],
    "tools": [
        r"\b(create|merge|update|edit|delete|remove|comment|post|send|reply|publish|deploy|approve|transition"
        r"|assign|upload|trigger|play|retry|cancel)\b",
    ],
}


READ_VERBS = ("get", "list", "search", "read", "fetch", "find", "show", "describe", "query", "view", "count")


JOINERS_RE = re.compile(r"\b(?:and|then|or)\b")


def is_write_tool(words: str, patterns: list[str]) -> bool:
    """A tool with a part, split at and/then/or, that matches a write pattern and does not start with a read verb.

    get_merge_request reads; get_and_delete_branch writes, and so does list_x_and_post_y: a doubt asks the owner."""
    for part in JOINERS_RE.split(words):
        first = part.split()[0] if part.split() else ""
        if first not in READ_VERBS and _search(patterns, part) is not None:
            return True
    return False


def tool_words(name: str) -> str:
    """An MCP tool name as lower-case words: postMessage, post_message and post-message are all "post message"."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return " ".join(re.split(r"[^A-Za-z0-9]+", spaced)).lower().strip()


def merge_ask(ask: dict | None) -> dict:
    """The configured patterns; a key left out, or with a pattern that does not compile, keeps the defaults."""
    ask = ask if isinstance(ask, dict) else {}
    out = {}
    for key, default in DEFAULT_ASK.items():
        given = [str(p) for p in ask[key]] if isinstance(ask.get(key), list) else None
        out[key] = given if given is not None and all(_compiles(p) for p in given) else list(default)
    return out


def _compiles(pattern: str) -> bool:
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _search(patterns: list[str], text: str) -> re.Match | None:
    for pattern in patterns:
        found = re.search(pattern, text, re.IGNORECASE)
        if found:
            return found
    return None


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _path_like(call: dict, args: dict) -> list[str]:
    """The command line, and every single-line argument of other tools: paths, not the text a file is given."""
    if call.get("name") == "run_command":
        return [str(args.get("CommandLine") or "")]
    return [s for s in _strings(args) if "\n" not in s and len(s) < 1024]


VARIABLES = ("ASF_HUB_DIR", "ASF_MEMORY_DIR")


def _spellings(paths: list[str], home: str) -> list[str]:
    """Each path as written absolute and, under the home folder, as ~/… and $HOME/…; the hub's own variables too."""
    out = [f"{sign}{name}{end}" for name in VARIABLES for sign, end in (("$", ""), ("${", "}"))]
    for path in paths:
        path = path.rstrip("/")
        out.append(path)
        if home and path.startswith(home.rstrip("/") + "/"):
            rest = path[len(home.rstrip("/")):]
            out += ["~" + rest, "$HOME" + rest, "${HOME}" + rest]
    return out


def decision(payload: dict, ask: dict, protected: list[str] | None = None, home: str = "") -> dict | None:
    """`force_ask` with a reason for a call other people would see or one that touches the hub's own files
    (`protected`: the hub, memory and gate folders); None leaves agy's own decision."""
    call = payload.get("toolCall") if isinstance(payload, dict) else None
    if not isinstance(call, dict):
        return None
    args = call.get("args")
    if not isinstance(args, dict):
        args = {}
    if protected and not (call.get("name") == "call_mcp_tool" and args.get("ServerName") in OWN_SERVERS):
        text = "\n".join(_path_like(call, args))
        hit = next((p for p in _spellings(protected, home)
                    if p and re.search(re.escape(p) + r"(?=$|[/\s'\"`;)|&>])", text, re.M)), None)
        if hit:
            return {"decision": "force_ask", "reason": f"{call.get('name')} touches {hit}: needs the owner's yes"}
    if call.get("name") == "run_command":
        found = _search(ask["commands"], str(args.get("CommandLine") or ""))
        what = found.group(0) if found else ""
    elif call.get("name") == "call_mcp_tool" and args.get("ServerName") not in OWN_SERVERS:
        target = f"{args.get('ServerName') or '?'} {args.get('ToolName') or '?'}"
        words = tool_words(str(args.get("ToolName") or ""))
        found = _search(ask["tools"], words) if is_write_tool(words, ask["tools"]) else None
        what = target
    else:
        return None
    if not found:
        return None
    return {"decision": "force_ask", "reason": f"{what}: needs the owner's yes"}
