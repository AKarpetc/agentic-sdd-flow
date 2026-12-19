"""The entry skills size with size.py, write numbered criteria, and pass the resolved workflow args on."""

import json
import os
import re
import unittest

import _paths

FEATURE_DIR = os.path.join(_paths.DOTNET_ROOT, "skills", "dotnet-feature")
CORE_REFS = os.path.join(_paths.CORE_ROOT, "skills", "feature", "references")


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def feature():
    return read(os.path.join(FEATURE_DIR, "SKILL.md"))


def sizing():
    """The .NET part of sizing: risk paths, worked examples, measured costs."""
    return read(os.path.join(FEATURE_DIR, "references", "sizing.md"))


def core_sizing():
    return read(os.path.join(CORE_REFS, "sizing.md"))


def core_criteria():
    return read(os.path.join(CORE_REFS, "acceptance-criteria.md"))


class Sizing(unittest.TestCase):
    def test_the_gate_runs_size_py_with_the_pack_manifest_and_the_routing_cap(self):
        self.assertIn("<coreRoot>/skills/feature/references/sizing.md", feature())
        text = core_sizing()
        self.assertIn("bin/size.py --pack-manifest", text)
        self.assertIn("--cap <routing.maxAutoTier>", text)
        for word in ("`ambiguous`", "`candidates`", "`capped_from`", "`reasons`"):
            self.assertIn(word, text)
        self.assertIn("at most two tool calls, then the sizing block", text)

    def test_the_five_question_judgement_is_gone(self):
        self.assertNotIn("Answer the five questions", feature())
        self.assertNotIn("the five questions", sizing())
        self.assertNotIn("the five questions", core_sizing())

    def test_the_reference_carries_the_script_thresholds_and_the_worked_examples(self):
        for threshold in ("≤ 2", "3–5", "> 5", "risk.store", "risk.contract", "risk.migration", "risk.infra",
                          "≥ 2 projects", "new file"):
            self.assertIn(threshold, core_sizing())
        text = sizing()
        rows = {
            "returns 500 when the order is missing": "`quick`",
            "orders/total": "`mix`",
            "Cancel an order": "`standard`",
            "Add promotions to pricing": "`standard`",
            "gRPC contract": "`deep`",
            "`Archived` flag": "`deep`",
        }
        for brief, route in rows.items():
            line = next((ln for ln in text.splitlines() if brief in ln and ln.startswith("|")), "")
            self.assertTrue(line, brief)
            self.assertTrue(line.rstrip().rstrip("|").strip().endswith(route), line)

    def test_the_measured_cost_tables_stay(self):
        text = sizing()
        for figure in ("$2.23", "$7.38", "$31.51", "≈ $25–32"):
            self.assertIn(figure, text)


class AcceptanceCriteria(unittest.TestCase):
    def test_the_spec_lists_ears_criteria_and_the_plan_tasks_name_them(self):
        text = core_criteria()
        self.assertIn("## Acceptance criteria", text)
        self.assertIn("AC-1: When <trigger>, the <system> shall <response>", text)
        self.assertIn("EARS", text)
        self.assertIn("AC: AC-1, AC-3", text)
        self.assertIn("workflowArgs.acTag", text)
        self.assertIn('[Trait("AC", "AC-1")]', feature())

    def test_the_quick_route_traces_before_its_commit(self):
        text = feature()
        quick = text.split("## 3q.", 1)[1].split("## 3m.", 1)[0]
        self.assertIn("bin/trace.py --spec", quick)
        self.assertLess(quick.index("trace.py"), quick.index("Commit as"))


class WorkflowArgs(unittest.TestCase):
    def test_every_sdd_call_spreads_the_resolved_workflow_args(self):
        calls = re.findall(r"Workflow\(\{ name: 'asf-dotnet:dotnet-sdd', args: \{[^}]*\} \}\)", feature())
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(call.count("...workflowArgs") == 1 for call in calls), calls)

    def test_the_pack_skill_resolves_on_its_own_when_called_directly(self):
        text = feature()
        self.assertIn("bin/resolve.py", text)
        self.assertIn("agentic-sdd-flow plugin root", text)

    def test_the_core_skill_hands_the_resolve_output_over(self):
        text = read(os.path.join(_paths.CORE_ROOT, "skills", "feature", "SKILL.md"))
        for key in ("coreRoot", "packRoot", "workflowArgs", "routing", "pack.manifest", "--resume"):
            self.assertIn(key, text)


class RouteSteps(unittest.TestCase):
    def test_every_workflow_route_continues_at_the_run_state_step(self):
        text = feature()
        self.assertNotIn("Continue at step 5", text)
        self.assertIn("## 4. Run state and resume", text)
        for section, end in (("## 3m.", "## 3l."), ("## 3l.", "## 3s."), ("## 3s.", "## 3d.")):
            with self.subTest(section):
                self.assertIn("Continue at step 4", text.split(section, 1)[1].split(end, 1)[0])

    def test_a_forced_tier_can_be_mix(self):
        text = feature()
        self.assertEqual(text.count("--tier quick|light|mix|standard|deep"), 2)
        self.assertNotIn("--tier quick|light|standard|deep", text)


PACK_ROOTS = (_paths.DOTNET_ROOT, _paths.TS_ROOT, _paths.PY_ROOT, _paths.SWIFT_ROOT)
SHARED_REFERENCES = ("sizing.md", "acceptance-criteria.md", "stop-report.md", "standard-route.md")


def entry_skill(pack_root):
    """The pack's entry skill and its alias workflow, both named in pack.json."""
    with open(os.path.join(pack_root, "pack.json"), encoding="utf-8") as handle:
        pack = json.load(handle)
    name = pack["entrySkill"].split(":", 1)[1]
    return name, pack["workflow"], read(os.path.join(pack_root, "skills", name, "SKILL.md"))


class SharedReferences(unittest.TestCase):
    """Every pack's entry skill follows the core's sizing, criteria and stop-report references instead of a copy."""

    def test_the_core_ships_the_shared_references_without_language_wording(self):
        for name in SHARED_REFERENCES:
            with self.subTest(name):
                text = read(os.path.join(CORE_REFS, name))
                self.assertEqual(re.findall(r"dotnet|roslyn|nuget|\.slnx?\b|csproj|xunit|\bnpm\b|pytest|xcode|\.cs\b",
                                            text, re.IGNORECASE), [])

    def test_every_entry_skill_points_at_the_core_references(self):
        for root in PACK_ROOTS:
            name, _, text = entry_skill(root)
            with self.subTest(name):
                for ref in SHARED_REFERENCES:
                    self.assertIn("<coreRoot>/skills/feature/references/" + ref, text)
                self.assertFalse(os.path.exists(os.path.join(root, "skills", name, "references", "stop-report.md")),
                                 "the stop report lives in the core only")

    def test_the_stop_report_shows_the_run_usage_line_after_the_gates(self):
        text = read(os.path.join(CORE_REFS, "stop-report.md"))
        self.assertIn("python3 <coreRoot>/bin/usage-report.py --latest --format line", text)
        header = text.split("## Header", 1)[1].split("## Per status", 1)[0]
        self.assertLess(header.index("Gates:"), header.index("Usage:"))
        self.assertIn("`Usage: not measured`", text)
        self.assertIn("non-zero", text)
        self.assertIn("subagents only", text)

    def test_the_usage_line_names_its_session_because_the_newest_journal_may_be_another_sessions(self):
        text = read(os.path.join(CORE_REFS, "stop-report.md"))
        header = text.split("## Header", 1)[1].split("## Per status", 1)[0]
        self.assertRegex(header, r"Usage: +Agents: .* · session \S+ · last finished \d{4}-\d\d-\d\dT")
        self.assertIn("may belong to another session", text)

    def test_every_entry_skill_spreads_workflow_args_into_each_alias_call(self):
        for root in PACK_ROOTS:
            name, workflow, text = entry_skill(root)
            with self.subTest(name):
                calls = re.findall(r"Workflow\(\{ name: '%s', args: \{[^}]*\} \}\)" % re.escape(workflow), text)
                self.assertEqual(len(calls), 3, "the mix, light and standard routes")
                self.assertTrue(all(call.count("...workflowArgs") == 1 for call in calls), calls)
                self.assertIn("mode: 'review'", text)
                self.assertIn("mode: 'light'", text)

    def test_every_entry_skill_sizes_traces_and_resumes_the_same_way(self):
        for root in PACK_ROOTS:
            name, workflow, text = entry_skill(root)
            with self.subTest(name):
                for needle in ("bin/resolve.py", "bin/size.py", "--pack-manifest <pack.manifest>", "bin/trace.py --spec",
                               "--resume", ".superpowers/sdd/run-state.json", "--tier quick|light|mix|standard|deep",
                               "## 4. Run state and resume", "evidence-reconciler"):
                    self.assertIn(needle, text)
                quick = text.split("## 3q.", 1)[1].split("## 3m.", 1)[0]
                self.assertLess(quick.index("trace.py"), quick.index("Commit as"))
                self.assertIn("`call.name` = `%s`" % workflow, text)


class StandardRoute(unittest.TestCase):
    """The standard route writes spec and plan directly from a complete brief and reviews the plan once."""

    def setUp(self):
        self.text = " ".join(read(os.path.join(CORE_REFS, "standard-route.md")).split())

    def test_a_complete_brief_skips_the_brainstorm_questions(self):
        self.assertIn("states the behaviour completely", self.text)
        self.assertIn("skip the `superpowers:brainstorming` questions", self.text)
        self.assertIn("## Acceptance criteria", self.text)

    def test_tasks_are_not_split_for_size_below_the_threshold(self):
        self.assertIn("150 changed production lines", self.text)
        self.assertIn("more than 12 files", self.text)

    def test_one_plan_review_and_a_second_only_for_blocking_findings_from_a_fresh_agent(self):
        self.assertIn("a second only for critical or important findings", self.text)
        self.assertIn("fresh `agentic-sdd-flow:plan-reviewer`", self.text)
        self.assertIn("prior verdict", self.text)
        self.assertIn("Never `SendMessage`", self.text)

    def test_every_standard_section_follows_the_reference(self):
        for root in PACK_ROOTS:
            name, _, text = entry_skill(root)
            with self.subTest(name):
                section = text.split("## 3s.", 1)[1].split("## 3d.", 1)[0]
                self.assertIn("<coreRoot>/skills/feature/references/standard-route.md", section)
                self.assertNotIn("dispatch the reviewer once more", section)

    def test_the_plan_reviewer_rates_size_below_the_threshold_minor_at_most(self):
        text = read(os.path.join(_paths.CORE_ROOT, "agents", "plan-reviewer.md"))
        size = next(line for line in text.splitlines() if line.startswith("| Size |"))
        self.assertIn("150 changed production lines", size)
        self.assertIn("12 files", size)
        self.assertIn("minor", size)
        self.assertNotIn("≤ ~6 files", size)


class ActivePackMark(unittest.TestCase):
    """Every workflow route marks the run's pack before the workflow, refreshes it per return and clears it."""

    def test_every_entry_skill_marks_refreshes_and_clears_in_its_run_section(self):
        for root in PACK_ROOTS:
            name, _, text = entry_skill(root)
            with self.subTest(name):
                run = text.split("## 4. Run state and resume", 1)[1].split("## 5.", 1)[0]
                for needle in ("--mark-active <runId>", "--mark-file", "--clear-active <runId>",
                               "<TASK-KEY>-<UTC yyyymmddHHMM>"):
                    self.assertIn(needle, run)
                self.assertIn("exit 3", run.lower())

    def test_every_entry_skill_lets_the_user_release_a_stale_run_and_never_releases_it_itself(self):
        for root in PACK_ROOTS:
            name, _, text = entry_skill(root)
            with self.subTest(name):
                run = " ".join(text.split("## 4. Run state and resume", 1)[1].split("## 5.", 1)[0].split())
                self.assertIn("On exit 3 show the stderr message and stop; the user may release a stale run with "
                              "the `--clear-active` command it names. Never run that command on your own.", run)

    def test_the_quick_route_does_not_mark(self):
        for root in PACK_ROOTS:
            name, _, text = entry_skill(root)
            with self.subTest(name):
                quick = text.split("## 3q.", 1)[1].split("## 3m.", 1)[0]
                self.assertNotIn("--mark-active", quick)

    def test_the_run_state_keeps_the_run_id_for_resume(self):
        text = read(os.path.join(CORE_REFS, "stop-report.md"))
        state = text.split("## Run state", 1)[1].split("## Resume", 1)[0]
        self.assertIn('"runId"', state)
        self.assertIn("`--resume` reuses it", state)

    def test_the_core_skill_says_the_entry_skill_owns_the_mark(self):
        text = read(os.path.join(_paths.CORE_ROOT, "skills", "feature", "SKILL.md"))
        self.assertIn("--mark-active", text)
        self.assertIn("--clear-active", text)
