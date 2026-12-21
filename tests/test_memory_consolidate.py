"""Memory consolidator: one model call per batch, rules the code enforces, one transaction, a journal."""
from __future__ import annotations

import fcntl
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import consolidate, memory

T0 = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
SHOP = memory.Scope("acme-api", "root-shop")


class FakeRunner:
    """Answers with a canned envelope and records what it was given."""

    def __init__(self, ops: list[dict] | None = None, stdout: str | None = None):
        self.stdout = stdout if stdout is not None else json.dumps({"type": "result", "structured_output": {"ops": ops or []}})
        self.calls: list[dict] = []

    def __call__(self, argv: list[str], cwd: Path, timeout: float, env: dict) -> str:
        self.calls.append({"argv": argv, "cwd": cwd, "timeout": timeout, "env": env})
        return self.stdout


class ConsolidateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.now = T0
        self.mem = memory.Memory(self.dir / "memory.db", clock=lambda: self.now)
        self.addCleanup(self.mem.close)

    def record(self, text: str, source: str = "agent:w0") -> int:
        with self.mem.tx():
            return self.mem.insert_record(text, "semantic", SHOP, source, 0.7)

    def propose(self, text: str) -> int:
        return self.mem.propose(text, "semantic", "learned", SHOP, session="w1", tool="claude")["id"]

    def run_with(self, ops: list[dict]) -> dict:
        return consolidate.run(self.mem, runner=FakeRunner(ops))


class ApplyTest(ConsolidateCase):
    def test_add_update_invalidate_noop_apply_in_one_pass_with_reasons(self):
        old_sdk = self.record("Server needs .NET 10 SDK")
        wrong = self.record("Stand databases live on mssql-dev")
        seen = self.record("Tests need Docker running")
        for i in range(5):
            self.record(f"filler fact number {i}")
        c_add = self.propose("Kiosk tests need a stand")
        c_upd = self.propose("Server needs .NET 11 SDK")
        c_inv = self.propose("Stand databases live on the feature MSSQL host, not mssql-dev")
        c_noop = self.propose("Tests need Docker")
        out = self.run_with([
            {"candidate": c_add, "op": "ADD", "reason": "new"},
            {"candidate": c_upd, "op": "UPDATE", "target": old_sdk, "text": "Server needs .NET 11 SDK", "reason": "newer"},
            {"candidate": c_inv, "op": "INVALIDATE", "target": wrong, "reason": "wrong host"},
            {"candidate": c_noop, "op": "NOOP", "target": seen, "reason": "known"}])
        self.assertEqual((out["applied"], out["pending"]), (4, 0))
        self.assertEqual(self.mem.get(old_sdk)["status"], "superseded")
        new_sdk = self.mem.get(old_sdk)["superseded_by"]
        self.assertEqual(self.mem.get(new_sdk)["text"], "Server needs .NET 11 SDK")
        self.assertEqual(self.mem.get(wrong)["status"], "archived")
        self.assertEqual(self.mem.get(seen)["access_count"], 1)
        texts = [r["text"] for r in self.mem.records(SHOP)]
        self.assertIn("Kiosk tests need a stand", texts)
        ops = {o["op"]: o for o in self.mem.ops()}
        self.assertEqual(ops["UPDATE"]["reason"], "newer")
        self.assertEqual(len({o["batch"] for o in self.mem.ops() if o["op"] != "REJECT"}), 1)
        self.assertEqual(self.mem.pending(), [])

    def test_a_target_outside_the_shown_neighbours_is_rejected_and_the_candidate_stays_pending(self):
        far = self.record("completely unrelated fact about banners")
        cid = self.propose("Tests need Docker")
        out = self.run_with([{"candidate": cid, "op": "INVALIDATE", "target": far, "reason": "?"}])
        self.assertEqual(out["applied"], 0)
        self.assertEqual(self.mem.get(far)["status"], "active")
        self.assertEqual([c["id"] for c in self.mem.pending()], [cid])
        self.assertEqual(self.mem.ops()[0]["op"], "REJECT")

    def test_two_ops_for_one_candidate_reject_the_batch(self):
        cid = self.propose("Tests need Docker")
        other = self.propose("Kiosk tests need a stand")
        out = self.run_with([{"candidate": cid, "op": "ADD", "reason": "a"},
                             {"candidate": cid, "op": "ADD", "reason": "b"},
                             {"candidate": other, "op": "ADD", "reason": "c"}])
        self.assertEqual(out["applied"], 0)
        self.assertEqual(len(self.mem.pending()), 2)
        self.assertEqual(self.mem.records(SHOP), [])

    def test_owner_records_are_never_changed(self):
        owner = self.mem.add_owner("Server needs .NET 11 SDK", SHOP)["id"]
        cid = self.propose("Server needs .NET 12 SDK")
        self.run_with([{"candidate": cid, "op": "UPDATE", "target": owner, "text": "Server needs .NET 12", "reason": "x"}])
        self.assertEqual(self.mem.get(owner)["status"], "active")
        self.assertEqual(self.mem.get(owner)["text"], "Server needs .NET 11 SDK")

    def test_invalidations_stop_at_a_quarter_of_the_area_and_the_rest_wait(self):
        targets = [self.record(f"stand fact {i}") for i in range(8)]
        cands = [self.propose(f"stand fact {i} is wrong") for i in range(4)]
        out = self.run_with([{"candidate": c, "op": "INVALIDATE", "target": t, "reason": "wrong"}
                             for c, t in zip(cands, targets)])
        self.assertEqual(out["applied"], 2)
        self.assertEqual(len(self.mem.records(SHOP)), 6)
        self.assertEqual([c["id"] for c in self.mem.pending()], cands[2:])

    def test_text_archived_within_14_days_is_not_added_again(self):
        rid = self.record("Use the legacy deploy script")
        self.mem.forget(rid, "obsolete", "owner")
        self.now = T0 + timedelta(days=3)
        cid = self.propose("use the legacy deploy script.")
        out = self.run_with([{"candidate": cid, "op": "ADD", "reason": "new"}])
        self.assertEqual(out["applied"], 0)
        self.assertEqual(self.mem.records(SHOP), [])
        self.assertEqual(self.mem.pending(), [])
        self.now = T0 + timedelta(days=15)
        cid = self.propose("use the legacy deploy script")
        self.run_with([{"candidate": cid, "op": "ADD", "reason": "back"}])
        self.assertEqual(len(self.mem.records(SHOP)), 1)

    def test_bad_model_output_leaves_the_batch_pending(self):
        cid = self.propose("Tests need Docker")
        for stdout in ("not json", json.dumps({"result": "no ops here"}), json.dumps({"structured_output": {"x": 1}})):
            with self.subTest(stdout=stdout):
                out = consolidate.run(self.mem, runner=FakeRunner(stdout=stdout))
                self.assertEqual(out["applied"], 0)
                self.assertEqual([c["id"] for c in self.mem.pending()], [cid])

    def test_the_result_field_is_read_when_there_is_no_structured_output(self):
        cid = self.propose("Tests need Docker")
        stdout = json.dumps({"result": json.dumps({"ops": [{"candidate": cid, "op": "ADD", "reason": "new"}]})})
        self.assertEqual(consolidate.run(self.mem, runner=FakeRunner(stdout=stdout))["applied"], 1)


class RunTest(ConsolidateCase):
    def test_a_second_consolidation_returns_at_once_while_one_runs(self):
        self.propose("Tests need Docker")
        runner = FakeRunner([])
        with open(self.dir / "consolidate.lock", "a", encoding="utf-8") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            out = consolidate.run(self.mem, runner=runner)
        self.assertEqual(out["skipped"], "another consolidation is running")
        self.assertEqual(runner.calls, [])
        self.assertEqual(len(self.mem.pending()), 1)

    def test_the_model_runs_without_hub_session_and_with_the_consolidating_flag(self):
        self.propose("Tests need Docker")
        runner = FakeRunner([])
        consolidate.run(self.mem, runner=runner)
        [call] = runner.calls
        self.assertEqual(call["env"].get("ASF_MEMORY_CONSOLIDATING"), "1")
        self.assertNotIn("ASF_HUB_SESSION", call["env"])
        self.assertEqual(call["cwd"], self.dir)
        self.assertEqual(call["argv"][:4], ["claude", "-p", call["argv"][2], "--model"])
        self.assertIn("--json-schema", call["argv"])
        self.assertEqual(call["argv"][call["argv"].index("--tools") + 1], "")

    def test_nothing_pending_calls_no_model(self):
        runner = FakeRunner([])
        self.assertEqual(consolidate.run(self.mem, runner=runner)["applied"], 0)
        self.assertEqual(runner.calls, [])

    def test_the_prompt_shows_each_candidate_with_its_neighbours(self):
        rid = self.record("Tests need Docker running")
        cid = self.propose("Tests need Docker")
        runner = FakeRunner([])
        consolidate.run(self.mem, runner=runner)
        prompt = runner.calls[0]["argv"][2]
        self.assertIn(f"#{cid}", prompt)
        self.assertIn(f"[m:{rid}] Tests need Docker running", prompt)
        self.assertEqual(self.mem.get(rid)["access_count"], 0)


if __name__ == "__main__":
    unittest.main()
