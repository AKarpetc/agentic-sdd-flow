"""The stop report: recorded workflow results for every status, and the entry skill text that reports each one."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

import _paths

SPEC = "/work/orders-service/docs/spec.md"
PLAN = "/work/orders-service/docs/plan.md"
PROJECT_DIR = "/work/orders-service"
ROLES = {"implementer": "pack:impl", "tests": "pack:tests", "reviewer": "pack:rev", "gapTests": "pack:tests"}
COMMANDS = {"coverageDiff": "cover {repo} --base {base} --out {out}/cov",
            "mutationDiff": "mutate {repo} --base {base} --out {out}"}
APPROVED = {"approved": True, "findings": [], "addressed": []}
GATE_PASS = {"coverage": "pass", "mutation": "pass", "reason": "", "survivors": [], "uncovered": []}
RED = {"test": "CancelOrderTests.Rejects_a_shipped_order", "output": "Failed: expected 409, got 204", "passed": False}
GREEN = {"test": "CancelOrderTests.Rejects_a_shipped_order", "output": "Passed: 1", "passed": True}


def task(tid, depends=None):
    return {"id": tid, "title": "Task %d" % tid, "briefPath": "%s/.superpowers/sdd/brief-%d.md" % (PROJECT_DIR, tid),
            "files": ["src/Orders/T%d.cs" % tid], "kind": "code", "dependsOn": depends or [], "acIds": ["AC-%d" % tid]}


def analysis(*tasks, **extra):
    return {"baseSha": "a1b2c3d", "contextPack": PROJECT_DIR + "/.superpowers/sdd/context-pack.md",
            "tasks": list(tasks), "conflicts": [], "acIds": ["AC-%d" % t["id"] for t in tasks], **extra}


def report(head, tid, **extra):
    return {"status": "done", "commits": ["c" + head], "headSha": head, "files": ["src/Orders/T%d.cs" % tid],
            "concerns": "", "questions": [], "reportPath": "%s/.superpowers/sdd/task-%d-report.md" % (PROJECT_DIR, tid),
            "red": RED, "green": GREEN, "acIds": ["AC-%d" % tid], **extra}


def args(**extra):
    return {"project": "Orders.Api", "projectDir": PROJECT_DIR, "taskKey": "PROJ-123", "plan": PLAN, "spec": SPEC,
            "skipPlanReview": True, "roles": ROLES, "coreRoot": "/core", "commands": COMMANDS, "packRoot": "/pack",
            **extra}


FINDING = {"id": "F1", "file": "src/Orders/T2.cs", "line": 14, "severity": "important", "kind": "defect",
           "issue": "a cancelled order can be cancelled again"}
REAL = {"real": True, "confidence": "high", "evidence": "CancelOrder has no state check"}
CHAIN = (task(1), task(2, [1]), task(3, [2]))

SCENARIOS = {
    "done": (args(), {
        "default": [analysis(task(1), task(2, [1]))],
        "pack:rev": [APPROVED, APPROVED, {"approved": True, "addressed": [], "findings": [
            {"id": "M1", "file": "src/Orders/T1.cs", "line": 3, "severity": "minor", "kind": "style",
             "issue": "rename `res` to `result`"}]}],
    }, {"impl#1": [report("h1", 1)], "impl#2": [report("h2", 2)], "gates": [GATE_PASS]}),
    "blocked": (args(), {
        "default": [analysis(*CHAIN)],
        "pack:rev": [APPROVED],
    }, {"impl#1": [report("h1", 1)],
        "impl#2": [report("h1", 2, status="blocked", commits=[],
                          questions=["Should a cancelled order release its reserved stock?"])]}),
    "blocked-no-ac-ids": (args(), {
        "default": [analysis(*CHAIN, acIds=[])],
    }, {}),
    "blocked-missing-commits": (args(resume={"approved": [{"id": 1, "commits": ["ch1"]}], "head": "h1",
                                             "base": "a1b2c3d"}), {
        "default": [analysis(*CHAIN, resumeMissing=[1])],
    }, {}),
    "contradiction": (args(), {
        "default": [analysis(*CHAIN)],
        "pack:rev": [APPROVED],
        "agentic-sdd-flow:evidence-reconciler": [{
            "verdict": "code", "confidence": "high",
            "evidence": [{"source": "tests/Orders.Tests/CancelOrderTests.cs:41", "tier": "executed", "supports": "code"},
                         {"source": "docs/adr/0007-cancellation.md", "tier": "decided", "supports": "code"}],
            "rationale": "A test and an ADR keep a shipped order cancellable for 24 hours.",
            "action": "Ask the brief's author whether the 24-hour window still holds.",
            "staleSources": [], "questions": ["Is the 24-hour window for shipped orders still wanted?"]}],
    }, {"impl#1": [report("h1", 1)],
        "impl#2": [report("h1", 2, status="needs_context", commits=[], contradictions=[
            {"claim": "A shipped order cannot be cancelled.",
             "observed": "CancelOrderHandler.cs:52 cancels a shipped order within 24 hours",
             "sources": ["tests/Orders.Tests/CancelOrderTests.cs:41", "docs/adr/0007-cancellation.md"]}])]}),
    "unstable": (args(maxFixRounds=1), {
        "default": [analysis(task(1), task(2, [1]))],
        "pack:rev": [APPROVED, {"approved": False, "addressed": [], "findings": [FINDING]},
                     {"approved": False, "addressed": [{"id": "F1", "addressed": False}], "findings": [FINDING]},
                     APPROVED],
        "agentic-sdd-flow:findings-verifier": [REAL, REAL],
    }, {"impl#1": [report("h1", 1)], "impl#2": [report("h2", 2)], "fix#2.1": [report("h3", 2)],
        "gates": [GATE_PASS]}),
    "plan_rejected": (args(skipPlanReview=False), {
        "default": [analysis(*CHAIN, acIds=["AC-1", "AC-2", "AC-3", "AC-4"])],
        "agentic-sdd-flow:plan-reviewer": [{"approved": False, "summary": "AC-4 has no task", "findings": [
            {"id": "P1", "severity": "important", "area": "traceability",
             "issue": "AC-4 is not referenced by any task"}]}],
    }, {}),
}

HARNESS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "workflow-harness.mjs")
SDD = os.path.join(_paths.CORE_ROOT, "workflows", "sdd.js")
RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "results")
RECORD = os.environ.get("ASF_RECORD_RESULTS") == "1"


def fixture_path(name):
    return os.path.join(RESULTS, name + ".json")


def load(name):
    with open(fixture_path(name), encoding="utf-8") as handle:
        return json.load(handle)


def run_scenario(name):
    workflow_args, answers, by_label = SCENARIOS[name]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "scenario.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"args": workflow_args, "answers": answers, "byLabel": by_label}, handle)
        proc = subprocess.run(["node", HARNESS, SDD, path], capture_output=True, text=True, timeout=60)
    out = json.loads(proc.stdout)
    if "error" in out:
        raise AssertionError(out["error"])
    return out["result"]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class RecordedResults(unittest.TestCase):
    """Each fixture is what sdd.js returns for its scenario; rerun with ASF_RECORD_RESULTS=1 to re-record."""

    def test_every_fixture_is_the_workflow_result_of_its_scenario(self):
        for name in SCENARIOS:
            with self.subTest(name):
                result = run_scenario(name)
                if RECORD:
                    with open(fixture_path(name), "w", encoding="utf-8") as handle:
                        json.dump(result, handle, indent=2, ensure_ascii=False)
                        handle.write("\n")
                self.assertEqual(result, load(name), "sdd.js changed its result: re-record with ASF_RECORD_RESULTS=1")

    def test_the_fixtures_cover_every_status_of_the_stop_report(self):
        statuses = {load(name)["status"] for name in SCENARIOS}
        self.assertEqual(statuses, {"done", "blocked", "contradiction", "unstable", "plan_rejected"})


FEATURE_DIR = os.path.join(_paths.DOTNET_ROOT, "skills", "dotnet-feature")

# Per fixture: the result fields the report shows, the rulings that pick the block, and the exact answer forms.
REPORTED = {
    "done": {"fields": ["range", "tasks", "gates", "deferred"], "answers": []},
    "blocked": {"fields": ["openQuestions", "rulings"], "answers": ["`T<id>: <answer>`"]},
    "blocked-no-ac-ids": {"fields": ["openQuestions"], "ruling": "no_ac_ids",
                          "answers": ["`number them`", "`no AC`"]},
    "blocked-missing-commits": {"fields": ["openQuestions"], "ruling": "missing_commits",
                                "answers": ["`restored`", "`redo T<id>`"]},
    "contradiction": {"fields": ["reconciled", "openQuestions"],
                      "entry": ["claim", "observed", "verdict", "confidence", "evidence", "staleSources", "questions"],
                      "answers": ["`T<id>: brief`", "`T<id>: code`"]},
    "unstable": {"fields": ["openFindings", "rulings"], "ruling": "unstable",
                 "answers": ["`T<id>: fix`", "`T<id>: park`", "`stop`"]},
    "plan_rejected": {"fields": ["openQuestions", "planVerdict"], "answers": ["`fix plan`", "`run as is`"]},
}
COMMON = ["route", "status", "branch", "range", "tasks", "gates", "deferred"]


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class SkillReportsEveryStatus(unittest.TestCase):
    """The entry skill's stop report names, for each recorded status, what it shows and how the user answers."""

    def text(self):
        return read(os.path.join(FEATURE_DIR, "SKILL.md")) + read(os.path.join(FEATURE_DIR, "references", "stop-report.md"))

    def test_every_report_has_the_common_header(self):
        text = self.text()
        for field in COMMON:
            self.assertIn("`%s`" % field, text)
        self.assertIn("not pushed", text)

    def test_each_status_names_its_fields_and_its_answer_forms(self):
        text = self.text()
        for name, contract in REPORTED.items():
            with self.subTest(name):
                result = load(name)
                self.assertIn("`%s`" % result["status"], text)
                for field in contract["fields"]:
                    self.assertIn("`%s`" % field, text)
                    self.assertTrue(result.get(field), "%s: the fixture has no %s to report" % (name, field))
                if "ruling" in contract:
                    self.assertIn("`%s`" % contract["ruling"], text)
                    self.assertIn(contract["ruling"], json.dumps(result["rulings"]))
                for key in contract.get("entry", []):
                    self.assertIn("`%s`" % key, text)
                    self.assertIn(key, result["reconciled"][0])
                for answer in contract["answers"]:
                    self.assertIn(answer, text)

    def test_the_report_stays_in_the_session(self):
        text = self.text()
        self.assertIn("only in this session", text)
        self.assertIn("superpowers:finishing-a-development-branch", text)

    def test_the_skill_writes_run_state_and_resumes_from_it(self):
        text = self.text()
        self.assertIn(".superpowers/sdd/run-state.json", text)
        for key in ("status", "route", "tasks", "head", "range", "openFindings", "openQuestions", "waves", "gates"):
            self.assertIn("`%s`" % key, text)
        self.assertIn("--resume", text)
        self.assertIn("range.split('..')[0]", text)
        self.assertIn("skipPlanReview: true", text)
        for key in ("args.answers", "args.truth", "args.resume"):
            self.assertIn(key, text)

    def test_an_empty_range_keeps_the_previous_base_and_a_stopped_task_gets_its_patch(self):
        text = self.text()
        self.assertIn("the previous file's `base` when `range` is empty", text)
        self.assertIn("base: state.base", text)
        self.assertIn("patches: Object.fromEntries(state.tasks.filter(t => t.patch", text)

    def test_restored_and_redo_resume_differently(self):
        result = load("blocked-missing-commits")
        self.assertEqual(result["tasks"][0]["status"], "approved")
        self.assertTrue(result["tasks"][0]["missing"])
        text = self.text()
        self.assertIn("the task stays in `resume.approved` and its commits are checked again", text)
        self.assertIn("resume without that task in `resume.approved`", text)

    def test_parking_final_findings_ends_the_run(self):
        row = [line for line in self.text().splitlines() if line.startswith("| `final: park`")]
        self.assertEqual(len(row), 1)
        self.assertIn("no resume", row[0])
        self.assertIn("not pushed", row[0])

    def test_a_contradiction_report_lists_the_other_open_questions(self):
        section = self.text().split("### `contradiction`", 1)[1].split("### `unstable`", 1)[0]
        self.assertIn("every other entry of `openQuestions`", section)
