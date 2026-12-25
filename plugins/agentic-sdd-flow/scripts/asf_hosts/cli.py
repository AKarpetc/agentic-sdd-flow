"""asf-hosts: keep other agent hosts' customizations in step with the project's `.claude/` sources."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import asf_config

from . import antigravity

CORE_ROOT = Path(__file__).resolve().parents[2]


def _root(args: argparse.Namespace) -> Path:
    return Path(asf_config.root_above(args.project_dir) if args.project_dir else asf_config.find_project_root())


def _plan(args: argparse.Namespace) -> antigravity.Plan:
    core = Path(args.core_root) if args.core_root else CORE_ROOT
    if args.global_:
        return antigravity.plan_global(core)
    root = _root(args)
    return antigravity.plan(root, Path(args.core_root) if args.core_root else CORE_ROOT)


def _report(plan: antigravity.Plan) -> None:
    for line in plan.errors:
        print(f"error: {line}", file=sys.stderr)
    for line in plan.warnings:
        print(f"warning: {line}", file=sys.stderr)


def _sync(args: argparse.Namespace) -> int:
    if args.fix and not args.global_:
        root = _root(args)
        for path in antigravity.fix_rules(root):
            print(f"fixed: {antigravity.shown_path(path, root)} now has trigger: always_on")
    plan = _plan(args)
    if plan.manifest is None:
        print("antigravity: not configured (hosts.antigravity in .claude/agentic-sdd-flow.json, or ~/.agentic-sdd-flow/antigravity.json for --global)")
        return 0
    _report(plan)
    if plan.errors:
        return 1
    written, removed, conflicts = antigravity.apply(plan)
    for line in conflicts:
        print(f"conflict: {line}", file=sys.stderr)
    if conflicts:
        return 1
    print(f"antigravity: wrote {len(written)}, removed {len(removed)}, {len(plan.outputs)} outputs")
    return 0


def _check(args: argparse.Namespace) -> int:
    plan = _plan(args)
    if plan.manifest is None:
        print("antigravity: not configured (hosts.antigravity in .claude/agentic-sdd-flow.json, or ~/.agentic-sdd-flow/antigravity.json for --global)")
        return 0
    _report(plan)
    lines = antigravity.drift(plan)
    for line in lines:
        print(f"drift: {line}")
    if plan.errors or lines:
        return 1
    print("antigravity: in sync")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="asf-hosts", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, handler, help_ in (("sync", _sync, "write the Antigravity skills.json, rules and subagents"),
                                 ("check", _check, "report drift and problems without writing; exit 1 on any")):
        c = sub.add_parser(name, help=help_, description=help_)
        c.add_argument("--project-dir", help="project directory (default: the project of the current directory)")
        c.add_argument("--core-root", help=argparse.SUPPRESS)
        c.add_argument("--global", dest="global_", action="store_true",
                       help="the plugin's own skills and subagents for every Antigravity workspace (~/.gemini/config)")
        c.set_defaults(handler=handler, fix=False)
        if name == "sync":
            c.add_argument("--fix", action="store_true", help="add `trigger: always_on` to rules that have none")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError) as exc:
        print(f"asf-hosts: {exc}", file=sys.stderr)
        return 1
