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

    def test_the_typescript_alias_reviews_with_the_typescript_reviewer(self):
        alias = os.path.join(_paths.TS_ROOT, "workflows", "ts-sdd.js")
        result, calls = self.run_workflow(alias, self.args(roles={}), {
            "asf-typescript:ts-reviewer": [{"approved": True, "findings": [], "addressed": []}]})
        self.assertEqual(result["status"], "done")
        self.assertEqual([c["agentType"] for c in calls], ["asf-typescript:ts-reviewer"])

    def test_the_python_alias_reviews_with_the_python_reviewer(self):
        alias = os.path.join(_paths.PY_ROOT, "workflows", "py-sdd.js")
        result, calls = self.run_workflow(alias, self.args(roles={}), {
            "asf-python:py-reviewer": [{"approved": True, "findings": [], "addressed": []}]})
        self.assertEqual(result["status"], "done")
        self.assertEqual([c["agentType"] for c in calls], ["asf-python:py-reviewer"])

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


APPROVED = {"approved": True, "findings": [], "addressed": []}


def task(tid, kind="code", depends=None, files=None):
    return {"id": tid, "title": "Task %d" % tid, "briefPath": "/tmp/p/brief-%d.md" % tid,
            "files": files or ["src/T%d.cs" % tid], "kind": kind, "dependsOn": depends or []}


RED = {"test": "OrdersTests.Rejects_empty_cart", "output": "Failed: expected 400, got 200", "passed": False}
GREEN = {"test": "OrdersTests.Rejects_empty_cart", "output": "Passed: 1", "passed": True}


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
            "default": [self.analysis(task(1), task(2, depends=[1]))],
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

    def test_a_green_run_counts_only_when_the_agent_says_it_passed(self):
        failing = {**report("h1", "/tmp/p/r1.md"), "green": {**GREEN, "output": "Failed: 1", "passed": False}}
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [failing, report("h2", "/tmp/p/r1.md")],
            "agentic-sdd-flow:debugger": [{"rootCause": "x", "confidence": "high", "evidence": "e", "fixBrief": "f",
                                           "files": ["src/A.cs"], "verification": "v"}],
            "pack:rev": [APPROVED],
        })
        self.assertIn("debug#1", [c["label"] for c in calls])
        self.assertIn("passed", [c["prompt"] for c in calls if c["label"] == "impl#1"][0])

    def test_a_task_never_seen_green_is_unstable_not_approved(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [without(report("h1", "/tmp/p/r1.md"), "green")],
            "agentic-sdd-flow:debugger": [{"rootCause": "unknown", "confidence": "low", "evidence": "e",
                                           "fixBrief": "", "files": [], "verification": ""}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "unstable", result["rulings"])
        self.assertEqual(result["tasks"][0]["status"], "unstable")
        self.assertEqual(result["done"], [])
        self.assertEqual([f["task"] for f in result["openFindings"]], [1])
        self.assertIn("final-review", [c["label"] for c in calls])

    def test_a_test_only_task_the_tests_agent_could_not_get_green_is_unstable(self):
        result, _ = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1, kind="tests"))],
            "pack:tests": [{"status": "blocked", "summary": "Failed 2"}],
            "agentic-sdd-flow:debugger": [None],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "unstable", result["rulings"])
        self.assertEqual(result["done"], [])

    def test_a_stop_without_questions_asks_about_its_concerns(self):
        stopped = {**without(report("h0", "/tmp/p/r1.md"), "red", "green"), "status": "needs_context",
                   "concerns": "test green before change", "commits": []}
        result, _ = self.run_workflow(SDD, self.args(), {"default": [self.analysis(task(1))], "pack:impl": [stopped]})
        self.assertEqual(result["openQuestions"], [{"task": 1, "question": "test green before change"}])
        result, _ = self.run_workflow(SDD, self.args(), {"default": [self.analysis(task(1))], "pack:impl": [None]})
        self.assertEqual(len(result["openQuestions"]), 1)
        self.assertIn("no report", result["openQuestions"][0]["question"])

    def test_light_and_standard_final_findings_are_verified_before_the_fix_wave(self):
        final = {"approved": False, "addressed": [], "findings": [finding("F9", file="src/B.cs"),
                                                                  finding("F8", file="src/C.cs", issue="lost update")]}
        for mode in ("light", "standard"):
            with self.subTest(mode):
                result, calls = self.run_workflow(SDD, self.args(mode=mode), {
                    "default": [self.analysis(task(1))],
                    "pack:impl": [report("h1", "/tmp/p/r1.md")],
                    "pack:rev": [APPROVED],
                    "agentic-sdd-flow:findings-verifier": [{"real": False, "confidence": "high", "evidence": "guarded"},
                                                           {"real": True, "confidence": "high", "evidence": "seen"}],
                }, by_label={"final-review": [final],
                             "final-rereview": [{"approved": True, "findings": [], "addressed": [{"id": "F8", "addressed": True}]}],
                             "final-fix": [report("h2", "/tmp/p/r1.md")]})
                labels = [c["label"] for c in calls]
                self.assertLess(labels.index("verify#final"), labels.index("final-fix"))
                fix = [c["prompt"] for c in calls if c["label"] == "final-fix"][0]
                self.assertNotIn("[F9]", fix)
                self.assertIn("[F8]", fix)
                self.assertEqual(result["status"], "done", result["rulings"])

    def test_every_verifier_verdict_is_in_the_result_with_the_reviewer_that_raised_it(self):
        final = {"approved": False, "addressed": [], "findings": [finding("F9", file="src/B.cs"),
                                                                  finding("F8", file="src/C.cs", issue="lost update")]}
        result, _ = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
            "agentic-sdd-flow:findings-verifier": [{"real": False, "confidence": "high", "evidence": "guarded"},
                                                   {"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={"final-review": [final],
                     "final-rereview": [{"approved": True, "findings": [], "addressed": [{"id": "F8", "addressed": True}]}],
                     "final-fix": [report("h2", "/tmp/p/r1.md")]})
        self.assertEqual(result["verified"], [
            {"file": "src/B.cs", "summary": "null dereference", "kind": "defect", "severity": "important",
             "verdict": "noise", "role": "pack:rev", "evidence": "guarded"},
            {"file": "src/C.cs", "summary": "lost update", "kind": "defect", "severity": "important",
             "verdict": "real", "role": "pack:rev", "evidence": "seen"}])

    def test_a_verifier_that_returns_nothing_leaves_no_verdict_for_the_memory(self):
        final = {"approved": False, "addressed": [], "findings": [finding("F9", file="src/B.cs")]}
        result, _ = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED],
            "agentic-sdd-flow:findings-verifier": [None],
        }, by_label={"final-review": [final]})
        self.assertEqual(result["verified"], [])
        self.assertIn("verifier returned nothing", json.dumps(result["rulings"]))

    def test_analyze_reuses_the_cached_repository_map_and_saves_it(self):
        _, calls = self.run_workflow(SDD, self.args(mode="light", coreRoot="/core"), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        prompt = [c["prompt"] for c in calls if c["label"] == "analyze"][0]
        self.assertIn("/core/bin/map-cache.py find --project-dir /tmp/p", prompt)
        self.assertIn("/core/bin/map-cache.py save --project-dir /tmp/p", prompt)
        self.assertIn("<!-- repo-map:begin -->", prompt)
        self.assertIn('"fresh"', prompt)
        _, calls = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertNotIn("map-cache", [c["prompt"] for c in calls if c["label"] == "analyze"][0])

    def test_analyze_puts_the_repository_memory_into_the_context_pack(self):
        _, calls = self.run_workflow(SDD, self.args(mode="light", coreRoot="/core"), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        prompt = [c["prompt"] for c in calls if c["label"] == "analyze"][0]
        self.assertIn("/core/bin/asf-hub memory recall --k 8 '", prompt)
        self.assertIn("**Memory**", prompt)
        _, calls = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertNotIn("memory recall", [c["prompt"] for c in calls if c["label"] == "analyze"][0])

    def test_every_final_defect_and_serious_convention_finding_is_verified_and_only_minor_style_skips_it(self):
        final = {"approved": False, "addressed": [], "findings": [
            finding("F1", file="src/A.cs"),
            finding("F2", file="src/B.cs", issue="IOptions<T> injected", kind="convention"),
            finding("F3", file="src/C.cs", issue="off-by-one in a log line", severity="minor"),
            finding("F4", file="src/D.cs", issue="naming", severity="minor", kind="style"),
            finding("F5", file="src/E.cs", issue="brace style", severity="minor", kind="convention")]}
        result, calls = self.run_workflow(SDD, self.args(mode="light"), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={"final-review": [final], "final-fix": [report("h2", "/tmp/p/r1.md")],
                     "final-rereview": [{"approved": True, "findings": [], "addressed": [
                         {"id": i, "addressed": True} for i in ("F1", "F2", "F3")]}]})
        verified = {json.loads(re.search(r"Verify this finding: (\{.*?\})\n", c["prompt"]).group(1))["id"]: c["model"]
                    for c in calls if c["label"] == "verify#final"}
        self.assertEqual(verified, {"F1": None, "F2": "sonnet", "F3": "sonnet"})
        self.assertEqual(sorted(d["id"] for d in result["deferred"]), ["F4", "F5"])
        self.assertEqual(result["status"], "done", result["rulings"])

    def test_the_final_review_gets_the_per_task_noise_and_a_re_raised_one_meets_the_earlier_verdict(self):
        dismissed = "guarded by the caller at src/B.cs:9"
        for raised in (finding("T1-F1", issue="null check missing"),
                       finding("F7", issue="null check missing", severity="minor", kind="style")):
            with self.subTest(raised=raised["id"]):
                result, calls = self.run_workflow(SDD, self.args(), {
                    "default": [self.analysis(task(1))],
                    "pack:impl": [report("h1", "/tmp/p/r1.md")],
                }, by_label={
                    "review#1.0": [{"approved": False, "findings": [finding("F1")], "addressed": []}],
                    "verify#1.0": [{"real": False, "confidence": "high", "evidence": dismissed}],
                    "final-review": [{"approved": False, "findings": [raised], "addressed": []}],
                    "verify#final": [{"real": False, "confidence": "high", "evidence": "still guarded"}],
                })
                final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
                self.assertIn("[T1-F1] src/A.cs:3", final)
                self.assertIn("null dereference", final)
                self.assertIn(dismissed, final)
                self.assertIn("not real", final)
                verify = [c["prompt"] for c in calls if c["label"] == "verify#final"]
                self.assertEqual(len(verify), 1)
                self.assertIn(dismissed, verify[0])
                self.assertEqual(result["status"], "done", result["rulings"])

    def test_a_final_finding_the_tasks_never_dismissed_gets_the_plain_verifier_prompt(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
        }, by_label={
            "review#1.0": [APPROVED],
            "final-review": [{"approved": False, "findings": [finding("F2", file="src/C.cs")], "addressed": []}],
            "verify#final": [{"real": False, "confidence": "high", "evidence": "no"}],
        })
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertNotIn("judged these findings not real", final)
        verify = [c["prompt"] for c in calls if c["label"] == "verify#final"][0]
        self.assertNotIn("earlier", verify)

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
            "default": [self.analysis(task(1), task(2, depends=[1]))],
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


def tagged_report(head, path, **extra):
    """A report whose AC-1 test carries its tag."""
    return report(head, path, acTests=[{"id": "AC-1", "test": GREEN["test"]}], **extra)


RISK = {"contract": ["**/*.proto", "**/*Contracts*/**"], "migration": ["**/Migrations/**", "**/*.sql"],
        "store": ["**/Entities/**"], "publicEntry": ["**/Controllers/**"], "infra": ["**/Dockerfile", ".gitlab-ci.yml"]}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ReviewSkip(unittest.TestCase):
    """A small, test-first, green task without a risky file leaves its review to the whole-branch review."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis

    def args(self, **extra):
        return PlanMode.args(self, risk=RISK, **extra)

    def run_one(self, files=None, impl=None, ac_ids=("AC-1",), **extra):
        return self.run_workflow(SDD, self.args(**extra), {
            "default": [self.analysis({**task(1, files=files), "acIds": list(ac_ids)})],
            "pack:impl": impl or [tagged_report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })

    def test_a_small_green_task_skips_its_review_and_the_final_review_covers_it(self):
        result, calls = self.run_one(files=["src/Orders/OrderTotal.cs", "tests/OrderTotalTests.cs"])
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "final-review"])
        skipped = [r for r in result["rulings"] if r.get("stage") == "review"]
        self.assertEqual(len(skipped), 1, result["rulings"])
        self.assertEqual({k: skipped[0][k] for k in ("task", "stage", "status")},
                         {"task": 1, "stage": "review", "status": "skipped"})
        self.assertTrue(skipped[0]["reason"])
        self.assertEqual([d["task"] for d in result["done"]], [1])
        self.assertEqual(result["tasks"][0]["status"], "approved")
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("task 1", final.lower())
        self.assertIn("skipped the per-task review", final)
        self.assertIn("/tmp/p/brief-1.md", final)
        self.assertIn("/tmp/p/r1.md", final)
        final_call = [c for c in calls if c["label"] == "final-review"][0]
        self.assertEqual((final_call["model"], final_call["effort"]), (None, None))
        self.assertEqual(result["status"], "done")

    def test_the_final_review_stays_on_the_session_model_whatever_args_models_says(self):
        _, calls = self.run_one(models={"reviewer": "sonnet"})
        final = [c for c in calls if c["label"] == "final-review"][0]
        self.assertEqual((final["model"], final["effort"]), (None, None))

    def test_a_public_entry_file_keeps_the_review(self):
        _, calls = self.run_one(files=["src/Controllers/OrdersController.cs"])
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_an_ac_id_without_a_tagged_test_in_the_report_keeps_the_review(self):
        for ac_ids, impl in (
                (("AC-1", "AC-2"), tagged_report("h1", "/tmp/p/r1.md")),
                (("AC-1",), report("h1", "/tmp/p/r1.md")),
                (("AC-1",), {**tagged_report("h1", "/tmp/p/r1.md"), "acTests": [{"id": "AC-1", "test": ""}]}),
                ((), {**tagged_report("h1", "/tmp/p/r1.md"), "acIds": ["AC-3"]})):
            with self.subTest(ac_ids=ac_ids):
                _, calls = self.run_one(ac_ids=ac_ids, impl=[impl])
                self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_a_process_criterion_needs_no_tagged_test_for_the_skip(self):
        result, calls = self.run_workflow(SDD, self.args(spec=SPEC), {
            "default": [{**self.analysis({**task(1), "acIds": ["AC-1", "AC-9"]}), "acIds": ["AC-1", "AC-9"],
                         "processAcIds": ["AC-9"]}],
            "pack:impl": [{**tagged_report("h1", "/tmp/p/r1.md"), "acIds": ["AC-1", "AC-9"]}],
            "pack:rev": [APPROVED],
        })
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "final-review"])
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("(process)", prompts["analyze"])
        self.assertIn("processAcIds", prompts["analyze"])
        self.assertIn("Acceptance criteria this task implements: AC-1.", prompts["impl#1"])
        self.assertIn("AC-9 is a process criterion", prompts["impl#1"])

    def test_a_process_id_the_analysis_did_not_mark_still_needs_its_tagged_test(self):
        _, calls = self.run_one(ac_ids=("AC-1", "AC-9"))
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_a_report_with_only_deviations_skips_and_the_final_review_lists_them(self):
        deviation = "the spec requires 409 for a shipped order where the plan said 400; followed the spec"
        result, calls = self.run_one(impl=[{**tagged_report("h1", "/tmp/p/r1.md"), "deviations": deviation}])
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "final-review"])
        self.assertEqual(result["status"], "done", result["rulings"])
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("task 1: " + deviation, final)
        self.assertIn("deviations", [c["prompt"] for c in calls if c["label"] == "impl#1"][0])

    def test_a_reviewed_task_hands_its_deviations_to_the_final_review_too(self):
        deviation = "kept the old route name the consumer note pins"
        _, calls = self.run_one(files=["src/Controllers/OrdersController.cs"],
                                impl=[{**tagged_report("h1", "/tmp/p/r1.md"), "deviations": deviation}])
        self.assertIn("review#1.0", [c["label"] for c in calls])
        self.assertIn("task 1: " + deviation, [c["prompt"] for c in calls if c["label"] == "final-review"][0])

    def test_a_report_with_concerns_and_deviations_keeps_the_review(self):
        _, calls = self.run_one(impl=[{**tagged_report("h1", "/tmp/p/r1.md"), "deviations": "renamed a helper",
                                       "concerns": "the retry window is untested"}])
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_a_report_with_concerns_keeps_the_review(self):
        _, calls = self.run_one(impl=[{**tagged_report("h1", "/tmp/p/r1.md"), "concerns": "the fixture is shared"}])
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_the_implementer_is_asked_for_its_tagged_tests(self):
        _, calls = self.run_one()
        self.assertIn("acTests", [c["prompt"] for c in calls if c["label"] == "impl#1"][0])

    def test_a_file_matching_a_contract_migration_store_or_infra_glob_keeps_the_review(self):
        for path in ("src/Api/orders.proto", "src/Orders.Contracts/OrderDto.cs", "db/Migrations/001_Add.cs",
                     "db/seed.sql", "src/Entities/Order.cs", "Dockerfile", "svc/.gitlab-ci.yml"):
            with self.subTest(path):
                _, calls = self.run_one(files=[path])
                self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_more_than_five_files_keep_the_review(self):
        _, calls = self.run_one(files=["src/F%d.cs" % i for i in range(6)])
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_a_task_without_red_evidence_keeps_the_review(self):
        _, calls = self.run_one(impl=[without(report("h1", "/tmp/p/r1.md"), "red")])
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_a_task_with_concerns_or_a_repaired_green_keeps_the_review(self):
        concerned = {**report("h1", "/tmp/p/r1.md"), "status": "done_with_concerns", "concerns": "slow test"}
        _, calls = self.run_one(impl=[concerned])
        self.assertIn("review#1.0", [c["label"] for c in calls])
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [without(report("h1", "/tmp/p/r1.md"), "green"), report("h2", "/tmp/p/r1.md")],
            "agentic-sdd-flow:debugger": [{"rootCause": "x", "confidence": "high", "evidence": "e", "fixBrief": "f",
                                           "files": ["src/A.cs"], "verification": "v"}],
            "pack:rev": [APPROVED],
        })
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_task_review_always_and_a_run_without_risk_globs_keep_the_review(self):
        _, calls = self.run_one(taskReview="always")
        self.assertIn("review#1.0", [c["label"] for c in calls])
        _, calls = self.run_workflow(SDD, PlanMode.args(self), {
            "default": [self.analysis(task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertIn("review#1.0", [c["label"] for c in calls])

    def test_five_small_green_tasks_with_one_gate_gap_take_ten_dispatches(self):
        survivor = {**GATE_PASS, "mutation": "fail", "survivors": [{"file": "src/T3.cs", "line": 9}]}
        result, calls = self.run_workflow(SDD, self.args(roles={**ROLES, "gapTests": "pack:gap"}, commands=COMMANDS,
                                                         packRoot="/pack"), {
            "default": [self.analysis(*[task(i) for i in range(1, 6)])],
            "pack:impl": [tagged_report("h%d" % i, "/tmp/p/r%d.md" % i) for i in range(1, 6)],
            "pack:rev": [APPROVED],
        }, by_label={"gates": [survivor], "gap-tests": [{"status": "done", "summary": "Passed 9", "headSha": "h6"}],
                     "gates.rerun": [GATE_PASS]})
        self.assertEqual([(c["label"], c["model"]) for c in calls], [
            ("analyze", "sonnet"), ("impl#1", None), ("impl#2", None), ("impl#3", None), ("impl#4", None),
            ("impl#5", None), ("gates", "sonnet"), ("gap-tests", None), ("gates.rerun", "sonnet"),
            ("final-review", None)])
        self.assertEqual(result["waves"], [[1], [2], [3], [4], [5]])
        self.assertEqual(result["status"], "done", result["rulings"])

    def test_the_changed_files_the_report_names_count_too(self):
        risky = {**report("h1", "/tmp/p/r1.md"), "files": ["src/T1.cs", "src/Entities/Order.cs"]}
        _, calls = self.run_one(impl=[risky])
        self.assertIn("review#1.0", [c["label"] for c in calls])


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
        self.assertEqual(result["tasks"][0], {"id": 1, "status": "approved", "commits": ["c-h1"], "missing": True})
        self.assertEqual(result["done"], [])

    def test_a_fix_round_is_re_reviewed_on_its_own_diff(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:rev": [{"approved": False, "findings": [finding("F1")], "addressed": []},
                         {"approved": True, "findings": [], "addressed": [{"id": "F1", "addressed": True}]}],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={"impl#1": [report("h1", "/tmp/p/r1.md")], "fix#1.1": [report("h2", "/tmp/p/r1.md")]})
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("/tmp/p/plan.md b0 h1", prompts["review#1.0"])
        self.assertIn("/tmp/p/plan.md h1 h2", prompts["review#1.1"])

    def test_an_early_stop_of_a_resumed_run_keeps_its_base(self):
        resume = {"approved": [{"id": 1, "commits": ["c-h1"]}], "head": "h1", "base": "b0"}
        rejected = {"approved": False, "summary": "s", "findings": [
            {"id": "P1", "severity": "important", "area": "order", "issue": "task 2 needs a migration", "task": 2}]}
        result, _ = self.run_workflow(SDD, self.args(resume=resume, skipPlanReview=False), {
            "default": [{**self.analysis(*self.chain()), "baseSha": "h1", "resumeMissing": []}],
            "agentic-sdd-flow:plan-reviewer": [rejected],
        })
        self.assertEqual(result["status"], "plan_rejected")
        self.assertEqual(result["range"], "b0..h1")
        result, _ = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis(*self.chain()), "baseSha": "h1", "resumeMissing": [1]}]})
        self.assertEqual(result["range"], "b0..h1")

    def test_resumed_commits_are_checked_by_their_sha_only(self):
        resume = {"approved": [{"id": 1, "commits": ["c1a2b3c PROJ-1: Add the order total"]}], "head": "h1"}
        _, calls = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis(*self.chain()), "baseSha": "h1", "resumeMissing": []}],
            "pack:impl": [report("h2", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        })
        analyze = [c["prompt"] for c in calls if c["label"] == "analyze"][0]
        self.assertIn("task 1: c1a2b3c.", analyze)
        self.assertNotIn("Add the order total", analyze)

    def test_a_resumed_task_applies_the_patch_its_stopped_run_left(self):
        patch = "/tmp/p/.superpowers/sdd/task-2.patch"
        resume = {"approved": [{"id": 1, "commits": ["c-h1"]}], "head": "h1", "patches": {"2": patch}}
        result, calls = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis(*self.chain()), "baseSha": "h1", "resumeMissing": []}],
            "pack:impl": [report("h2", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        })
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn(patch, prompts["impl#2"])
        self.assertIn("Apply it first", prompts["impl#2"])
        self.assertNotIn(patch, prompts["impl#3"])
        self.assertEqual([d["task"] for d in result["done"]], [1, 2, 3])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Waves(unittest.TestCase):
    """Independent tasks run together, each in its own worktree, and land on the branch in plan order."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis

    def args(self, **extra):
        return PlanMode.args(self, **{"waves": "always", **extra})

    def integration(self, head, integrated, rerun=(), patches=None, commits=None):
        return {"head": head, "integrated": list(integrated), "rerun": list(rerun), "patches": patches or {},
                "commits": commits or {}}

    def test_tasks_sharing_a_file_run_in_different_waves(self):
        tasks = [task(1, files=["src/Order.cs"]), task(2), task(3, files=["src/Order.cs"])]
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(*tasks)],
            "pack:rev": [APPROVED],
        }, by_label={
            "impl#1": [report("w1", "/tmp/p/.superpowers/sdd/task-1-report.md")],
            "impl#2": [report("w2", "/tmp/p/.superpowers/sdd/task-2-report.md")],
            "integrate#1,2": [self.integration("h2", [1, 2], commits={"1": ["i1"], "2": ["i2"]})],
            "impl#3": [report("h3", "/tmp/p/.superpowers/sdd/task-3-report.md")],
        })
        self.assertEqual(result["waves"], [[1, 2], [3]])
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("git -C /tmp/p worktree add /tmp/p/.asf/wt/t1 -b asf/PROJ-1/t1 b0", prompts["impl#1"])
        self.assertIn("info/exclude", prompts["impl#1"])
        self.assertIn("Working directory: /tmp/p/.asf/wt/t2", prompts["impl#2"])
        self.assertIn("/tmp/p/.superpowers/sdd/task-2-report.md", prompts["impl#2"])
        self.assertIn("/tmp/p/.asf/wt/t1", prompts["review#1.0"])
        integrate = prompts["integrate#1,2"]
        self.assertLess(integrate.index("asf/PROJ-1/t1"), integrate.index("asf/PROJ-1/t2"))
        self.assertIn("cherry-pick", integrate)
        self.assertIn("worktree remove", integrate)
        self.assertNotIn("worktree", prompts["impl#3"])
        self.assertIn("Working directory: /tmp/p.", prompts["impl#3"])
        labels = [c["label"] for c in calls]
        self.assertLess(labels.index("integrate#1,2"), labels.index("impl#3"))
        self.assertEqual([t["commits"] for t in result["tasks"]], [["i1"], ["i2"], ["c-h3"]])
        self.assertEqual(result["range"], "b0..h3")

    def test_a_dependency_moves_a_task_to_a_later_wave(self):
        tasks = [task(1), task(2, depends=[1]), task(3)]
        result, _ = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(*tasks)],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        }, by_label={"integrate#2,3": [self.integration("h3", [2, 3])]})
        self.assertEqual(result["waves"], [[1], [2, 3]])

    def test_the_wave_size_is_the_smaller_of_the_run_and_the_pack_limit(self):
        result, _ = self.run_workflow(SDD, self.args(maxParallel=3, packMaxParallel=2), {
            "default": [self.analysis(task(1), task(2), task(3))],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        }, by_label={"integrate#1,2": [self.integration("h2", [1, 2])]})
        self.assertEqual(result["waves"], [[1, 2], [3]])

    def test_a_task_that_does_not_integrate_reruns_alone_on_the_new_head(self):
        patch = "/tmp/p/.superpowers/sdd/task-2.patch"
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:rev": [APPROVED],
        }, by_label={
            "impl#1": [report("w1", "/tmp/p/r1.md")],
            "impl#2": [report("w2", "/tmp/p/r2.md"), report("h2", "/tmp/p/r2.md")],
            "integrate#1,2": [self.integration("h1", [1], rerun=[2], patches={"2": patch}, commits={"1": ["i1"]})],
        })
        self.assertEqual(result["waves"], [[1, 2], [2]])
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertIn({"task": 2, "stage": "integrate", "status": "rerun", "patch": patch}, result["rulings"])
        impl2 = [c["prompt"] for c in calls if c["label"] == "impl#2"]
        self.assertEqual(len(impl2), 2)
        self.assertIn(patch, impl2[1])
        self.assertIn("Working directory: /tmp/p.", impl2[1])
        self.assertEqual(result["tasks"][1], {"id": 2, "status": "approved", "commits": ["c-h2"], "patch": patch})
        self.assertEqual([d["task"] for d in result["done"]], [1, 2])
        self.assertEqual(result["range"], "b0..h2")

    def test_a_run_that_stops_mid_wave_still_integrates_and_removes_the_worktrees(self):
        patch = "/tmp/p/.superpowers/sdd/task-2.patch"
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2), task(3, depends=[2]))],
            "pack:rev": [APPROVED],
        }, by_label={
            "impl#1": [report("w1", "/tmp/p/r1.md")],
            "impl#2": [{**report("w2", "/tmp/p/r2.md"), "status": "blocked", "questions": ["which table?"]}],
            "integrate#1,2": [self.integration("h1", [1], patches={"2": patch}, commits={"1": ["i1"]})],
        })
        labels = [c["label"] for c in calls]
        self.assertIn("integrate#1,2", labels)
        self.assertNotIn("impl#3", labels)
        self.assertNotIn("final-review", labels)
        integrate = [c["prompt"] for c in calls if c["label"] == "integrate#1,2"][0]
        self.assertIn("worktree remove", integrate)
        self.assertIn("format-patch", integrate)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["tasks"], [
            {"id": 1, "status": "approved", "commits": ["i1"]},
            {"id": 2, "status": "blocked", "commits": [], "patch": patch},
            {"id": 3, "status": "skipped", "commits": []},
        ])
        self.assertEqual(result["head"], "h1")

    def test_a_task_never_joins_a_wave_holding_a_task_that_depends_on_it(self):
        result, _ = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1, depends=[2]), task(2))],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["waves"], [[1], [2]])

    def test_test_and_verify_tasks_never_share_a_wave_with_earlier_tasks(self):
        tasks = [task(1), task(2), task(3, kind="verify", files=[]), task(4, kind="tests", files=["tests/T4.cs"])]
        result, _ = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(*tasks)],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:tests": [{"status": "done", "summary": "Passed 3", "headSha": "h3"}],
            "pack:rev": [APPROVED],
        }, by_label={"integrate#1,2": [self.integration("h2", [1, 2])]})
        self.assertEqual(result["waves"], [[1, 2], [3], [4]])

    def test_the_integrator_lands_a_task_without_commits_as_integrated(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        }, by_label={"integrate#1,2": [self.integration("h2", [1, 2])]})
        integrate = [c["prompt"] for c in calls if c["label"] == "integrate#1,2"][0]
        self.assertIn("rev-list --count b0..<branch>", integrate)
        self.assertIn('integrated with commits["<id>"] = []', integrate)

    def test_a_worktree_task_maps_the_context_pack_to_its_worktree_and_commits_there(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:impl": [without(report("w1", "/tmp/p/r1.md"), "green"), report("w2", "/tmp/p/r1.md"),
                          report("w3", "/tmp/p/r1.md")],
            "agentic-sdd-flow:debugger": [{"rootCause": "x", "confidence": "high", "evidence": "e", "fixBrief": "f",
                                           "files": ["src/A.cs"], "verification": "v"}],
            "pack:rev": [{"approved": False, "findings": [finding("F1")], "addressed": []},
                         {"approved": True, "findings": [], "addressed": [{"id": "F1", "addressed": True}]}],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={"impl#2": [report("w2", "/tmp/p/r2.md")], "review#2.0": [APPROVED],
                     "integrate#1,2": [self.integration("h2", [1, 2])]})
        prompts = {c["label"]: c["prompt"] for c in calls}
        for label in ("impl#1", "debug#1", "review#1.0", "verify#1.0"):
            self.assertIn("maps to /tmp/p/.asf/wt/t1", prompts[label], label)
        for label in ("repair#1", "fix#1.1"):
            self.assertIn("Commit on asf/PROJ-1/t1", prompts[label], label)
            self.assertIn("Write only inside /tmp/p/.asf/wt/t1", prompts[label], label)
        self.assertNotIn("maps to", prompts["final-review"])

    def test_a_project_below_the_repository_root_works_in_the_same_folder_of_its_worktree(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [{**self.analysis(task(1), task(2)), "projectRel": "services/orders"}],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        }, by_label={"integrate#1,2": [self.integration("h2", [1, 2])]})
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("worktree add /tmp/p/.asf/wt/t1 -b asf/PROJ-1/t1 b0", prompts["impl#1"])
        self.assertIn("Working directory: /tmp/p/.asf/wt/t1/services/orders.", prompts["impl#1"])
        self.assertIn("worktree /tmp/p/.asf/wt/t1\n", prompts["integrate#1,2"])
        self.assertIn("projectRel", prompts["analyze"])
        self.assertEqual(result["status"], "done", result["rulings"])

    def test_a_retry_after_a_silent_task_agent_sets_up_the_worktree_again(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:rev": [APPROVED],
        }, by_label={"impl#1": [None, report("w1", "/tmp/p/r1.md")], "impl#2": [report("w2", "/tmp/p/r2.md")],
                     "integrate#1,2": [self.integration("h2", [1, 2])]})
        impl1 = [c["prompt"] for c in calls if c["label"] == "impl#1"]
        self.assertEqual(["worktree add" in p for p in impl1], [True, True])
        self.assertNotIn("escalate_model", impl1[1])

    def test_a_retry_after_escalate_model_reuses_the_worktree(self):
        _, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1), task(2))],
            "pack:rev": [APPROVED],
        }, by_label={"impl#1": [{**report("w0", "/tmp/p/r1.md"), "status": "escalate_model"}, report("w1", "/tmp/p/r1.md")],
                     "impl#2": [report("w2", "/tmp/p/r2.md")], "integrate#1,2": [self.integration("h2", [1, 2])]})
        impl1 = [c["prompt"] for c in calls if c["label"] == "impl#1"]
        self.assertEqual(["worktree add" in p for p in impl1], [True, False])
        self.assertIn("escalate_model", impl1[1])

    def test_one_task_waves_never_mention_worktrees(self):
        result, calls = self.run_workflow(SDD, self.args(maxParallel=1), {
            "default": [self.analysis(task(1), task(2))],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["waves"], [[1], [2]])
        self.assertFalse([c["label"] for c in calls if "worktree" in c["prompt"].lower()])
        self.assertFalse([c["label"] for c in calls if c["label"].startswith("integrate")])


SPEC = "/tmp/p/spec.md"
CORE = "/core"
AC_PATTERN = '\\[Trait\\("AC",\\s*"(AC-\\d+)"\\)\\]'
GATE_PASS = {"coverage": "pass", "mutation": "pass", "reason": "", "survivors": [], "uncovered": []}
COMMANDS = {"coverageDiff": "cover {repo} --base {base} --out {out}/cov",
            "mutationDiff": "python3 {packRoot}/mutate.py --repo {repo} --base {base} --out {out}"}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class WaveMode(unittest.TestCase):
    """Parallel waves pay for their worktrees and integrate agents only on a plan of six tasks or more."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis
    args = PlanMode.args

    def run_plan(self, count, **extra):
        integrations = {"integrate#%s" % ",".join(str(i) for i in ids): [Waves.integration(self, "i%d" % ids[-1], ids)]
                        for ids in ([1, 2, 3], [4, 5, 6], [1, 2])}
        return self.run_workflow(SDD, self.args(**extra), {
            "default": [self.analysis(*[task(i) for i in range(1, count + 1)])],
            "pack:impl": [report("h1", "/tmp/p/r.md")],
            "pack:rev": [APPROVED],
        }, by_label=integrations)

    def test_a_plan_below_six_tasks_runs_one_task_per_wave_without_worktrees(self):
        result, calls = self.run_plan(5)
        self.assertEqual(result["waves"], [[1], [2], [3], [4], [5]])
        self.assertFalse([c for c in calls if c["label"].startswith("integrate")])
        self.assertFalse([c for c in calls if "worktree add" in c["prompt"]])
        self.assertEqual(result["status"], "done", result["rulings"])

    def test_a_plan_of_six_tasks_runs_parallel_waves(self):
        result, calls = self.run_plan(6)
        self.assertEqual(result["waves"], [[1, 2, 3], [4, 5, 6]])
        self.assertEqual([c["label"] for c in calls if c["label"].startswith("integrate")],
                         ["integrate#1,2,3", "integrate#4,5,6"])

    def test_never_and_always_override_the_task_count(self):
        result, _ = self.run_plan(6, waves="never")
        self.assertEqual(result["waves"], [[i] for i in range(1, 7)])
        result, _ = self.run_plan(2, waves="always")
        self.assertEqual(result["waves"], [[1, 2]])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Traceability(unittest.TestCase):
    """Every acceptance criterion of the spec reaches a plan task and a tagged test."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis

    def args(self, **extra):
        return {**PlanMode.args(self), "spec": SPEC, "coreRoot": CORE, **extra}

    def test_a_spec_without_ac_ids_stops_before_implement(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [{**self.analysis(task(1)), "acIds": []}],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual([c["label"] for c in calls], ["analyze"])
        self.assertIn({"stage": "ac", "status": "no_ac_ids", "spec": SPEC}, result["rulings"])
        self.assertIn("AC-1", result["openQuestions"][0]["question"])

    def test_require_ac_false_lets_a_spec_without_ids_through(self):
        result, calls = self.run_workflow(SDD, self.args(requireAc=False), {
            "default": [{**self.analysis(task(1)), "acIds": []}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertIn("impl#1", [c["label"] for c in calls])
        self.assertFalse([c["label"] for c in calls if "trace.py" in c["prompt"]])
        self.assertIn({"stage": "trace", "status": "not run", "reason": "the spec has no AC- ids"}, result["rulings"])

    def test_only_printed_lines_of_a_failing_trace_count(self):
        _, calls = self.run_workflow(SDD, self.args(skipPlanReview=False), {
            "default": [{**self.analysis(task(1)), "acIds": ["AC-1"]}],
            "agentic-sdd-flow:plan-reviewer": [{"approved": True, "summary": "ok", "findings": []}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        for label in ("plan-review", "final-review"):
            prompt = [c["prompt"] for c in calls if c["label"] == label][0]
            self.assertIn("exit code 1", prompt)
            self.assertIn("exit code 2", prompt)

    def test_paths_with_spaces_are_quoted_in_the_trace_and_gate_commands(self):
        args = {**self.args(spec="/tmp/my p/spec.md", projectDir="/tmp/my p", plan="/tmp/my p/plan.md"),
                "commands": COMMANDS, "packRoot": "/pack"}
        _, calls = self.run_workflow(SDD, args, {
            "default": [{**self.analysis(task(1)), "acIds": ["AC-1"]}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        }, by_label={"gates": [GATE_PASS]})
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("--spec '/tmp/my p/spec.md' --diff b0..h1 --project-dir '/tmp/my p'", final)
        gates = [c["prompt"] for c in calls if c["label"] == "gates"][0]
        self.assertIn("cover '/tmp/my p' --base asf/PROJ-1/gate-base --out '/tmp/my p/.superpowers/sdd/gates'/cov", gates)

    def test_analyze_returns_the_ids_and_each_task_hands_its_own_to_the_task_agent(self):
        resume = {"approved": [{"id": 9, "commits": ["c-h0"]}], "head": "h0"}
        result, calls = self.run_workflow(SDD, self.args(resume=resume), {
            "default": [{**self.analysis({**task(1), "acIds": ["AC-1", "AC-2"]}), "acIds": ["AC-1", "AC-2"],
                         "resumeMissing": []}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        analyze = prompts["analyze"]
        self.assertIn(SPEC, analyze)
        self.assertIn("acIds", analyze)
        self.assertLess(analyze.index("acIds"), analyze.index("patch-id"))
        self.assertIn("AC-1, AC-2", prompts["impl#1"])

    def test_the_plan_reviewer_runs_trace_in_plan_mode_and_its_lines_block(self):
        verdict = {"approved": False, "summary": "AC-4 has no task", "findings": [
            {"id": "P1", "severity": "important", "area": "traceability", "issue": "AC-4 is not referenced by any task"}]}
        result, calls = self.run_workflow(SDD, self.args(skipPlanReview=False), {
            "default": [{**self.analysis(task(1)), "acIds": ["AC-1", "AC-4"]}],
            "agentic-sdd-flow:plan-reviewer": [verdict],
        })
        prompt = [c["prompt"] for c in calls if c["label"] == "plan-review"][0]
        self.assertIn("python3 /core/bin/trace.py --spec /tmp/p/spec.md --plan /tmp/p/plan.md", prompt)
        self.assertIn("blocking finding", prompt)
        self.assertEqual(result["status"], "plan_rejected")
        self.assertIn("AC-4", result["openQuestions"][0]["question"])
        self.assertNotIn("impl#1", [c["label"] for c in calls])

    def test_the_final_review_runs_trace_on_the_branch_and_reports_each_line_as_important(self):
        result, calls = self.run_workflow(SDD, self.args(acTag={"pattern": AC_PATTERN},
                                                         testGlobs=["**/*Tests/**", "**/*Test*.cs"]), {
            "default": [{**self.analysis(task(1)), "acIds": ["AC-1", "AC-3"]}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        prompt = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("python3 /core/bin/trace.py --spec /tmp/p/spec.md --diff b0..h1 --project-dir /tmp/p", prompt)
        self.assertIn("--pattern '%s'" % AC_PATTERN, prompt)
        self.assertIn("--tests '**/*Tests/**' '**/*Test*.cs'", prompt)
        self.assertIn("AC-3 has no test", prompt)
        self.assertIn("important", prompt)

    def test_without_the_core_root_trace_is_recorded_as_not_run(self):
        result, calls = self.run_workflow(SDD, self.args(coreRoot=None), {
            "default": [{**self.analysis(task(1)), "acIds": ["AC-1"]}],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertIn({"stage": "trace", "status": "not run", "reason": "no coreRoot"}, result["rulings"])
        self.assertFalse([c["label"] for c in calls if "trace.py" in c["prompt"]])
        self.assertEqual(result["status"], "done")

    def test_a_run_without_a_spec_traces_nothing(self):
        result, calls = self.run_workflow(SDD, PlanMode.args(self, coreRoot=CORE), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        self.assertFalse([c["label"] for c in calls if "trace.py" in c["prompt"]])
        self.assertFalse([r for r in result["rulings"] if r.get("stage") in ("ac", "trace")])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class QualityGates(unittest.TestCase):
    """Diff coverage and mutations run after the last task; their gaps get one gap-tests wave."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis

    def args(self, **extra):
        roles = {**ROLES, "gapTests": "pack:gap"}
        return {**PlanMode.args(self), "roles": roles, "commands": COMMANDS, "packRoot": "/pack", **extra}

    def run_one_task(self, args, gates, extra=None):
        return self.run_workflow(SDD, args, {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        }, by_label={**gates, **(extra or {})})

    def test_no_gate_commands_means_no_gates_phase(self):
        result, calls = self.run_workflow(SDD, PlanMode.args(self), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "pack:rev": [APPROVED],
        })
        self.assertFalse([c["label"] for c in calls if c["label"].startswith("gates")])
        self.assertEqual(result["gates"], {"coverage": "not run", "mutation": "not run",
                                           "reason": "pack has no gate commands"})

    def test_passing_gates_go_straight_to_the_final_review(self):
        result, calls = self.run_one_task(self.args(), {"gates": [GATE_PASS]})
        self.assertEqual([c["label"] for c in calls], ["analyze", "impl#1", "review#1.0", "gates", "final-review"])
        prompt = [c["prompt"] for c in calls if c["label"] == "gates"][0]
        self.assertIn("b0..h1", prompt)
        self.assertIn("python3 /pack/mutate.py --repo /tmp/p --base asf/PROJ-1/gate-base --out /tmp/p/.superpowers/sdd/gates", prompt)
        self.assertIn("cover /tmp/p --base asf/PROJ-1/gate-base", prompt)
        self.assertIn("branch -f asf/PROJ-1/gate-base b0", prompt)
        self.assertIn("15 minutes", prompt)
        self.assertEqual(result["gates"]["coverage"], "pass")
        self.assertEqual(result["gates"]["mutation"], "pass")
        self.assertEqual(result["status"], "done")

    def test_a_complexity_score_rides_on_the_coverage_gate(self):
        result, _ = self.run_one_task(self.args(), {"gates": [{**GATE_PASS, "crap": "pass"}]})
        self.assertEqual(result["gates"]["crap"], "pass")
        args = self.args(commands={"mutationDiff": COMMANDS["mutationDiff"]})
        result, _ = self.run_one_task(args, {"gates": [{**GATE_PASS, "crap": "pass"}]})
        self.assertEqual(result["gates"]["crap"], "not run")

    def test_a_failed_complexity_gate_is_an_important_finding_without_a_gap_wave(self):
        result, calls = self.run_one_task(self.args(), {"gates": [{**GATE_PASS, "crap": "fail",
                                                                   "reason": "Orders.Place CRAP 14"}]})
        self.assertNotIn("gap-tests", [c["label"] for c in calls])
        self.assertEqual([f["severity"] for f in result["gates"]["findings"]], ["important"])
        self.assertIn("Orders.Place CRAP 14", [c["prompt"] for c in calls if c["label"] == "final-review"][0])

    def test_the_budget_comes_from_gate_minutes(self):
        _, calls = self.run_one_task(self.args(gateMinutes=5), {"gates": [GATE_PASS]})
        self.assertIn("5 minutes", [c["prompt"] for c in calls if c["label"] == "gates"][0])

    def test_a_survivor_gets_one_gap_tests_wave_and_a_scoped_rerun(self):
        survivor = {**GATE_PASS, "mutation": "fail",
                    "survivors": [{"file": "src/A.cs", "line": 12, "mutator": "equality"}]}
        result, calls = self.run_one_task(self.args(), {
            "gates": [survivor],
            "gap-tests": [{"status": "done", "summary": "Passed 5", "headSha": "h2"}],
            "gates.rerun": [GATE_PASS],
        })
        self.assertEqual([c["label"] for c in calls],
                         ["analyze", "impl#1", "review#1.0", "gates", "gap-tests", "gates.rerun", "final-review"])
        gap = [c for c in calls if c["label"] == "gap-tests"][0]
        self.assertEqual(gap["agentType"], "pack:gap")
        self.assertIn("src/A.cs:12", gap["prompt"])
        self.assertIn("equality", gap["prompt"])
        self.assertIn("Working directory: /tmp/p.", gap["prompt"])
        rerun = [c["prompt"] for c in calls if c["label"] == "gates.rerun"][0]
        self.assertIn("Only these files: src/A.cs", rerun)
        self.assertIn("b0..h2", rerun)
        self.assertEqual(result["gates"]["mutation"], "pass")
        self.assertEqual(result["gates"]["findings"], [])
        self.assertEqual(result["range"], "b0..h2")
        self.assertEqual(result["status"], "done")

    def test_an_open_gap_reaches_the_fix_wave_whoever_reviews(self):
        survivor = {**GATE_PASS, "mutation": "fail",
                    "survivors": [{"file": "src/A.cs", "line": 12, "mutator": "equality"}]}
        gates = {"gates": [survivor], "gap-tests": [{"status": "done", "summary": "none added", "headSha": "h1"}],
                 "final-fix": [report("h3", "/tmp/p/r.md")], "final-rereview": [APPROVED]}
        plain, _ = self.run_one_task(self.args(), gates)
        [gap] = plain["gates"]["findings"]
        echo = {"approved": False, "addressed": [], "findings": [gap]}
        for run, extra in (([NEON], {"final-review": [APPROVED]}),
                           ([NEON, OPUS], {"final-review": [APPROVED], "final-review+x1": [echo]})):
            with self.subTest(run=run):
                _, calls = self.run_one_task(self.args(stages={"finalReview": stage("finalReview", run, "and")}), gates, extra)
                self.assertIn(f"[{gap['id']}]", next(c["prompt"] for c in calls if c["label"] == "final-fix"))
                self.assertNotIn("verify#final", [c["label"] for c in calls])

    def test_a_gap_wave_without_a_commit_skips_the_rerun_and_keeps_the_gap_with_its_explanation(self):
        survivor = {**GATE_PASS, "mutation": "fail",
                    "survivors": [{"file": "src/A.cs", "line": 12, "mutator": "equality"}]}
        result, calls = self.run_one_task(self.args(), {
            "gates": [survivor],
            "gap-tests": [{"status": "done", "summary": "No test added: src/A.cs:12 is an equivalent mutant",
                           "headSha": "h1"}],
        })
        self.assertEqual([c["label"] for c in calls],
                         ["analyze", "impl#1", "review#1.0", "gates", "gap-tests", "final-review"])
        self.assertEqual(result["gates"]["mutation"], "fail")
        self.assertEqual([(f["file"], f["line"], f["severity"]) for f in result["gates"]["findings"]],
                         [("src/A.cs", 12, "important")])
        self.assertIn("equivalent mutant", result["gates"]["findings"][0]["issue"])
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("No test added: src/A.cs:12 is an equivalent mutant", final)
        self.assertIn({"stage": "gates", "status": "gap_tests_no_commit",
                       "note": "No test added: src/A.cs:12 is an equivalent mutant"}, result["rulings"])
        self.assertEqual(result["range"], "b0..h1")

    def test_a_line_still_uncovered_after_the_wave_is_an_important_finding_of_the_final_review(self):
        uncovered = {**GATE_PASS, "coverage": "fail", "uncovered": [{"file": "src/B.cs", "line": 7}]}
        result, calls = self.run_one_task(self.args(), {
            "gates": [uncovered],
            "gap-tests": [{"status": "done", "summary": "Passed 5", "headSha": "h2"}],
            "gates.rerun": [uncovered],
        })
        final = [c["prompt"] for c in calls if c["label"] == "final-review"][0]
        self.assertIn("src/B.cs:7", final)
        self.assertIn("important", final)
        self.assertEqual(result["gates"]["coverage"], "fail")
        self.assertEqual([(f["file"], f["line"], f["severity"]) for f in result["gates"]["findings"]],
                         [("src/B.cs", 7, "important")])
        self.assertEqual(result["gates"]["uncovered"], [{"file": "src/B.cs", "line": 7}])

    def test_a_gate_that_cannot_run_is_never_pass(self):
        args = self.args(commands={"coverageDiff": COMMANDS["coverageDiff"]})
        result, calls = self.run_one_task(args, {"gates": [GATE_PASS]})
        self.assertEqual(result["gates"]["coverage"], "pass")
        self.assertEqual(result["gates"]["mutation"], "not run")
        self.assertIn("mutationDiff", result["gates"]["reason"])
        self.assertIn("not run", [c["prompt"] for c in calls if c["label"] == "gates"][0])
        self.assertEqual(result["status"], "done")

    def test_a_command_that_needs_the_pack_root_without_one_is_not_run(self):
        args = self.args()
        del args["packRoot"]
        result, calls = self.run_one_task(args, {"gates": [GATE_PASS]})
        self.assertEqual(result["gates"]["mutation"], "not run")
        self.assertIn("packRoot", result["gates"]["reason"])
        self.assertNotIn("{packRoot}", [c["prompt"] for c in calls if c["label"] == "gates"][0])

    def test_a_silent_gate_agent_leaves_both_gates_not_run(self):
        result, _ = self.run_one_task(self.args(), {"gates": [None]})
        self.assertEqual((result["gates"]["coverage"], result["gates"]["mutation"]), ("not run", "not run"))
        self.assertEqual(result["status"], "done")

    def test_a_pass_with_open_gaps_is_a_fail(self):
        lying = {**GATE_PASS, "uncovered": [{"file": "src/B.cs", "line": 7}]}
        result, _ = self.run_one_task(self.args(), {
            "gates": [lying],
            "gap-tests": [{"status": "done", "summary": "Passed 5", "headSha": "h2"}],
            "gates.rerun": [lying],
        })
        self.assertEqual(result["gates"]["coverage"], "fail")

    GAP_DONE = {"status": "done", "summary": "Passed 5", "headSha": "h2"}

    def test_a_narrowed_rerun_keeps_a_complexity_failure_it_did_not_measure(self):
        first = {**GATE_PASS, "mutation": "fail", "crap": "fail", "reason": "crap 42 on B.Calc",
                 "survivors": [{"file": "src/A.cs", "line": 3}]}
        result, calls = self.run_one_task(self.args(), {
            "gates": [first], "gap-tests": [self.GAP_DONE], "gates.rerun": [{**GATE_PASS, "crap": "pass"}]})
        gates = result["gates"]
        self.assertEqual((gates["coverage"], gates["mutation"], gates["crap"]), ("pass", "pass", "fail"))
        self.assertIn("crap 42 on B.Calc", gates["reason"])
        self.assertEqual(len(gates["findings"]), 1)
        self.assertIn("crap 42 on B.Calc", [c["prompt"] for c in calls if c["label"] == "final-review"][0])

    def test_a_rerun_that_cannot_run_keeps_the_first_survivors_as_findings(self):
        survivors = [{"file": "src/A.cs", "line": 3}, {"file": "src/A.cs", "line": 9}]
        result, calls = self.run_one_task(self.args(), {
            "gates": [{**GATE_PASS, "mutation": "fail", "survivors": survivors}],
            "gap-tests": [self.GAP_DONE],
            "gates.rerun": [{**GATE_PASS, "coverage": "not run", "mutation": "not run", "reason": "budget"}]})
        gates = result["gates"]
        self.assertEqual(gates["mutation"], "fail")
        self.assertEqual(gates["coverage"], "pass")
        self.assertEqual(gates["survivors"], survivors)
        self.assertIn("budget", gates["reason"])
        self.assertEqual([(f["file"], f["line"]) for f in gates["findings"]], [("src/A.cs", 3), ("src/A.cs", 9)])
        self.assertIn("src/A.cs:3", [c["prompt"] for c in calls if c["label"] == "final-review"][0])

    def test_a_narrowed_rerun_never_passes_a_gate_the_first_run_could_not_run(self):
        first = {**GATE_PASS, "coverage": "not run", "mutation": "fail",
                 "reason": "coverage: integration tests need a database", "survivors": [{"file": "src/A.cs", "line": 3}]}
        result, _ = self.run_one_task(self.args(), {
            "gates": [first], "gap-tests": [self.GAP_DONE], "gates.rerun": [GATE_PASS]})
        self.assertEqual((result["gates"]["coverage"], result["gates"]["mutation"]), ("not run", "pass"))
        self.assertIn("integration tests need a database", result["gates"]["reason"])

    def test_a_coverage_failure_without_listed_lines_is_an_important_finding(self):
        result, calls = self.run_one_task(self.args(), {
            "gates": [{**GATE_PASS, "coverage": "fail", "reason": "diff coverage 61% < 80%"}]})
        self.assertNotIn("gap-tests", [c["label"] for c in calls])
        self.assertEqual([f["severity"] for f in result["gates"]["findings"]], ["important"])
        self.assertIn("diff coverage 61% < 80%", result["gates"]["findings"][0]["issue"])

    def test_a_gap_tests_report_without_a_head_asks_git_for_it(self):
        survivor = {**GATE_PASS, "mutation": "fail", "survivors": [{"file": "src/A.cs", "line": 12}]}
        result, calls = self.run_one_task(self.args(), {
            "gates": [survivor], "gap-tests": [{"status": "done", "summary": "Passed 5"}],
            "gap-head": [{"sha": "h7"}], "gates.rerun": [GATE_PASS]})
        self.assertIn("b0..h7", [c["prompt"] for c in calls if c["label"] == "gates.rerun"][0])
        self.assertEqual(result["range"], "b0..h7")

    def test_review_mode_runs_the_gates_when_the_pack_has_commands(self):
        args = {**ReviewMode.args(self), "roles": {**ROLES, "gapTests": "pack:gap"}, "commands": COMMANDS,
                "packRoot": "/pack"}
        result, calls = self.run_workflow(SDD, args, {"pack:rev": [APPROVED]}, by_label={"gates": [GATE_PASS]})
        self.assertEqual([c["label"] for c in calls], ["gates", "final-review"])
        self.assertIn("b0..h1", calls[0]["prompt"])
        self.assertEqual(result["gates"]["mutation"], "pass")

    def test_a_stopped_run_reports_the_gates_as_not_run(self):
        result, calls = self.run_workflow(SDD, self.args(), {
            "default": [self.analysis(task(1))],
            "pack:impl": [{**report("h1", "/tmp/p/r1.md"), "status": "blocked"}],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertFalse([c["label"] for c in calls if c["label"].startswith("gates")])
        self.assertEqual(result["gates"]["coverage"], "not run")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Models(unittest.TestCase):
    """Writers and judges inherit the session model; mechanical and narrow stages run on Sonnet."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis

    def args(self, **extra):
        roles = {**ROLES, "gapTests": "pack:gap"}
        return {**PlanMode.args(self), "roles": roles, "commands": COMMANDS, "packRoot": "/pack", **extra}

    def run_full(self, **extra):
        task_findings = [finding("F1"), finding("F2", file="src/B.cs", severity="minor"),
                         finding("F3", file="src/C.cs", issue="naming", kind="convention")]
        survivor = {**GATE_PASS, "mutation": "fail", "survivors": [{"file": "src/A.cs", "line": 12}]}
        return self.run_workflow(SDD, self.args(**extra), {
            "default": [self.analysis(task(1))],
            "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={
            "review#1.0": [{"approved": False, "findings": task_findings, "addressed": []}],
            "review#1.1": [{"approved": True, "findings": [], "addressed": [
                {"id": "F1", "addressed": True}, {"id": "F2", "addressed": True}, {"id": "F3", "addressed": True}]}],
            "gates": [survivor], "gap-tests": [{"status": "done", "summary": "Passed 5", "headSha": "h3"}],
            "gates.rerun": [GATE_PASS],
            "final-review": [{"approved": False, "addressed": [], "findings": [finding("F9", file="src/D.cs")]}],
            "final-rereview": [{"approved": True, "findings": [], "addressed": [{"id": "F9", "addressed": True}]}],
        })

    def models(self, calls):
        return [(c["label"], c["model"]) for c in calls]

    def test_the_default_models_per_role_and_phase(self):
        result, calls = self.run_full()
        self.assertEqual(result["status"], "done", result["rulings"])
        by_label = {}
        for c in calls:
            by_label.setdefault(c["label"], set()).add(c["model"])
        self.assertEqual(by_label["analyze"], {"sonnet"})
        for label in ("impl#1", "review#1.0", "fix#1.1", "review#1.1", "gap-tests", "final-review", "final-fix"):
            self.assertEqual(by_label[label], {None}, label)
        for label in ("gates", "gates.rerun", "final-rereview"):
            self.assertEqual(by_label[label], {"sonnet"}, label)
        verifies = {json.loads(re.search(r"Verify this finding: (\{.*?\})\n", c["prompt"]).group(1))["id"]: c["model"]
                    for c in calls if c["label"] == "verify#1.0"}
        self.assertEqual(verifies, {"F1": None, "F2": "sonnet", "F3": "sonnet"})
        self.assertEqual([c["model"] for c in calls if c["label"] == "verify#final"], [None])

    def test_args_models_override_a_role_or_a_phase(self):
        _, calls = self.run_full(models={"analyze": "inherit", "implementer": "sonnet", "verifier": "opus",
                                         "gates": "opus", "final-rereview": "inherit"})
        by_label = {}
        for c in calls:
            by_label.setdefault(c["label"], set()).add(c["model"])
        self.assertEqual(by_label["analyze"], {None})
        self.assertEqual(by_label["impl#1"], {"sonnet"})
        self.assertEqual(by_label["fix#1.1"], {"sonnet"})
        verifies = {json.loads(re.search(r"Verify this finding: (\{.*?\})\n", c["prompt"]).group(1))["id"]: c["model"]
                    for c in calls if c["label"] == "verify#1.0"}
        self.assertEqual(verifies, {"F1": None, "F2": "opus", "F3": "opus"},
                         "an important defect is verified on the session model whatever args.models says")
        self.assertEqual(by_label["gates"], {"opus"})
        self.assertEqual(by_label["gates.rerun"], {"opus"}, "the rerun follows its gate")
        self.assertEqual(by_label["final-rereview"], {None})
        self.assertEqual(by_label["review#1.0"], {None})

    def test_the_debugger_reconciler_and_plan_reviewer_inherit(self):
        contradiction = {**report("h0", "/tmp/p/r1.md"), "status": "needs_context",
                         "contradictions": [{"claim": "returns 404", "observed": "returns 200 at A.cs:3"}]}
        _, calls = self.run_workflow(SDD, self.args(skipPlanReview=False, commands={}), {
            "default": [self.analysis(task(1))],
            "agentic-sdd-flow:plan-reviewer": [{"approved": True, "findings": [], "summary": "ok"}],
            "agentic-sdd-flow:evidence-reconciler": [{"verdict": "code", "confidence": "high", "evidence": [],
                                                      "rationale": "r", "action": "a", "staleSources": []}],
            "pack:impl": [contradiction],
        })
        self.assertEqual({c["label"]: c["model"] for c in calls if c["label"] in ("plan-review", "reconcile#1")},
                         {"plan-review": None, "reconcile#1": None})


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class RepositoryRules(unittest.TestCase):
    """The context pack lists the target repository's rule files and every agent that changes or reviews code reads them."""

    run_workflow = ReviewMode.run_workflow
    analysis = PlanMode.analysis
    POINTER = 'read every file listed under "Repository rules" in the context pack'

    def test_the_pack_lists_the_rule_files_and_the_code_agents_are_pointed_at_them(self):
        result, calls = self.run_workflow(SDD, PlanMode.args(self, skipPlanReview=False), {
            "default": [self.analysis(task(1))],
            "agentic-sdd-flow:plan-reviewer": [{"approved": True, "summary": "ok", "findings": []}],
            "pack:impl": [report("h1", "/tmp/p/r1.md"), report("h2", "/tmp/p/r1.md")],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}],
        }, by_label={
            "review#1.0": [{"approved": False, "findings": [finding("F1")], "addressed": []}],
            "review#1.1": [{"approved": True, "findings": [], "addressed": [{"id": "F1", "addressed": True}]}],
            "final-review": [APPROVED],
        })
        self.assertEqual(result["status"], "done", result["rulings"])
        prompts = {c["label"]: c["prompt"] for c in calls}
        self.assertIn("**Repository rules**", prompts["analyze"])
        self.assertIn("`.claude/rules/*.md`", prompts["analyze"])
        self.assertIn("rev-parse --show-toplevel", prompts["analyze"])
        for label in ("plan-review", "impl#1", "review#1.0", "fix#1.1", "review#1.1", "final-review"):
            with self.subTest(label):
                self.assertIn(self.POINTER, prompts[label])
                self.assertIn("the contract or the overlay wins", prompts[label])
                self.assertIn("minor `convention` finding naming both rules", prompts[label])

    def test_the_pointer_names_no_language(self):
        with open(SDD, encoding="utf-8") as handle:
            line = [l for l in handle if l.startswith("const REPO_RULES")][0]
        self.assertEqual(re.findall(r"dotnet|c#|typescript|swift|python|roslyn", line, re.IGNORECASE), [])


class PlanReviewTrace(unittest.TestCase):
    """The plan reviewer traces the criteria also when the entry skill dispatches it outside the workflow."""

    def test_the_standard_route_asks_its_plan_reviewer_for_the_trace(self):
        with open(os.path.join(_paths.DOTNET_ROOT, "skills", "dotnet-feature", "SKILL.md"), encoding="utf-8") as handle:
            text = handle.read()
        review = text.split("## 3s.", 1)[1].split("## 3d.", 1)[0].split("3. **Plan review", 1)[1].split("\n4. ", 1)[0]
        self.assertIn("bin/trace.py --spec <spec> --plan <plan>", review)

    def test_the_plan_reviewer_runs_the_trace_when_it_has_a_spec_and_the_core_root(self):
        with open(os.path.join(_paths.CORE_ROOT, "agents", "plan-reviewer.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("bin/trace.py --spec <spec> --plan <plan>", text)
        self.assertIn("traceability", text)
        self.assertIn("exit code 2", text)


class ImplementerContracts(unittest.TestCase):
    """A task agent may create the worktree its prompt names and write its report outside it."""

    def test_both_implementers_allow_the_worktree_the_prompt_gives(self):
        for path in (os.path.join(_paths.CORE_ROOT, "agents", "implementer.md"),
                     os.path.join(_paths.DOTNET_ROOT, "agents", "dotnet-implementer.md")):
            with open(path, encoding="utf-8") as handle:
                text = " ".join(handle.read().split())
            with self.subTest(path):
                self.assertIn("`git worktree add -b` it gives", text)
                self.assertIn("the report file and the run journal it names", text)
                self.assertIn('"passed": true', text)
                self.assertIn('"deviations":', text)
                self.assertIn("`concerns` is blocking", text)


class QualityGatesSkill(unittest.TestCase):
    """The core skill the gate agent follows matches what the workflow fills in and reads back."""

    def setUp(self):
        with open(os.path.join(_paths.CORE_ROOT, "skills", "quality-gates", "SKILL.md"), encoding="utf-8") as handle:
            self.text = handle.read()

    def test_it_names_every_placeholder_the_workflow_fills(self):
        for placeholder in ("{packRoot}", "{repo}", "{base}", "{out}", "coverageDiff", "mutationDiff"):
            self.assertIn(placeholder, self.text)

    def test_it_returns_the_gate_json_the_workflow_reads(self):
        for key in ("coverage", "mutation", "crap", "reason", "survivors", "uncovered", "mutator", "not run"):
            self.assertIn(key, self.text)
        for reason in ("no mutation tool", "budget"):
            self.assertIn(reason, self.text)
        self.assertIn("gateMinutes", self.text)

    def test_it_points_at_the_pack_implementation_and_stays_language_neutral(self):
        self.assertIn("asf-dotnet:dotnet-quality-gates", self.text)
        body = self.text.replace("asf-dotnet:dotnet-quality-gates", "")
        self.assertEqual(re.findall(r"dotnet|stryker|coverlet|roslyn|nuget|csproj|xunit", body, re.IGNORECASE), [])


NEON, OPUS, SONNET = "agy:gemini-4-neon-high", "claude:opus", "claude:sonnet"


def stage(name, run, operator="or", fallback=(), skipped=(), **extra):
    return {"stage": name, "source": "config", "operator": operator, "run": list(run), "fallback": list(fallback),
            "skipped": list(skipped), "blocked": not run, **extra}


class Stages(unittest.TestCase):
    """args.stages, as bin/models.py resolves it."""
    run_workflow = ReviewMode.run_workflow
    args = ReviewMode.args
    OK = {"approved": True, "findings": [], "addressed": []}

    def branch(self, stages, answers=None, by_label=None):
        answers = {"pack:rev": [self.OK], "default": [self.OK], **(answers or {})}
        return self.run_workflow(SDD, self.args(coreRoot="/core", packRoot="/pack", spec="/s.md", stages=stages), answers,
                                 by_label)

    def test_the_final_review_asks_every_model_and_the_repositorys_reviewers(self):
        result, calls = self.branch({"finalReview": stage("finalReview", [NEON, OPUS], "and", reviewers=["team-rev"])},
                                    {"team-rev": [self.OK]})
        final = [(c["agentType"], c["model"]) for c in calls if c["label"].startswith("final-review")]
        self.assertEqual(final, [("default", "haiku"), ("pack:rev", "opus"), ("team-rev", None)])
        prompt = next(c["prompt"] for c in calls if c["agentType"] == "default")
        for part in ("/core/bin/models.py", "--model agy:gemini-4-neon-high", "--base b0 --head h1", "--context /s.md",
                     "/pack/rules/RULES-CONTRACT.md", "wait /tmp/p/.superpowers/sdd/agy-final-review.json"):
            self.assertIn(part, prompt)
        self.assertEqual((result["status"], result.get("skippedModels")), ("done", None))

    def sized(self, answer, **entry):
        both = stage("finalReview", [NEON, OPUS], "and", bySize=True, size=None, **entry)
        result, calls = self.branch({"finalReview": both}, by_label={"final-review-size": [answer]})
        return result, [c for c in calls if c["label"].startswith("final-review")]

    def test_a_stage_that_differs_by_size_is_resolved_for_the_finished_change(self):
        result, calls = self.sized({"found": True, "source": "config", "operator": "or", "run": [NEON], "fallback": [OPUS], "size": "small"})
        self.assertEqual([c["label"] for c in calls], ["final-review-size", "final-review"])
        for part in ("resolve finalReview", "--base b0 --head h1", "--pack /pack"):
            self.assertIn(part, calls[0]["prompt"])
        self.assertIn(f"--model {NEON}", calls[1]["prompt"])
        self.assertEqual(result["status"], "done")

    def test_a_size_that_is_not_known_keeps_every_reviewer(self):
        for answer in ({"found": False}, None, {"found": True, "source": "none", "run": [], "size": None}):
            with self.subTest(answer=answer):
                _, calls = self.sized(answer)
                self.assertEqual(len(calls), 3)

    def test_a_size_that_goes_as_without_the_block_takes_the_packs_reviewer(self):
        _, calls = self.sized({"found": True, "source": "none", "run": [], "size": "small"})
        self.assertEqual([(c["agentType"], c["model"]) for c in calls[1:]], [("pack:rev", None)])

    def test_only_a_size_the_user_named_is_not_measured_again(self):
        answer = {"found": True, "source": "config", "operator": "and", "run": [OPUS], "size": None}
        for came, source, expected in (("request", "config", ["final-review"]), ("plan", "config", ["final-review-size", "final-review"]),
                                       ("plan", "none", ["final-review-size", "final-review"])):
            with self.subTest(came=came, source=source):
                entry = {**stage("finalReview", [NEON] if source == "config" else [], bySize=True, size="small", sizeFrom=came), "source": source}
                _, calls = self.branch({"finalReview": entry}, by_label={"final-review-size": [answer]})
                self.assertEqual([c["label"] for c in calls if c["label"].startswith("final-review")], expected)

    def test_who_is_out_counts_only_once_the_size_is_known(self):
        out = [{"model": NEON, "why": "quota", "until": None}, {"model": SONNET, "why": "limit", "until": None}]
        both = stage("finalReview", [], "and", skipped=out, bySize=True, size=None)
        small = {"found": True, "source": "config", "operator": "or", "run": [OPUS], "size": "small"}
        result, _ = self.branch({"finalReview": both}, by_label={"final-review-size": [small]})
        self.assertEqual((result["status"], result.get("skippedModels")), ("done", None))
        result, calls = self.branch({"finalReview": both}, by_label={"final-review-size": [{**small, "run": [], "skipped": out}]})
        self.assertEqual((result["status"], [s["model"] for s in result["skippedModels"]]), ("blocked", [NEON, SONNET]))
        items = next(c for c in calls if c["label"] == "final-review-size")
        self.assertNotIn("undefined", json.dumps(result["openQuestions"]), items)

    def test_a_plan_size_that_grew_into_a_stage_nobody_can_do_stops(self):
        entry = {**stage("finalReview", [], bySize=True, size="tiny", sizeFrom="plan"), "source": "none"}
        grown = {"found": True, "source": "config", "operator": "or", "run": [OPUS], "size": None}
        result, _ = self.branch({"finalReview": entry}, {"pack:rev": [None]}, {"final-review-size": [grown]})
        self.assertEqual(result["status"], "blocked")

    def test_a_fix_is_checked_by_the_size_the_review_went_by(self):
        found = {**self.OK, "approved": False, "findings": [finding("F1")]}
        both = stage("finalReview", [OPUS], "and", bySize=True, size=None)
        _, calls = self.branch({"finalReview": both}, {"pack:rev": [found, self.OK], "agentic-sdd-flow:findings-verifier": [
            {"real": True, "confidence": "high", "evidence": "seen"}], "pack:impl": [{"status": "done", "headSha": "h2"}]},
                               {"final-review-size": [{"found": True, "source": "none", "run": [], "size": "small"}]})
        again = [c["model"] for c in calls if c["label"] == "final-rereview"]
        self.assertEqual(again, ["sonnet"])
        self.assertEqual(len([c for c in calls if c["label"].endswith("-size")]), 1)

    def test_a_silent_pack_reviewer_ends_a_default_size_as_without_the_block(self):
        both = stage("finalReview", [NEON, OPUS], "and", bySize=True, size=None)
        result, _ = self.branch({"finalReview": both}, {"pack:rev": [None]},
                                {"final-review-size": [{"found": True, "source": "none", "run": [], "size": "small"}]})
        plain, _ = self.branch({}, {"pack:rev": [None]})
        self.assertEqual((result["status"], result["openQuestions"]), (plain["status"], plain["openQuestions"]))

    def test_who_did_not_take_part_is_named_and_the_others_count(self):
        quota = {"model": NEON, "why": "quota", "until": "2026-12-25T15:14:00+05:00"}
        result, calls = self.branch({"finalReview": stage("finalReview", [OPUS], "and", skipped=[quota])})
        self.assertEqual(result["skippedModels"], [{"stage": "finalReview", **quota}])
        self.assertEqual(len([c for c in calls if c["label"].startswith("final-review")]), 1)

    def test_a_model_that_runs_out_midway_is_named_too(self):
        out = {**self.OK, "skipped": {"why": "quota", "until": None}}
        result, _ = self.branch({"finalReview": stage("finalReview", [NEON, OPUS], "and")}, {"default": [out]})
        self.assertEqual((result["status"], result["skippedModels"]),
                         ("done", [{"stage": "finalReview", "model": NEON, "why": "quota"}]))

    def test_or_goes_on_to_the_next_model_when_one_gives_no_answer(self):
        out = {**self.OK, "skipped": {"why": "quota"}}
        result, calls = self.branch({"finalReview": stage("finalReview", [NEON], fallback=[OPUS])}, {"default": [out]})
        self.assertEqual([(c["agentType"], c["model"]) for c in calls if c["label"].startswith("final-review")],
                         [("default", "haiku"), ("pack:rev", "opus")])
        self.assertEqual(result["status"], "done")

    def test_a_finding_of_the_other_model_is_verified_and_remembered_under_its_name(self):
        found = {**self.OK, "approved": False, "findings": [finding("F1")]}
        result, calls = self.branch({"finalReview": stage("finalReview", [OPUS, NEON], "and")}, {"default": [found], "agentic-sdd-flow:findings-verifier": [
            {"real": False, "confidence": "high", "evidence": "guarded above"}]})
        self.assertIn("X1-F1", next(c["prompt"] for c in calls if c["label"] == "verify#final"))
        self.assertEqual([v["role"] for v in result["verified"]], [NEON])

    def test_a_stage_nobody_can_work_on_stops_before_any_agent(self):
        quota = {"model": NEON, "why": "quota", "until": "2026-12-25T15:14:00+05:00"}
        result, calls = self.branch({"finalReview": stage("finalReview", [], skipped=[quota])})
        self.assertEqual((result["status"], calls), ("blocked", []))
        self.assertIn("finalReview", result["openQuestions"][0]["question"])
        self.assertIn("quota until 2026-12-25T15:14", result["openQuestions"][0]["question"])

    def plan(self, stages, *, files=("src/A.cs",), by_label=None, **extra):
        one = {**task(1), "files": list(files)}
        _, calls = self.run_workflow(SDD, PlanMode.args(self, stages=stages, risk={"migration": ["**/Migrations/**"]}, **extra), {
            "default": [PlanMode.analysis(self, one)], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED],
            "agentic-sdd-flow:findings-verifier": [{"real": True, "confidence": "high", "evidence": "seen"}]}, by_label)
        return {c["label"]: c["model"] for c in calls}

    CODE = staticmethod(lambda **kw: {"code": stage("code", [SONNET], fallback=[OPUS], **kw)})

    def test_the_cheap_model_writes_and_the_strong_one_takes_risky_paths(self):
        self.assertEqual(self.plan(self.CODE(risky=OPUS))["impl#1"], "sonnet")
        self.assertEqual(self.plan(self.CODE(risky=OPUS), files=["src/Migrations/1.cs"])["impl#1"], "opus")

    def test_the_next_model_takes_the_task_after_so_many_failures(self):
        bad = {"approved": False, "findings": [finding("F1")], "addressed": []}
        got = self.plan(self.CODE(escalateAfter=2), by_label={"review#1.0": [bad], "review#1.1": [bad], "review#1.2": [APPROVED]})
        self.assertEqual((got["fix#1.1"], got["fix#1.2"]), ("sonnet", "opus"))

    def test_a_writer_that_asks_for_a_stronger_model_gets_the_next_one(self):
        for extra in ({}, {"escalateAfter": 2}):
            with self.subTest(extra=extra):
                _, calls = self.run_workflow(SDD, PlanMode.args(self, stages=self.CODE(**extra)), {
                    "default": [PlanMode.analysis(self, task(1))], "pack:rev": [APPROVED], "pack:impl": [
                        {**report("h0", "/tmp/p/r1.md"), "status": "escalate_model"}, report("h1", "/tmp/p/r1.md")]})
                self.assertEqual([c["model"] for c in calls if c["label"] == "impl#1"], ["sonnet", "opus"])

    def test_a_task_no_model_reviewed_stops_with_the_findings_of_the_others(self):
        out = {**self.OK, "skipped": {"why": "quota"}}
        found = {**self.OK, "approved": False, "findings": [finding("F1")]}
        result, calls = self.run_workflow(SDD, PlanMode.args(self, coreRoot="/core", stages={
            "review": stage("review", [NEON], reviewers=["team"])}), {
            "default": [PlanMode.analysis(self, task(1), task(2)), out], "pack:impl": [report("h1", "/tmp/p/r1.md")],
            "team": [found], "pack:rev": [APPROVED]})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual([(f["task"], f["issue"]) for f in result["openFindings"]], [(1, "null dereference")])
        self.assertEqual((result["openQuestions"][-1]["task"], [c["label"] for c in calls if c["label"] == "impl#2"]), (1, []))
        self.assertIn("stage review now", result["openQuestions"][-1]["question"])

    def test_only_stages_of_the_route_name_who_is_out(self):
        quota = {"model": OPUS, "why": "quota"}
        stages = {"code": stage("code", [SONNET, NEON], skipped=[quota]), "review": stage("review", [SONNET], skipped=[quota]),
                  "planReview": stage("planReview", [SONNET], skipped=[quota]), "context": stage("context", [SONNET], skipped=[quota])}
        result, _ = self.branch(stages)
        self.assertNotIn("skippedModels", result)
        result, _ = self.run_workflow(SDD, PlanMode.args(self, stages=stages), {
            "default": [PlanMode.analysis(self, task(1))], "pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertEqual({(s["stage"], s["model"]) for s in result["skippedModels"]},
                         {("code", OPUS), ("code", NEON), ("review", OPUS), ("context", OPUS)})

    def test_a_plan_is_handed_over_with_its_summary(self):
        fine = {"approved": True, "findings": [], "summary": "ok"}
        _, calls = self.plan_review(stage("planReview", [NEON]), {"default": [PlanMode.analysis(self, task(1)), fine]})
        prompt = next(c["prompt"] for c in calls if c["label"] == "plan-review")
        self.assertIn("`summary`", prompt)
        self.assertNotIn("addressed", prompt)
        _, calls = self.branch({"finalReview": stage("finalReview", [NEON])})
        self.assertIn("addressed []", next(c["prompt"] for c in calls if c["label"] == "final-review"))

    def test_code_only_for_antigravity_is_left_to_the_orchestrator(self):
        result, calls = self.run_workflow(SDD, PlanMode.args(self, stages={"code": stage("code", [NEON])}), {})
        self.assertEqual((result["status"], calls), ("blocked", []))
        self.assertIn("worker of the orchestrator", result["openQuestions"][0]["question"])

    def test_a_plan_is_reviewed_by_both_models(self):
        stages = {"planReview": stage("planReview", [NEON, OPUS], "and")}
        bad = {"approved": False, "summary": "", "findings": [{"id": "P1", "severity": "important", "area": "order", "issue": "x"}]}
        result, calls = self.run_workflow(SDD, PlanMode.args(self, skipPlanReview=False, stages=stages, coreRoot="/core"), {
            "default": [PlanMode.analysis(self, task(1)), bad],
            "agentic-sdd-flow:plan-reviewer": [{"approved": True, "summary": "", "findings": []}]})
        self.assertEqual(result["status"], "plan_rejected")
        self.assertEqual([c["model"] for c in calls if c["label"].startswith("plan-review")], ["haiku", "opus"])
        self.assertIn("--plan /tmp/p/plan.md", next(c["prompt"] for c in calls if c["label"].startswith("plan-review") and c["model"] == "haiku"))

    def test_without_a_block_a_silent_pack_reviewer_is_no_verdict_whoever_else_answers(self):
        result, _ = self.run_workflow(SDD, self.args(extensions={"extraReviewers": ["team"]}), {"team": [self.OK]})
        self.assertEqual([r["status"] for r in result["rulings"] if r["stage"] == "final"], ["no_verdict"])

    def test_the_first_model_gets_the_credit_of_its_finding(self):
        noise = {"agentic-sdd-flow:findings-verifier": [{"real": False, "confidence": "high", "evidence": "no"}]}
        found = {**self.OK, "approved": False, "findings": [finding("F1")]}
        for run, fallback, answers in (([NEON, OPUS], [], {"default": [found]}), ([NEON], [], {"default": [found]}),
                                       ([OPUS], [NEON], {"pack:rev": [None], "default": [found]})):
            with self.subTest(run=run, fallback=fallback):
                result, _ = self.branch({"finalReview": stage("finalReview", run, "or" if fallback else "and", fallback)},
                                        {**noise, **answers})
                self.assertEqual([v["role"] for v in result["verified"]], [NEON])

    def test_everybody_silent_is_named(self):
        result, _ = self.branch({"finalReview": stage("finalReview", [NEON, OPUS], "and", reviewers=["team"])},
                                {"pack:rev": [None]})
        self.assertEqual([(s["model"], s["why"]) for s in result["skippedModels"]],
                         [(OPUS, "gave no answer"), ("team", "gave no answer")])

    def plan_review(self, entry, answers):
        return self.run_workflow(SDD, PlanMode.args(self, skipPlanReview=False, coreRoot="/core", stages={"planReview": entry}),
                                 {"pack:impl": [report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED], **answers})

    def test_a_plan_review_goes_on_to_the_next_model_and_names_the_silent_one(self):
        out = {"approved": True, "findings": [], "summary": "", "skipped": {"why": "quota"}}
        bad = {"approved": False, "summary": "", "findings": [{"id": "P1", "severity": "critical", "area": "order", "issue": "x"}]}
        result, _ = self.plan_review(stage("planReview", [NEON], fallback=[OPUS]), {
            "default": [PlanMode.analysis(self, task(1)), out], "agentic-sdd-flow:plan-reviewer": [bad]})
        self.assertEqual((result["status"], [s["model"] for s in result["skippedModels"]]), ("plan_rejected", [NEON]))
        fine = {"approved": True, "findings": [], "summary": ""}
        result, _ = self.plan_review(stage("planReview", [NEON, OPUS], "and"), {"default": [PlanMode.analysis(self, task(1)), fine]})
        self.assertEqual([s["model"] for s in result["skippedModels"]], [OPUS])

    def test_measured_gaps_and_the_trace_survive_a_review_without_claude(self):
        gap = "AC-3 has no test"
        result, calls = self.branch({"finalReview": stage("finalReview", [NEON], "and")}, {
            "default": [self.OK], "pack:impl": [report("h2", "/tmp/p/r.md")]},
            {"final-facts": [{"approved": False, "addressed": [], "findings": [finding("F1", file="/s.md", issue=gap)]}]})
        self.assertIn("trace.py", next(c["prompt"] for c in calls if c["label"] == "final-facts"))
        self.assertIn(gap, next(c["prompt"] for c in calls if c["label"] == "final-fix"))
        _, calls = self.branch({"finalReview": stage("finalReview", [NEON, OPUS], "and")})
        self.assertNotIn("final-facts", [c["label"] for c in calls])

    def test_a_stage_whose_models_all_fall_silent_stops_and_asks(self):
        out = {**self.OK, "skipped": {"why": "quota", "until": "2026-12-25T15:14:00+05:00"}}
        for entry, answers in ((stage("finalReview", [NEON]), {"default": [out]}),
                               (stage("finalReview", [OPUS], "and", reviewers=["team"]), {"pack:rev": [None], "team": [self.OK]})):
            with self.subTest(run=entry["run"]):
                result, _ = self.branch({"finalReview": entry}, answers)
                self.assertEqual((result["status"], result["finalVerdict"]), ("blocked", None))
                self.assertIn("finalReview", result["openQuestions"][-1]["question"])
        fine = {"approved": True, "findings": [], "summary": "", "skipped": {"why": "quota"}}
        result, calls = self.plan_review(stage("planReview", [NEON]), {"default": [PlanMode.analysis(self, task(1)), fine]})
        self.assertEqual((result["status"], [c for c in calls if c["label"].startswith("impl")]), ("blocked", []))

    def test_a_finding_two_reviewers_made_belongs_to_the_first(self):
        same = {**self.OK, "approved": False, "findings": [finding("F1")]}
        result, _ = self.run_workflow(SDD, self.args(extensions={"extraReviewers": ["team"]}), {
            "pack:rev": [same], "team": [same], "agentic-sdd-flow:findings-verifier": [
                {"real": False, "confidence": "high", "evidence": "no"}]})
        self.assertEqual([v["role"] for v in result["verified"]], ["pack:rev"])

    def test_an_early_stop_keeps_the_patch_of_an_unfinished_task(self):
        result, _ = self.run_workflow(SDD, PlanMode.args(self, stages={"code": stage("code", [])}, resume={
            "approved": [{"id": 1, "commits": ["c1"]}], "head": "h1", "base": "b0", "patches": {"2": "/p/task-2.patch"}}), {})
        self.assertIn({"id": 2, "status": "blocked", "commits": [], "patch": "/p/task-2.patch"}, result["tasks"])

    def test_a_writer_that_answers_on_the_second_call_took_part(self):
        result, _ = self.run_workflow(SDD, PlanMode.args(self, stages={"code": stage("code", [SONNET])}), {
            "default": [PlanMode.analysis(self, task(1))], "pack:impl": [None, report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertNotIn("skippedModels", result)

    def test_a_writer_that_gives_no_answer_makes_way_for_the_next(self):
        result, calls = self.run_workflow(SDD, PlanMode.args(self, stages=self.CODE()), {
            "default": [PlanMode.analysis(self, task(1))], "pack:impl": [None, report("h1", "/tmp/p/r1.md")], "pack:rev": [APPROVED]})
        self.assertEqual([c["model"] for c in calls if c["label"] == "impl#1"], ["sonnet", "opus"])
        self.assertEqual([(s["stage"], s["model"]) for s in result["skippedModels"]], [("code", SONNET)])

    def test_a_stop_for_want_of_models_keeps_the_approved_work_of_a_resumed_run(self):
        result, _ = self.run_workflow(SDD, PlanMode.args(self, stages={"code": stage("code", [])}, resume={
            "approved": [{"id": 1, "commits": ["c1"]}], "head": "h1", "base": "b0"}), {})
        self.assertEqual((result["status"], result["tasks"], result["head"], result["range"]),
                         ("blocked", [{"id": 1, "status": "approved", "commits": ["c1"]}], "h1", "b0..h1"))

    def test_args_models_still_win_for_their_role(self):
        got = self.plan({**self.CODE(), "review": stage("review", [OPUS])}, models={"reviewer": "haiku", "implementer": "haiku"})
        self.assertEqual((got["impl#1"], got["review#1.0"]), ("haiku", "haiku"))

    def test_a_stage_without_an_entry_goes_as_before(self):
        _, calls = self.run_workflow(SDD, self.args(stages={"finalReview": {"source": "none", "run": []}}), {"pack:rev": [self.OK]})
        self.assertEqual([(c["agentType"], c["model"]) for c in calls], [("pack:rev", None)])


if __name__ == "__main__":
    unittest.main()
