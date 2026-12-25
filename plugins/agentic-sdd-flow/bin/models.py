#!/usr/bin/env python3
"""Who works on each stage of a ticket: show, resolve, review, set, unset and mark."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import asf_config  # noqa: E402
import asf_models as models  # noqa: E402


def _specs(text: str | None) -> list[str] | None:
    return [part.strip() for part in text.split(",") if part.strip()] if text else None


def _root(args: argparse.Namespace) -> Path:
    return Path(asf_config.root_above(args.project_dir) if args.project_dir else asf_config.find_project_root())


def _config(args: argparse.Namespace) -> dict:
    return asf_config.load_config(str(_root(args)))


def _resolve(args: argparse.Namespace) -> int:
    got = models.resolve(args.stage, _config(args), _specs(args.use), args.operator)
    print(json.dumps(got, ensure_ascii=False))
    return 5 if got["blocked"] else 0


def _show(args: argparse.Namespace) -> int:
    config = _config(args)
    models.block_of(config)
    for stage in models.STAGES:
        got = models.resolve(stage, config)
        if got["source"] == "none":
            print(f"{stage}: as before")
            continue
        parts = [f" {got['operator']} ".join(got["run"] + got["fallback"]) or "nobody"]
        parts += [f"with {', '.join(got['reviewers'])}"] if got.get("reviewers") else []
        parts += [f"next after {got['escalateAfter']} failures"] if got.get("escalateAfter") else []
        parts += [f"risky paths {got['risky']}"] if got.get("risky") else []
        parts += [f"{s['model']} is out: {s['why']}" + (f" until {s['until']}" if s["until"] else "") for s in got["skipped"]]
        print(f"{stage}: {'; '.join(parts)}")
    return 0


def _detach(args: argparse.Namespace) -> int:
    """Starts the same review in a process of its own: a shell of an agent does not wait as long as a review takes."""
    if not args.out:
        raise models.ModelsError("--detach needs --out FILE, where the answer will be")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    argv = [sys.executable, os.path.abspath(__file__), *(a for a in sys.argv[1:] if a != "--detach")]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    print(f"started; its answer: models.py wait {out}")
    return 0


def _wait(args: argparse.Namespace) -> int:
    end = time.monotonic() + args.seconds
    while not Path(args.file).exists():
        if time.monotonic() >= end:
            print("not ready yet", file=sys.stderr)
            return 4
        time.sleep(1)
    print(Path(args.file).read_text(encoding="utf-8"))
    return 0


def _review(args: argparse.Namespace) -> int:
    if bool(args.base) == bool(args.plan):
        raise models.ModelsError("review needs --base SHA for a change or --plan FILE for a plan")
    if args.detach:
        return _detach(args)
    try:
        return _review_now(args)
    except (models.ModelsError, OSError, ValueError, subprocess.SubprocessError) as exc:
        if args.out:  # somebody waits for the file
            _write(args.out, json.dumps({"model": args.model, "status": "failed", "approved": False, "findings": [],
                                         "why": str(exc)}))
        raise


def _write(path: str, text: str) -> None:
    draft = Path(f"{path}.{os.getpid()}")
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_text(text + "\n", encoding="utf-8")
    os.replace(draft, path)


def _review_now(args: argparse.Namespace) -> int:
    got = models.review(args.model, Path(args.project_dir or ".").resolve(), args.base or "", args.head,
                        Path(args.plan).resolve() if args.plan else None, [Path(p).resolve() for p in args.context])
    text = json.dumps(got, ensure_ascii=False, indent=1)
    if args.out:
        _write(args.out, text)
    print(text)
    return {"ok": 0, "skipped": 5}.get(got["status"], 1)


def _set(args: argparse.Namespace) -> int:
    old = (_config(args).get("models") or {}).get(args.stage) or {}
    entry: dict = {"operator": args.operator or old.get("operator") or "or", "models": _specs(args.models) or []}
    for key, value in (("escalateAfter", args.escalate_after), ("risky", args.risky), ("reviewers", _specs(args.reviewers))):
        value = old.get(key) if value is None else value
        if value is not None:
            entry[key] = value
    print(json.dumps(models.change(_root(args) / asf_config.CONFIG_REL, args.stage, entry), ensure_ascii=False, indent=1))
    return 0


def _unset(args: argparse.Namespace) -> int:
    print(json.dumps(models.change(_root(args) / asf_config.CONFIG_REL, args.stage, None), ensure_ascii=False, indent=1))
    return 0


def _mark(args: argparse.Namespace) -> int:
    until = datetime.fromisoformat(args.until.replace("Z", "+00:00")) if args.until else None
    if until and until.tzinfo is None:
        until = until.astimezone(timezone.utc)
    print(json.dumps(models.mark(args.model, args.why, until), ensure_ascii=False))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="models.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--project-dir", default=None, help="a folder of the project (default: the current one)")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, run, text: str) -> argparse.ArgumentParser:
        c = commands.add_parser(name, help=text, allow_abbrev=False)
        c.set_defaults(run=run)
        return c

    add("show", _show, "every stage in one line")
    c = add("resolve", _resolve, "who works on a stage now, as JSON; exit 5 when everybody is out")
    c.add_argument("stage", choices=models.STAGES)
    c.add_argument("--use", metavar="MODELS", help="what the user asked for this time, comma separated")
    c.add_argument("--operator", choices=models.OPERATORS)
    c = add("review", _review, "a read-only review by an Antigravity model; exit 5 when it is out")
    c.add_argument("--model", required=True, metavar="agy:MODEL")
    c.add_argument("--base", help="the commit the branch started from")
    c.add_argument("--head", default="HEAD")
    c.add_argument("--plan", help="review this plan instead of a change")
    c.add_argument("--context", action="append", default=[], metavar="FILE", help="spec, brief, rules; repeatable")
    c.add_argument("--out", metavar="FILE")
    c.add_argument("--detach", action="store_true", help="return at once; read --out with wait")
    c = add("wait", _wait, "print the answer of a detached review; exit 4 when it is not ready")
    c.add_argument("file")
    c.add_argument("--seconds", type=int, default=570)
    c = add("set", _set, "change a stage in the project config for good")
    c.add_argument("stage", choices=models.STAGES)
    c.add_argument("--models", required=True, help="comma separated, the first one first")
    c.add_argument("--operator", choices=models.OPERATORS)
    c.add_argument("--escalate-after", type=int)
    c.add_argument("--risky", metavar="MODEL")
    c.add_argument("--reviewers", help="agents of the project, comma separated")
    add("unset", _unset, "take a stage out of the project config").add_argument("stage", choices=models.STAGES)
    c = add("mark", _mark, "remember that a model is out")
    c.add_argument("model")
    c.add_argument("--why", required=True)
    c.add_argument("--until", metavar="ISO-TIME", help="default: in an hour")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except (models.ModelsError, OSError, ValueError) as exc:
        print(f"models: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
