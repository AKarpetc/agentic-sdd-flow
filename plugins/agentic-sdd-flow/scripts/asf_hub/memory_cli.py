"""asf-hub memory: the owner's view of the shared memory — recall, add, list, show, forget, consolidate, ops, undo,
context."""
from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from pathlib import Path

from . import consolidate, memory

Emit = Callable[[argparse.Namespace, object, list, str], None]


def _owner(args: argparse.Namespace) -> bool:
    return getattr(args, "as_", None) == "owner"


def _scope(args: argparse.Namespace) -> memory.Scope:
    return memory.scope_for(os.getcwd(), getattr(args, "repo", None))


def _is_query(item: object) -> bool:
    return (isinstance(item, dict) and isinstance(item.get("q"), str) and isinstance(item.get("expect"), list)
            and all(isinstance(e, str) for e in item["expect"]))


def register(sub: argparse._SubParsersAction, command: Callable, emit: Emit) -> None:
    """The memory subcommands under `asf-hub memory`."""
    help_ = "the shared agent memory: recall, add, list, show, forget, consolidate, ops, undo, context, ingest-run, verify, import-claude, eval, keywords"
    msub = sub.add_parser("memory", help=help_, description=help_).add_subparsers(dest="memory_action",
                                                                                metavar="ACTION", required=True)

    def recall(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        found = mem.recall(args.query, _scope(args), args.k, verified_only=args.verified) if mem else []
        if mem:
            mem.close()
        emit(args, found, [memory.render(r) for r in found], "no matching memory")
        return 0

    def add(args: argparse.Namespace) -> int:
        mem = memory.Memory()
        try:
            if _owner(args):
                rec = mem.add_owner(args.text, _scope(args), args.kind, args.trigger)
                emit(args, rec, [memory.render(rec)], "")
                return 0
            out = mem.propose(args.text, args.kind, "added from the CLI", _scope(args),
                              session=os.environ.get("ASF_HUB_SESSION") or "cli", tool="human", trigger=args.trigger)
        finally:
            mem.close()
        emit(args, out, [out["message"]], "")
        return 1 if out["state"] == "rejected" else 0

    def list_(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        scope = _scope(args) if args.repo else None
        rows = mem.records(scope, args.status) if mem else []
        if mem:
            mem.close()
        emit(args, rows, [memory.render(r) + ("" if r["status"] == "active" else f" [{r['status']}]") for r in rows],
             "no records")
        return 0

    def show(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        rec = mem.get(args.id) if mem else None
        if mem:
            mem.close()
        if not rec:
            raise memory.MemoryStoreError(f"no memory record #{args.id}")
        emit(args, rec, [f"{k}: {v}" for k, v in rec.items()], "")
        return 0

    def forget(args: argparse.Namespace) -> int:
        mem = memory.Memory()
        try:
            rec = mem.forget(args.id, args.reason, getattr(args, "as_", None) or "cli", owner=_owner(args))
        finally:
            mem.close()
        emit(args, rec, [f"[m:{rec['id']}] archived"], "")
        return 0

    def run(args: argparse.Namespace) -> int:
        if args.background:
            consolidate.spawn_background()
            emit(args, {"started": True}, ["consolidation started in the background"], "")
            return 0
        mem = memory.Memory.open_existing()
        if mem is None:
            emit(args, {"skipped": "no memory"}, ["no memory yet: nothing to consolidate"], "")
            return 0
        try:
            out = consolidate.run(mem)
        finally:
            mem.close()
        emit(args, out, [out["skipped"] or f"applied {out['applied']}, rejected {out['rejected']}, "
                         f"pending {out['pending']}, expired {out.get('expired', 0)}"], "")
        return 0

    def ops(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        rows = mem.ops(args.limit) if mem else []
        if mem:
            mem.close()
        emit(args, rows, [f"#{o['id']} {o['at'][:16]} {o['op']} record {o['record_id'] or o['target_id'] or '-'} "
                          f"by {o['by']}: {o['reason']}" + (" [undone]" if o["undone_at"] else "") for o in rows],
             "no operations")
        return 0

    def undo(args: argparse.Namespace) -> int:
        mem = memory.Memory()
        try:
            out = mem.undo(args.op_id, getattr(args, "as_", None) or "cli", owner=_owner(args), force=args.force)
        finally:
            mem.close()
        emit(args, out, [f"undone #{out['undone']}: records {', '.join(map(str, out['records']))}"], "")
        return 0

    def context(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        block = mem.context(_scope(args)) if mem else ""
        if mem:
            mem.close()
        emit(args, {"context": block}, block.splitlines(), "no memory for this repository")
        return 0

    def ingest_run(args: argparse.Namespace) -> int:
        path = Path(args.file)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise memory.MemoryStoreError(f"cannot read the run state {path}: {exc}") from exc
        project = path.parents[2] if path.parent.name == "sdd" and path.parent.parent.name == ".superpowers" \
            else path.parent
        mem = memory.Memory()
        try:
            out = mem.ingest_run(state, memory.scope_for(str(project), args.repo))
        finally:
            mem.close()
        emit(args, out, [f"queued {out['queued']}, skipped {out['skipped']}"], "")
        return 0

    def verify(args: argparse.Namespace) -> int:
        mem = memory.Memory()
        try:
            rec = mem.verify(args.id, getattr(args, "as_", None) or "cli", owner=_owner(args))
        finally:
            mem.close()
        emit(args, rec, [f"[m:{rec['id']}] verified"], "")
        return 0

    def import_claude(args: argparse.Namespace) -> int:
        if not _owner(args):
            raise memory.MemoryStoreError("importing notes is the owner's: add --as owner")
        if not Path(args.folder).is_dir():
            raise memory.MemoryStoreError(f"no folder {args.folder}")
        mem = memory.Memory()
        try:
            out = mem.import_claude(Path(args.folder), dry_run=args.dry_run)
        finally:
            mem.close()
        undo = f"; undo: asf-hub memory undo {out['op']} --as owner" if out["op"] else ""
        emit(args, out, [f"imported {out['imported']}, skipped {out['skipped']}{undo}"], "")
        return 0

    c = command(msub, "import-claude", "import-claude <memory folder> [--dry-run] --as owner: Claude Code "
                "auto-memory notes as records of the user", import_claude)
    c.add_argument("folder")
    c.add_argument("--dry-run", action="store_true")
    def evaluate(args: argparse.Namespace) -> int:
        try:
            queries = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise memory.MemoryStoreError(f"cannot read the queries {args.file}: {exc}") from exc
        if not isinstance(queries, list) or not all(_is_query(q) for q in queries):
            raise memory.MemoryStoreError(f'{args.file}: a list of {{"q": "words", "expect": ["claude:note.md"]}}')
        mem = memory.Memory.open_existing()
        if mem is None:
            raise memory.MemoryStoreError("no memory yet: nothing to measure")
        try:
            out = mem.evaluate(queries, memory.Scope(args.repo or "", ""), args.k)
        finally:
            mem.close()
        lines = [f"recall@{out['k']} {out['recall']:.2f} ({out['hits']}/{out['total']})"]
        lines += [f"miss: {m['q']} — expected {', '.join(m['expect'])}, got {m['got']}" for m in out["misses"]]
        emit(args, out, lines, "")
        return 0

    c = command(msub, "eval", "eval <queries.json> [--k 8] [--repo R]: recall@k over [{q, expect}] queries",
                evaluate)
    c.add_argument("file")
    c.add_argument("--k", type=int, default=8)
    c.add_argument("--repo")
    def keywords(args: argparse.Namespace) -> int:
        mem = memory.Memory.open_existing()
        if mem is None:
            raise memory.MemoryStoreError("no memory yet")
        try:
            out = consolidate.fill_keywords(mem, limit=args.limit)
        finally:
            mem.close()
        emit(args, out, [out["skipped"] or f"keywords for {out['updated']} of {out['seen']} records"], "")
        return 0

    c = command(msub, "keywords", "keywords [--limit N]: Russian and English keywords for records the consolidator "
                "has not seen (imported notes)", keywords)
    c.add_argument("--limit", type=int, default=1000)
    c = command(msub, "verify", "verify ID --as owner: vouch for a record so sessions see it", verify)
    c.add_argument("id", type=int)
    c = command(msub, "ingest-run", "ingest-run <run-state.json> [--repo R]: the run's verifier verdicts become "
                "candidates", ingest_run)
    c.add_argument("file")
    c.add_argument("--repo")
    c = command(msub, "recall", "recall \"<words>\" [--repo R] [--k 8]", recall)
    c.add_argument("query")
    c.add_argument("--repo")
    c.add_argument("--k", type=int, default=8)
    c.add_argument("--verified", action="store_true", help="only records with the owner's word on them")
    c = command(msub, "add", "add \"<fact>\" [--repo R] [--kind semantic|episodic] [--trigger cmd:<words>|path:<glob>]; "
                "--as owner stores it at once, otherwise it is queued", add)
    c.add_argument("text")
    c.add_argument("--repo")
    c.add_argument("--kind", choices=memory.KINDS, default="semantic")
    c.add_argument("--trigger", default="", help="shown before a matching command or file edit")
    c = command(msub, "list", "list [--repo R] [--status active|superseded|archived]", list_)
    c.add_argument("--repo")
    c.add_argument("--status", default="active", choices=("active", "superseded", "archived"))
    c = command(msub, "show", "show <id>", show)
    c.add_argument("id", type=int)
    c = command(msub, "forget", "forget <id> --reason R; owner records only --as owner", forget)
    c.add_argument("id", type=int)
    c.add_argument("--reason", required=True)
    c = command(msub, "consolidate", "consolidate [--background]: decide the queued candidates", run)
    c.add_argument("--background", action="store_true")
    c = command(msub, "ops", "ops [--limit 50]: the journal, newest first", ops)
    c.add_argument("--limit", type=int, default=50)
    c = command(msub, "undo", "undo <op-id> [--force]; owner records only --as owner", undo)
    c.add_argument("op_id", type=int)
    c.add_argument("--force", action="store_true", help="undo even when a later operation changed the records")
    c = command(msub, "context", "context [--repo R]: the block a session starts with", context)
    c.add_argument("--repo")
