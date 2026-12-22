"""Memory part 2: verifier verdicts as experience, schema 2 and the run-state ingest."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import cli, consolidate, memory

T0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
API = memory.Scope("acme-api", "root-api")
NOISE = {"file": "src/Brands.cs", "summary": "BrandsMap.SysList returns disabled brands", "kind": "defect",
         "severity": "important", "verdict": "noise", "role": "acme:reviewer", "evidence": "filtered by IsActive"}
REAL = {"file": "src/Orders.cs", "summary": "lost update on concurrent save", "kind": "defect",
        "severity": "important", "verdict": "real", "role": "acme:reviewer", "evidence": "no row version"}


class FakeRunner:
    def __init__(self, ops: list[dict]):
        self.stdout = json.dumps({"structured_output": {"ops": ops}})
        self.prompts: list[str] = []

    def __call__(self, argv: list[str], cwd: Path, timeout: float, env: dict) -> str:
        self.prompts.append(argv[2])
        return self.stdout


class MemoryCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.mem = memory.Memory(self.dir / "memory.db", clock=lambda: T0)
        self.addCleanup(self.mem.close)


class SchemaTest(MemoryCase):
    def test_a_schema_1_database_is_migrated_and_keeps_its_rows(self):
        path = self.dir / "old.db"
        db = sqlite3.connect(path)
        db.executescript(memory.SCHEMA + "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);"
                         "INSERT INTO meta VALUES ('schema_version', '1');")
        db.execute("INSERT INTO candidates (kind, text, norm, confidence, at) VALUES ('semantic', 'x', 'x', 0.7, 't')")
        db.commit()
        db.close()
        mem = memory.Memory(path, clock=lambda: T0)
        self.addCleanup(mem.close)
        self.assertEqual(mem.db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(memory.SCHEMA_VERSION))
        self.assertEqual(mem.pending()[0]["role"], "")


class IngestRunTest(MemoryCase):
    def test_each_verdict_becomes_an_episodic_candidate_with_the_reviewers_role(self):
        out = self.mem.ingest_run({"runId": "ABC-1-202612221000", "verified": [NOISE, REAL]}, API)
        self.assertEqual((out["queued"], out["skipped"]), (2, 0))
        noise, real = self.mem.pending()
        self.assertEqual((noise["kind"], noise["role"], noise["tool"]), ("episodic", "acme:reviewer", "verifier"))
        self.assertIn("noise", noise["text"])
        self.assertIn("BrandsMap.SysList returns disabled brands", noise["text"])
        self.assertIn("src/Brands.cs", noise["text"])
        self.assertIn("filtered by IsActive", noise["text"])
        self.assertIn("ABC-1-202612221000", noise["reason"])
        self.assertIn("real", real["text"])

    def test_a_verdict_ingested_before_is_skipped_whatever_became_of_it(self):
        self.mem.ingest_run({"verified": [NOISE]}, API)
        self.mem.db.execute("UPDATE candidates SET state = 'done'")
        out = self.mem.ingest_run({"verified": [NOISE, REAL]}, API)
        self.assertEqual((out["queued"], out["skipped"]), (1, 1))

    def test_malformed_verdicts_are_skipped(self):
        out = self.mem.ingest_run({"verified": ["x", {"file": "a.py"}, None]}, API)
        self.assertEqual(out["queued"], 0)
        self.assertEqual(self.mem.ingest_run({"verified": "no"}, API)["queued"], 0)

    def test_the_consolidated_record_keeps_the_role(self):
        self.mem.ingest_run({"verified": [NOISE]}, API)
        [c] = self.mem.pending()
        consolidate.run(self.mem, runner=FakeRunner([{"candidate": c["id"], "op": "ADD", "reason": "new"}]))
        [rec] = self.mem.records(API)
        self.assertEqual((rec["role"], rec["kind"]), ("acme:reviewer", "episodic"))

    def test_the_cli_ingests_a_run_state_file(self):
        state = self.dir / "repo" / ".superpowers" / "sdd" / "run-state.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"runId": "r1", "verified": [NOISE]}), encoding="utf-8")
        out = io.StringIO()
        with patch.dict("os.environ", {"ASF_MEMORY_DIR": str(self.dir)}), redirect_stdout(out):
            self.assertEqual(cli.main(["memory", "ingest-run", str(state), "--repo", "acme-api"]), 0)
        self.assertIn("queued 1", out.getvalue())
        self.assertEqual(self.mem.pending()[0]["repo"], "acme-api")


if __name__ == "__main__":
    unittest.main()
