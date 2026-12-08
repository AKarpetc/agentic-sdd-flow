"""Runs the core workflows under a stubbed Workflow runtime (tests/fixtures/workflow-harness.mjs)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

import _paths

HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "workflow-harness.mjs")
SDD = os.path.join(_paths.CORE_ROOT, "workflows", "sdd.js")
ALIAS = os.path.join(_paths.DOTNET_ROOT, "workflows", "dotnet-sdd.js")
ROLES = {"implementer": "pack:impl", "tests": "pack:tests", "reviewer": "pack:rev"}


def finding(fid, file="src/A.cs", line=3, issue="null dereference", severity="important", kind="defect"):
    return {"id": fid, "file": file, "line": line, "severity": severity, "issue": issue, "kind": kind}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ReviewMode(unittest.TestCase):
    def run_workflow(self, script, args, answers):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scenario.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"args": args, "answers": answers}, handle)
            proc = subprocess.run(["node", HARNESS, script, path], capture_output=True, text=True, timeout=60)
        out = json.loads(proc.stdout)
        self.assertNotIn("error", out, out.get("error"))
        return out["result"], out["calls"]

    def args(self, **extra):
        return {"project": "P", "projectDir": "/tmp/p", "taskKey": "PROJ-1", "mode": "review", "base": "b0",
                "head": "h1", "roles": ROLES, **extra}

    def test_the_alias_runs_to_the_end_without_extensions(self):
        result, calls = self.run_workflow(ALIAS, self.args(roles={}), {
            "asf-dotnet:code-reviewer": [{"approved": True, "findings": [], "addressed": []}]})
        self.assertEqual(result["status"], "done")
        self.assertEqual([c["agentType"] for c in calls], ["asf-dotnet:code-reviewer"])

    def test_the_typescript_alias_reviews_with_the_typescript_reviewer(self):
        alias = os.path.join(_paths.TS_ROOT, "workflows", "ts-sdd.js")
        result, calls = self.run_workflow(alias, self.args(roles={}), {
            "asf-typescript:ts-reviewer": [{"approved": True, "findings": [], "addressed": []}]})
        self.assertEqual(result["status"], "done")
        self.assertEqual([c["agentType"] for c in calls], ["asf-typescript:ts-reviewer"])

    def test_the_swift_alias_reviews_with_the_swift_reviewer(self):
        alias = os.path.join(_paths.SWIFT_ROOT, "workflows", "swift-sdd.js")
        result, calls = self.run_workflow(alias, self.args(roles={}), {
            "asf-swift:swift-reviewer": [{"approved": True, "findings": [], "addressed": []}]})
        self.assertEqual(result["status"], "done")
        self.assertEqual([c["agentType"] for c in calls], ["asf-swift:swift-reviewer"])

    def test_extra_reviewers_review_next_to_the_pack_reviewer_and_their_findings_are_verified(self):
        verdict = {"approved": False, "findings": [finding("F1")], "addressed": []}
        extra = {"approved": False, "addressed": [], "findings": [
            finding("F1", issue="Null dereference"),
            finding("F2", file="src/B.cs", line=9, issue="lost update")]}
        result, calls = self.run_workflow(SDD, self.args(extensions={"extraReviewers": ["team-reviewer"]}), {
            "pack:rev": [verdict, {"approved": True, "findings": [], "addressed": [
                {"id": "F1", "addressed": True}, {"id": "X1-F2", "addressed": True}]}],
            "team-reviewer": [extra, {"approved": True, "findings": [], "addressed": []}],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
            "pack:impl": [{"status": "done", "headSha": "h2", "summary": "fixed", "reportPath": "r.md"}],
        })
        reviewers = [c for c in calls if c["agentType"] in ("pack:rev", "team-reviewer")]
        self.assertEqual([c["agentType"] for c in reviewers], ["pack:rev", "team-reviewer", "pack:rev", "team-reviewer"])
        verifications = [c for c in calls if c["agentType"] == "agentic-sdd-flow:findings-verifier"]
        self.assertEqual(len(verifications), 2, "the duplicate F1 is merged, the extra reviewer's F2 is verified")
        self.assertEqual(result["status"], "done", result["rulings"])

    def test_the_merged_verdict_keeps_both_reviewers_ids_apart(self):
        verdict = {"approved": True, "findings": [], "addressed": []}
        extra = {"approved": False, "addressed": [], "findings": [finding("F1", file="src/B.cs", severity="minor",
                                                                          issue="naming", kind="style")]}
        result, _ = self.run_workflow(SDD, self.args(extensions={"extraReviewers": ["team-reviewer"]}), {
            "pack:rev": [verdict], "team-reviewer": [extra]})
        self.assertEqual([f["id"] for f in result["finalVerdict"]["findings"]], ["X1-F1"])
        self.assertFalse(result["finalVerdict"]["approved"])


if __name__ == "__main__":
    unittest.main()
