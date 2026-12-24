#!/usr/bin/env python3
"""Shared SubagentStart helper: the read-only core agents get the contract paths instead of the contract text."""

POINTER_AGENTS = frozenset({
    "agentic-sdd-flow:findings-verifier",
    "agentic-sdd-flow:plan-reviewer",
    "agentic-sdd-flow:evidence-reconciler",
})


def wants_pointer(payload):
    """True when the SubagentStart payload names one of the read-only core agents by its full type."""
    return isinstance(payload, dict) and str(payload.get("agent_type") or "") in POINTER_AGENTS


def pointer(tag, preface, paths, attrs=""):
    """A short block naming the contract files to read before ruling on anything that turns on a rule."""
    listed = "\n".join("- " + path for path in paths)
    body = (preface + "\n\n" if preface else "") + (
        "You are a read-only agent: the contract is not inlined here. Read these files before you rule on a "
        "finding, a plan step or a claim that turns on a convention or a project fact:\n" + listed)
    return '<%s enforcement="mandatory" mode="pointer"%s>\n%s\n</%s>' % (tag, attrs, body, tag)
