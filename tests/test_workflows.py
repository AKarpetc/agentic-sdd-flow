"""Runs the core workflows under a stubbed Workflow runtime (tests/fixtures/workflow-harness.mjs)."""

import json
import os
import re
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
    def run_workflow(self, script, args, answers, by_label=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "scenario.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"args": args, "answers": answers, "byLabel": by_label or {}}, handle)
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


def task(tid, kind="code", depends=None, files=None):
    return {"id": tid, "title": "Task %d" % tid, "briefPath": "/tmp/p/brief-%d.md" % tid,
            "files": files or ["src/T%d.cs" % tid], "kind": kind, "dependsOn": depends or []}


RED = {"test": "OrdersTests.Rejects_empty_cart", "output": "Failed: expected 400, got 200"}
GREEN = {"test": "OrdersTests.Rejects_empty_cart", "output": "Passed: 1"}


def report(head, path, **extra):
    return {"status": "done", "commits": ["c-" + head], "headSha": head, "files": ["src/A.cs"], "concerns": "",
            "questions": [], "reportPath": path, "red": RED, "green": GREEN, "acIds": ["AC-1"], **extra}


def without(data, *keys):
    return {k: v for k, v in data.items() if k not in keys}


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

    def test_a_red_then_green_report_goes_to_review_without_a_tests_writer(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "review#1.0", "final-review"])
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertEqual(result["range"], "b0..h1")
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("test green before change", prompts["impl#1"])
        self.assertIn(RED["test"], prompts["review#1.0"])
        self.assertIn("red run", prompts["review#1.0"])

    def test_a_report_without_a_red_run_is_recorded_and_still_reviewed(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [without(report("h1", "/tmp/p/r1.md"), "red")],
            "pack:rev": [APPROVED],
        })
        self.assertIn({"task": 1, "stage": "tdd", "status": "no_red_evidence"}, result["rulings"])
        self.assertIn("review#1.0", [c["label"] for c in calls])
        self.assertEqual(result["status"], "done")

    def test_a_test_green_before_the_change_stops_the_run(self):
        stopped = {**without(report("h0", "/tmp/p/r1.md"), "red", "green"), "status": "needs_context",
                   "concerns": "test green before change", "commits": []}
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:impl": [stopped],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertIn({"task": 1, "status": "needs_context", "concerns": "test green before change"}, result["rulings"])
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1"])

    def test_a_report_without_a_green_run_is_diagnosed_and_repaired_by_the_implementer(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [without(report("h1", "/tmp/p/r1.md"), "green"), report("h2", "/tmp/p/r1.md")],
            "agentic-sdd-flow:debugger": [{"rootCause": "wrong branch", "confidence": "high", "evidence": "trace",
                                           "fixBrief": "invert the check", "files": ["src/A.cs"],
                                           "verification": "run OrdersTests"}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "debug#1", "repair#1", "review#1.0", "final-review"])
        self.assertNotIn("pack:tests", self.agents(calls))
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertEqual(result["range"], "b0..h2")
        self.assertFalse([r for r in result["rulings"] if r.get("stage") == "tests"], result["rulings"])

    def test_light_mode_runs_one_task_agent_and_only_the_whole_branch_review(self):
        result, calls = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "final-review"])
        self.assertEqual(result["mode"], "light")
        self.assertEqual(result["status"], "done")

    def test_a_defect_fix_starts_from_a_failing_test(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md"), report("h2", "/tmp/p/r1.md")],
            "pack:rev": [{"approved": False, "findings": [finding("F1")], "addressed": []},
                         {"approved": True, "findings": [], "addressed": [{"id": "F1", "addressed": True}]}],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        })
        fix = [c for c in calls if c["label"] == "fix#1.1"][0]
        self.assertIn("failing test", fix["prompt"])

    def test_the_core_implementer_is_the_fallback_and_gap_tests_can_stand_in_for_tests(self):
        roles = {"reviewer": "pack:rev", "gapTests": "pack:gap"}
        result, calls = self.run_workflow(SDD, self.args(roles=roles), {
            "default": [self.analysis(task(1))],
            "agentic-sdd-flow:implementer": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result)
        self.assertEqual(self.agents(calls)[1], "agentic-sdd-flow:implementer")

    def test_a_run_without_a_tests_or_gap_tests_agent_is_blocked(self):
        result, calls = self.run_workflow(SDD, self.args(roles={"reviewer": "pack:rev"}), {})
        self.assertEqual(result["status"], "blocked")
        self.assertIn("tests or gapTests", result["openQuestions"][0])
        self.assertEqual(calls, [])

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

    def test_light_mode_hands_a_task_report_to_its_dependants(self):
        _, calls = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1), task(2, depends=[1]))],
            "pack:impl": [report("h1", "/tmp/p/r1.md"), report("h2", "/tmp/p/r2.md")],
            "pack:rev": [APPROVED],
        })
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("/tmp/p/r1.md", prompts["impl#2"])

    def test_report_and_diagnosis_files_live_in_the_main_checkout(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [without(report("h1", "/tmp/p/r1.md"), "green"), report("h2", "/tmp/p/r1.md")],
            "agentic-sdd-flow:debugger": [{"rootCause": "x", "confidence": "high", "evidence": "e", "fixBrief": "f",
                                           "files": ["src/A.cs"], "verification": "v"}],
            "pack:rev": [APPROVED],
        })
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("/tmp/p/.superpowers/sdd/task-1-report.md", prompts["impl#1"])
        self.assertIn("/tmp/p/.superpowers/sdd/task-1-diagnosis.md", prompts["debug#1"])

def labels_of(calls, tid):
    """Labels of the dispatches made for one task: impl#1, review#1.0, verify#1.0, fix#1.1, …"""
    pattern = re.compile(r"#%d(\.|\+|$)" % tid)
    return [c["label"] for c in calls if pattern.search(c["label"])]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class RunState(unittest.TestCase):
    """The result carries what the session needs for run-state.json, and a resume skips approved work."""

    run_workflow = ReviewMode.run_workflow
    args = PlanMode.args
    analysis = PlanMode.analysis

    def chain(self):
        return [task(1), task(2, depends=[1]), task(3, depends=[2])]

    def test_a_stopped_run_reports_each_task_with_its_status_and_commits(self):
        result, _ = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(*self.chain())],
            "pack:rev": [APPROVED],
        }, by_label={
            "impl#1": [report("h1", "/tmp/p/r1.md")],
            "impl#2": [{**report("h2", "/tmp/p/r2.md"), "status": "blocked", "questions": ["which table?"],
                        "commits": []}],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["tasks"], [
            {"id": 1, "status": "approved", "commits": ["c-h1"]},
            {"id": 2, "status": "blocked", "commits": []},
            {"id": 3, "status": "skipped", "commits": []},
        ])
        self.assertEqual(result["head"], "h1")
        self.assertEqual(result["route"], "standard")
        self.assertEqual(result["openFindings"], [])
        self.assertEqual(result["waves"], [[1], [2]])

    def test_a_resume_dispatches_nothing_for_an_approved_task(self):
        resume = {"approved": [{"id": 1, "commits": ["c-h1"]}], "head": "h1"}
        result, calls = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis(*self.chain()), "baseSha": "h1", "resumeMissing": []}],
            "pack:rev": [APPROVED],
        }, by_label={
            "impl#2": [report("h2", "/tmp/p/.superpowers/sdd/task-2-report.md")],
            "impl#3": [report("h3", "/tmp/p/.superpowers/sdd/task-3-report.md")],
        })
        self.assertEqual(labels_of(calls, 1), [])
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("c-h1", prompts["analyze"])
        self.assertIn("patch-id", prompts["analyze"])
        self.assertIn("/tmp/p/.superpowers/sdd/task-1-report.md", prompts["impl#2"])
        self.assertEqual([t["status"] for t in result["tasks"]], ["approved", "approved", "approved"])
        self.assertEqual(result["tasks"][0]["commits"], ["c-h1"])
        self.assertEqual(result["waves"], [[2], [3]])

    def test_a_resume_whose_approved_commits_are_gone_is_blocked_naming_the_task(self):
        resume = {"approved": [{"id": 1, "commits": ["c-h1"]}], "head": "h1"}
        result, calls = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis(*self.chain()), "resumeMissing": [1]}],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual([c["label"] for c in calls], ["analyze"])
        self.assertEqual(result["openQuestions"][0]["task"], 1)
        self.assertIn("c-h1", result["openQuestions"][0]["question"])
        self.assertEqual(result["tasks"][0]["status"], "blocked")



if __name__ == "__main__":
    unittest.main()
