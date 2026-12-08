"""Command line: `logstats summary <file>` prints the request count and the median latency."""

from __future__ import annotations

import argparse

from logstats.parse import parse_line
from logstats.stats import percentile


def read_entries(path: str) -> list:
    with open(path, encoding="utf-8") as handle:
        return [entry for entry in map(parse_line, handle) if entry is not None]


def summary(args: argparse.Namespace) -> int:
    entries = read_entries(args.file)
    print("requests\t%d" % len(entries))
    if entries:
        print("p50_ms\t%d" % percentile([entry.latency_ms for entry in entries], 50))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="logstats")
    commands = parser.add_subparsers(dest="command", required=True)
    summary_parser = commands.add_parser("summary", help="request count and median latency")
    summary_parser.add_argument("file")
    summary_parser.set_defaults(handler=summary)
    args = parser.parse_args(argv)
    return args.handler(args)
