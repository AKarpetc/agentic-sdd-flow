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


APPROVED = {"approved": True, "findings": [], "addressed": []}


def task(tid, kind="code", depends=None):
    return {"id": tid, "title": "Task %d" % tid, "briefPath": "/tmp/p/brief-%d.md" % tid, "files": ["src/T%d.cs" % tid],
            "kind": kind, "dependsOn": depends or []}


def report(head, path, **extra):
    return {"status": "done", "commits": ["c-" + head], "headSha": head, "files": ["src/A.cs"], "concerns": "",
            "questions": [], "reportPath": path, **extra}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PlanMode(unittest.TestCase):
    run_workflow = ReviewMode.run_workflow

    def args(self, **extra):
        return {"project": "P", "projectDir": "/tmp/p", "taskKey": "PROJ-1", "plan": "/tmp/p/plan.md",
                "skipPlanReview": True, "roles": ROLES, **extra}

    def analysis(self, *tasks):
        return {"baseSha": "b0", "contextPack": "/tmp/p/.superpowers/sdd/context-pack.md", "tasks": list(tasks),
                "conflicts": []}

    def agents(self, calls):
        return [c["agentType"] for c in calls]

    def test_a_task_inherits_the_reports_of_the_tasks_it_depends_on(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2, depends=[1]))],
            "pack:impl": [report("h1", "/tmp/p/r1.md"), report("h2", "/tmp/p/r2.md")],
            "pack:tests": [{"status": "done", "summary": "Passed 3"}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("/tmp/p/r1.md", prompts["impl#2"])
        self.assertNotIn("/tmp/p/r1.md", prompts["impl#1"])
        self.assertEqual(result["range"], "b0..h2")
        self.assertEqual([d["task"] for d in result["done"]], [1, 2])

    def test_a_code_task_is_implemented_tested_and_reviewed_before_the_final_review(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:tests": [{"status": "done", "summary": "Passed 3", "headSha": "h2"}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "tests#1", "review#1.0", "final-review"])
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertEqual(result["range"], "b0..h2")

    def test_a_blocked_task_stops_the_run_before_the_next_task(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:impl": [{**report("h1", "/tmp/p/r1.md"), "status": "blocked", "questions": ["which table?"]}],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["openQuestions"], [{"task": 1, "question": "which table?"}])
        self.assertNotIn("impl#2", [c["label"] for c in calls])
        self.assertNotIn("final-review", [c["label"] for c in calls])

    def test_a_test_only_task_goes_to_the_tests_agent_without_a_per_task_review(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1, kind="tests"))],
            "pack:tests": [{"status": "done", "summary": "Passed 4", "headSha": "h1"}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(self.agents(calls), ["default", "pack:tests", "pack:rev"])
        self.assertEqual([c["label"] for c in calls][-1], "final-review")
        self.assertEqual(result["range"], "b0..h1")


if __name__ == "__main__":
    unittest.main()
