#!/usr/bin/env python3
"""Summarise the usage journal of one session or one run: agents, tokens, cache share and cost per model.

Reads ${ASF_USAGE_DIR:-~/.agentic-sdd-flow/usage}/<session>.jsonl, one line per finished subagent. A model
without a price is named as unpriced, never counted as free. Exit 1 when no journal matches.
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import sys

TOP_AGENTS = 5
TOKEN_FIELDS = ("input", "cacheRead", "cacheWrite5m", "cacheWrite1h", "output")


def usage_dir() -> str:
    return os.environ.get("ASF_USAGE_DIR") or os.path.join(os.path.expanduser("~"), ".agentic-sdd-flow", "usage")


def safe_name(session_id: str) -> str:
    """The journal file name the hook derives from a session id."""
    return "".join(ch for ch in str(session_id) if ch.isalnum() or ch in "-_") or "unknown"


def read_journal(path: str) -> list[dict]:
    """Every parseable record; a line cut short by a crash is skipped."""
    records = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def is_number(value: object, integral: bool) -> bool:
    kinds = int if integral else (int, float)
    return isinstance(value, kinds) and not isinstance(value, bool)


def well_formed(record: dict) -> bool:
    """A list of model rows whose token counts are ints and whose cost is a number or null."""
    rows = record.get("models")
    if not isinstance(rows, list):
        return False
    return all(isinstance(row, dict)
               and all(row.get(name) is None or is_number(row[name], True) for name in TOKEN_FIELDS)
               and (row.get("costUsd") is None or is_number(row["costUsd"], False)) for row in rows)


def record_cost(record: dict) -> float | None:
    costs = [row.get("costUsd") for row in record.get("models") or []]
    return None if None in costs else sum(costs)


def summarise(records: list[dict]) -> dict:
    """One agent per (session, agentId), the last line winning when SubagentStop fired twice; a wrongly shaped
    record counts as not measured."""
    agents: dict[object, dict] = {}
    for index, record in enumerate(records):
        key = (record.get("session"), record["agentId"]) if record.get("agentId") else index
        agents.pop(key, None)
        agents[key] = record
    measured = [record for record in agents.values() if record.get("status") == "measured" and well_formed(record)]
    tokens = {"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0}
    cost_by_model: dict[str, float] = {}
    unknown = set()
    for record in measured:
        for row in record.get("models") or []:
            tokens["input"] += int(row.get("input") or 0)
            tokens["cacheRead"] += int(row.get("cacheRead") or 0)
            tokens["cacheWrite"] += int(row.get("cacheWrite5m") or 0) + int(row.get("cacheWrite1h") or 0)
            tokens["output"] += int(row.get("output") or 0)
            model = str(row.get("model") or "unknown")
            if row.get("costUsd") is None:
                unknown.add(model)
            else:
                cost_by_model[model] = cost_by_model.get(model, 0.0) + float(row["costUsd"])
    all_input = tokens["input"] + tokens["cacheRead"] + tokens["cacheWrite"]
    ranked = sorted(measured, key=lambda record: (record_cost(record) is None, -(record_cost(record) or 0.0)))
    return {"agents": len(agents), "measured": len(measured), "notMeasured": len(agents) - len(measured),
            "tokens": tokens, "cacheShare": tokens["cacheRead"] / all_input if all_input else 0.0,
            "costByModel": dict(sorted(cost_by_model.items())), "unknownModels": sorted(unknown),
            "top": [{"agentId": record.get("agentId"), "agentType": record.get("agentType"),
                     "costUsd": record_cost(record)} for record in ranked[:TOP_AGENTS]]}


def money(cost: float | None) -> str:
    return "unpriced" if cost is None else "$%.2f" % cost


def headline(summary: dict) -> str:
    """`Agents: 3 (2 measured, 1 not measured) · cache 80% of input · $2.00 + unpriced: claude-opus-9`."""
    counts = "%d measured" % summary["measured"]
    if summary["notMeasured"]:
        counts += ", %d not measured" % summary["notMeasured"]
    cost = money(sum(summary["costByModel"].values())) if summary["measured"] else "n/a"
    text = "Agents: %d (%s) · cache %d%% of input · %s" % (
        summary["agents"], counts, round(summary["cacheShare"] * 100), cost)
    if summary["unknownModels"]:
        text += " + unpriced: " + ", ".join(summary["unknownModels"])
    return text


def last_finished(records: list[dict]) -> str:
    """The UTC finish time of the newest record, so a reader can tell whose journal the line shows."""
    times = [record.get("finishedAt") for record in records]
    times = [value for value in times if isinstance(value, (int, float)) and not isinstance(value, bool)]
    try:
        newest = datetime.datetime.fromtimestamp(max(times), datetime.timezone.utc)
    except (ValueError, OverflowError, OSError):
        return "unknown"
    return newest.strftime("%Y-%m-%dT%H:%M:%SZ")


def markdown(summary: dict, scope: str) -> str:
    tokens = summary["tokens"]
    lines = ["## Usage: %s" % scope, "", headline(summary), "",
             "Tokens: input %d · cache read %d · cache write %d · output %d"
             % (tokens["input"], tokens["cacheRead"], tokens["cacheWrite"], tokens["output"]), "",
             "| Model | Cost |", "|---|---|"]
    lines += ["| %s | %s |" % (model, money(cost)) for model, cost in summary["costByModel"].items()]
    lines += ["| %s | unpriced |" % model for model in summary["unknownModels"]]
    lines += ["", "| Agent | Type | Cost |", "|---|---|---|"]
    lines += ["| %s | %s | %s |" % (entry["agentId"], entry["agentType"], money(entry["costUsd"]))
              for entry in summary["top"]]
    return "\n".join(lines)


def select(args: argparse.Namespace, directory: str) -> tuple[list[dict], str]:
    """The records to summarise and a label for them; ValueError when no journal matches."""
    if args.session:
        path = os.path.join(directory, safe_name(args.session) + ".jsonl")
        if not os.path.isfile(path):
            raise ValueError("no usage journal for session %s in %s" % (args.session, directory))
        return read_journal(path), "session %s" % args.session
    journals = glob.glob(os.path.join(directory, "*.jsonl"))
    if args.latest:
        if not journals:
            raise ValueError("no usage journal in %s" % directory)
        path = max(journals, key=os.path.getmtime)
        return read_journal(path), "session %s" % os.path.basename(path)[: -len(".jsonl")]
    records = [record for path in sorted(journals) for record in read_journal(path) if record.get("runId") == args.run]
    if not records:
        raise ValueError("no usage journal has records of run %s in %s; the hook takes runId from the project's"
                         " .superpowers/sdd/active-pack.json and writes runId null when that file is absent"
                         % (args.run, directory))
    return records, "run %s" % args.run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--session", help="session id whose journal to summarise")
    scope.add_argument("--latest", action="store_true", help="the most recently written journal")
    scope.add_argument("--run", help="records whose runId the hook read from .superpowers/sdd/active-pack.json,"
                                      " collected from every journal; without that file records carry runId null")
    parser.add_argument("--format", choices=("md", "line", "json"), default="md")
    parser.add_argument("--usage-dir", help="journal directory; default ASF_USAGE_DIR or ~/.agentic-sdd-flow/usage")
    args = parser.parse_args(argv)

    try:
        records, label = select(args, args.usage_dir or usage_dir())
    except (OSError, ValueError) as error:
        print("usage-report.py: %s" % error, file=sys.stderr)
        return 1
    summary = summarise(records)
    if args.format == "json":
        print(json.dumps(summary, indent=2))
    elif args.format == "line":
        print("%s · %s · last finished %s" % (headline(summary), label, last_finished(records)))
    else:
        print(markdown(summary, label))
    return 0


if __name__ == "__main__":
    sys.exit(main())
