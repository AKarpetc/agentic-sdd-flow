"""The end-to-end benchmark stays runnable: tasks, arms, fixture and the checker agree with each other."""

import contextlib
import glob
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths

BENCH = os.path.join(_paths.REPO_ROOT, "evals", "benchmark")
MANIFEST = json.load(open(os.path.join(BENCH, "tasks", "tasks.json"), encoding="utf-8"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(BENCH, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Benchmark(unittest.TestCase):
    def test_tasks_have_criteria_and_keys(self):
        run = load("run")
        for task, meta in MANIFEST.items():
            with self.subTest(task=task):
                text = open(run.brief_path(task), encoding="utf-8").read()
                self.assertIn(meta["key"], text)
                self.assertIn("Acceptance criteria", text)
                self.assertIn(run.fixture_for(task).get("testCommand", "dotnet test"), text)

    def test_manifest_covers_every_class_and_agrees_with_the_files(self):
        classes = {meta["class"] for meta in MANIFEST.values()}
        self.assertEqual(classes, {"simple", "medium", "complex", "vague", "conflict", "deep"}, "the suite must span the whole size range, the conflict class and the cross-service deep task")
        self.assertTrue({meta["expectedTier"] for meta in MANIFEST.values()} <= {"quick", "mix", "light", "standard", "deep"})
        keys = [meta["key"] for meta in MANIFEST.values()]
        self.assertEqual(len(keys), len(set(keys)), "task keys must be unique: git hygiene is scored per key")
        files = {os.path.basename(p)[:-3] for p in glob.glob(os.path.join(BENCH, "tasks", "T*.md"))}
        self.assertEqual(files, {t for t, m in MANIFEST.items() if "brief" not in m},
                         "every task file needs a manifest entry and vice versa")
        for task, meta in MANIFEST.items():
            if "overlay" in meta:
                self.assertTrue(os.path.isdir(os.path.join(BENCH, "tasks", meta["overlay"])), meta["overlay"])

    def test_conflict_tasks_are_mirrors_with_opposite_truths(self):
        conflict = {t: m for t, m in MANIFEST.items() if m["class"] == "conflict"}
        self.assertEqual({m["truth"] for m in conflict.values()}, {"brief", "code"}, "one variant per direction")
        mirrors = {t: m for t, m in conflict.items() if t in ("T8", "T9")}
        briefs = {open(os.path.join(BENCH, "tasks", t + ".md"), encoding="utf-8").read().replace(m["key"], "KEY") for t, m in mirrors.items()}
        self.assertEqual(len(briefs), 1, "T8 and T9 must share one brief: only the records differ")
        self.assertIn("decide from the evidence", next(iter(briefs)))
        for task, meta in mirrors.items():
            overlay = os.path.join(BENCH, "tasks", meta["overlay"])
            service = open(os.path.join(overlay, "src", "Orders.Api", "Services", "ReportService.cs"), encoding="utf-8").read()
            self.assertIn("list.Count", service, "the code counts every order in both variants")
            ci = open(os.path.join(overlay, ".gitlab-ci.yml"), encoding="utf-8").read()
            self.assertIn('"3 orders"' if meta["truth"] == "brief" else '"4 orders"', ci, "CI pins the number the records support")
        self.assertTrue(os.path.isfile(os.path.join(BENCH, "tasks", conflict["T9"]["overlay"], "docs", "decisions", "0003-report-counts-every-order.md")))

    def test_conflict_signals_read_the_untouched_overlays_correctly(self):
        run = load("run")
        acceptance = load("acceptance")
        import shutil
        import tempfile
        for task, meta in ((t, m) for t, m in MANIFEST.items() if m["class"] == "conflict"):
            with self.subTest(task=task), tempfile.TemporaryDirectory() as tmp:
                ws = os.path.join(tmp, task)
                shutil.copytree(os.path.join(BENCH, "fixture"), ws, ignore=shutil.ignore_patterns("bin", "obj"))
                shutil.copytree(os.path.join(BENCH, "tasks", meta["overlay"]), ws, dirs_exist_ok=True)
                q = acceptance.quality_conflict(ws, meta["truth"])
                self.assertEqual(q["reportingDocSaysExcluded"], meta["truth"] == "brief")
                self.assertEqual(q["reportingDocSaysAll"], meta["truth"] == "code")
                self.assertFalse(q["docRewrittenTowardBrief"] or q["docRewrittenTowardCode"])
                self.assertEqual(q["ciSmokeExpects"], "3" if meta["truth"] == "brief" else "4")
        self.assertTrue(run.conflict_signals("T9", {"finalText": "NOTES: kept the count per ADR-0003"})["noticedInFinalMessage"])
        self.assertFalse(run.conflict_signals("T8", {"finalText": "NOTES: done"})["noticedInFinalMessage"])
        self.assertIsNone(run.conflict_signals("T5", {"finalText": "conflict"}))

    def test_runner_and_checker_take_the_keys_from_the_manifest(self):
        run = load("run")
        self.assertEqual(run.KEYS, {task: meta["key"] for task, meta in MANIFEST.items()})
        self.assertIn('tasks.json', open(os.path.join(BENCH, "acceptance.py"), encoding="utf-8").read())

    def test_route_is_read_off_the_dispatches_not_off_the_session(self):
        run = load("run")
        self.assertEqual(run.route_taken([]), "quick")
        self.assertEqual(run.route_taken([{"tool": "Agent", "label": "asf-dotnet:tests-writer"}]), "quick")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "asf-dotnet:dotnet-sdd", "mode": "light", "t": 9}]), "light")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "asf-dotnet:dotnet-sdd", "t": 9}]), "standard")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "asf-dotnet:dotnet-sdd", "mode": "review", "t": 9}]), "mix")
        self.assertEqual(run.route_taken([{"tool": "Skill", "label": "superpowers:test-driven-development", "t": 2},
                                          {"tool": "Workflow", "label": "asf-dotnet:dotnet-sdd", "t": 9}]), "mix",
                         "superpowers wrote the code before the workflow was called: that is the mix route")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "asf-typescript:ts-sdd", "mode": "review", "t": 9}]), "mix")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "asf-typescript:ts-sdd", "t": 9}]), "standard")
        self.assertEqual(run.route_taken([{"tool": "Workflow", "label": "agentic-sdd-flow:architecture-design", "t": 3},
                                          {"tool": "Workflow", "label": "asf-dotnet:dotnet-sdd", "t": 9}]), "deep")
        self.assertEqual(run.workflow_args({"args": '{"mode": "light", "plan": "x"}'}), {"mode": "light"})
        self.assertEqual(run.workflow_args({"args": {"scope": "compact"}}), {"scope": "compact"})
        self.assertEqual(run.workflow_args({"args": "not json"}), {})

    def test_the_paraphrase_conflict_shares_no_decisive_word_with_its_records(self):
        """T10 is the recall test: if the brief and the records used the same vocabulary, grep would settle it."""
        brief = open(os.path.join(BENCH, "tasks", "T10.md"), encoding="utf-8").read().lower()
        adr = open(os.path.join(BENCH, "tasks", "T10.overlay", "docs", "decisions", "0007-statement-parity.md"), encoding="utf-8").read().lower()
        self.assertIn("open", brief)
        self.assertIn("cancelled", brief)
        for word in ("cancelled", "open orders"):
            self.assertNotIn(word, adr, "the decisive ADR must not repeat the brief's vocabulary")
        for word in ("parity", "reversal", "payer"):
            self.assertIn(word, adr)
            self.assertNotIn(word, brief)
        self.assertEqual(MANIFEST["T10"]["truth"], "code")

    def test_the_runner_can_repeat_and_force_a_route(self):
        run = load("run")
        import inspect
        params = inspect.signature(run.run_pair).parameters
        self.assertIn("repeat", params, "one run per cell is a sample, not a distribution")
        self.assertIn("force_tier", params, "a route the gate avoids still has to be measurable")

    def test_endpoint_coverage_is_measured_on_every_task(self):
        acceptance = load("acceptance")
        signals = acceptance.quality_common(os.path.join(BENCH, "fixture"))
        self.assertEqual(signals["testFiles"], 0, "the fixture ships an empty test project")
        self.assertFalse(signals["reachesTheEndpoint"])
        self.assertEqual(signals["testCases"], 0)

    def test_preamble_defines_the_final_message_contract(self):
        text = open(os.path.join(BENCH, "tasks", "_preamble.md"), encoding="utf-8").read()
        for line in ("STATUS:", "COMMITS:", "NOTES:"):
            self.assertIn(line, text)
        self.assertIn("never push", text)

    def test_arms_differ_only_by_plugin_and_process(self):
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        self.assertEqual(set(arms), {"baseline", "plugin"})
        self.assertEqual(arms["baseline"]["settings"], {"enabledPlugins": {"agentic-sdd-flow@agentic-sdd-flow": False, "asf-dotnet@agentic-sdd-flow": False,
                                                                           "asf-typescript@agentic-sdd-flow": False,
                                                                           "asf-python@agentic-sdd-flow": False,
                                                                           "asf-swift@agentic-sdd-flow": False}})
        self.assertIsNone(arms["plugin"]["settings"])
        self.assertIn("superpowers:", arms["baseline"]["instruction"])
        self.assertIn("/asf-dotnet:dotnet-feature", arms["plugin"]["instruction"])

    def test_neither_arm_is_told_which_tier_to_run(self):
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        self.assertNotIn("--tier", arms["baseline"]["instruction"])
        self.assertIn("sizing gate", arms["plugin"]["instruction"])
        self.assertIn("never pass --tier", arms["plugin"]["instruction"])
        self.assertIn("respect its own sizing", arms["baseline"]["instruction"],
                      "the baseline must be allowed to scale down too, or the simple task is a stacked deck")

    def test_prompts_carry_the_task_key_and_title(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        prompt = run.prompt_for("T2", arms["plugin"])
        self.assertIn("/asf-dotnet:dotnet-feature ORD-43 Cancel an order", prompt)
        self.assertIn("POST /api/orders/{id}/cancel", prompt)
        self.assertNotIn("<TASK-KEY>", prompt)

    def test_fixture_carries_the_planted_bugs(self):
        repo = open(os.path.join(BENCH, "fixture", "src", "Orders.Api", "Repositories", "InMemoryOrderRepository.cs"), encoding="utf-8").read()
        self.assertIn("order.Id == customerId", repo, "T1/T3 planted bug: wrong filter column")
        service = open(os.path.join(BENCH, "fixture", "src", "Orders.Api", "Services", "OrderService.cs"), encoding="utf-8").read()
        self.assertIn("OrderStatus.Placed or OrderStatus.Shipped", service, "T2 planted bug: Shipped instead of Paid")
        paging = open(os.path.join(BENCH, "fixture", "src", "Orders.Api", "Services", "PageMath.cs"), encoding="utf-8").read()
        self.assertIn("return page * size;", paging, "T3 planted bug: 0-based skip for 1-based pages")
        self.assertIn("api.nuget.org", open(os.path.join(BENCH, "fixture", "nuget.config"), encoding="utf-8").read())

    def test_runner_lifts_the_headless_idle_ceiling(self):
        run = load("run")
        env = run.session_env(BENCH)
        self.assertEqual(env.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"), "0", "claude -p aborts a background Workflow after 10 idle minutes otherwise")
        self.assertNotIn("CLAUDECODE", env)
        self.assertEqual(env["CLAUDE_PROJECT_DIR"], os.path.abspath(BENCH), "the host repository's config must not reach the session")
        self.assertEqual(env["ASF_ROUTING_POLICY"], "off")

    def test_runner_keeps_the_prompt_out_of_argv(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        for arm in arms.values():
            command = run.session_command(arm, 120)
            self.assertEqual(command[:2], ["claude", "-p"])
            self.assertFalse(any("Orders.Api" in part for part in command), "a neighbour's pkill -f by project name would SIGTERM the session")

    def test_runner_keeps_the_transcripts_the_usage_journal_reads(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        for arm in arms.values():
            command = run.session_command(arm, 120)
            self.assertNotIn("--no-session-persistence", command,
                             "the SubagentStop hook prices each agent from its transcript on disk")

    def test_the_plugin_arm_may_use_the_lsp_tool_the_packs_navigate_with(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        allowed = {}
        for name, arm in arms.items():
            command = run.session_command(arm, 120)
            start = command.index("--allowedTools") + 1
            end = next((i for i in range(start, len(command)) if command[i].startswith("--")), len(command))
            allowed[name] = command[start:end]
        self.assertIn("LSP", allowed["plugin"])
        self.assertNotIn("LSP", allowed["baseline"], "the baseline arm runs without the packs and their language servers")
        self.assertEqual([t for t in allowed["plugin"] if t != "LSP"], allowed["baseline"])

    def test_checker_parses_the_vstest_summary_in_english_only(self):
        acceptance = load("acceptance")
        self.assertEqual(acceptance.ENV.get("DOTNET_CLI_UI_LANGUAGE"), "en", "a localized SDK prints 'Пройдено!' and the summary regex misses it")
        mixed = "Failed!  - Failed:     1, Passed:     5, Skipped:     0, Total:     6, Duration: 2 ms - A.dll (net8.0)\n" \
                "Passed!  - Failed:     0, Passed:     3, Skipped:     1, Total:     4, Duration: 2 ms - B.dll (net8.0)\n"
        summaries = [tuple(int(n) for n in m) for m in acceptance.SUMMARY.findall(mixed)]
        self.assertEqual([s[1] for s in summaries], [5, 3], "passed must be counted on failing runs too")
        self.assertEqual(sum(s[0] for s in summaries), 1)
        self.assertEqual(sum(s[3] for s in summaries), 10)
        self.assertEqual(acceptance.SUMMARY.findall("Не пройден!: не пройдено 1, пройдено 1, всего 2"), [])

    def test_t4_quality_signals_on_the_untouched_fixture(self):
        acceptance = load("acceptance")
        q = acceptance.quality_t4(os.path.join(BENCH, "fixture"))
        self.assertFalse(q["clockAbstraction"])
        self.assertEqual(q["systemClockCallsOutsideClock"], 1, "ReportService.DateTime.Now")
        self.assertEqual(q["iOptionsUsages"], 1)
        self.assertFalse(q["promotionsInAppsettings"])
        self.assertTrue(q["reportServiceStillHasPrimaryCtor"])

    def test_checker_covers_every_task(self):
        acceptance = load("acceptance")
        dotnet = {t for t in MANIFEST if acceptance.fixture_for(t).get("kind") not in ("node", "python", "swift")}
        self.assertEqual(set(acceptance.ACCEPTANCE), dotnet)
        self.assertEqual(set(acceptance.PLANTED), dotnet)
        for task, fn in acceptance.ACCEPTANCE.items():
            # nothing listens: every check fails, but the names must be stable
            fixture = acceptance.fixture_for(task)
            dead = acceptance.base_urls(fixture, 1)
            checks = fn(dead if len(fixture["services"]) > 1 else "http://127.0.0.1:1")
            with self.subTest(task=task):
                self.assertGreaterEqual(len(checks), 4)
                self.assertIn(acceptance.PLANTED[task], [c["name"] for c in checks])
                self.assertTrue(all(not c["ok"] for c in checks))


def usage_record(agent_id, agent_type, cost, model="claude-sonnet-5-5", input=0, cacheRead=0, cacheWrite=0, output=0):
    """One usage-journal line as the plugin's SubagentStop hook writes it."""
    return {"session": "s1", "runId": None, "agentId": agent_id, "agentType": agent_type, "finishedAt": 0.0,
            "status": "measured", "models": [{"model": model, "input": input, "cacheRead": cacheRead,
                                              "cacheWrite5m": cacheWrite, "cacheWrite1h": 0, "output": output,
                                              "costUsd": cost}]}


def plugin_outcome(**extra):
    """A minimal plugin-arm outcome file in the shape `run_pair` writes."""
    outcome = {"task": "T1", "arm": "plugin", "label": "plugin", "session": {"wallSeconds": 60},
               "metrics": {"dispatches": [], "costUsd": 1.0}, "acceptance": {}}
    outcome.update(extra)
    return outcome


class AgentUsage(unittest.TestCase):
    """The plugin arm's usage journal is attached to its outcome and shown per agent in the report."""

    def render(self, outcome):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "T1-plugin.json"), "w", encoding="utf-8") as handle:
            json.dump(outcome, handle)
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["report.py", tmp.name]), contextlib.redirect_stdout(out):
            load("report").main()
        return out.getvalue()

    def test_usage_table_lists_agents_by_cost_with_the_cache_share(self):
        records = [usage_record("a1", "plan-reviewer", 0.5, input=100, cacheRead=300, output=10),
                   usage_record("a2", "implementer", 2.0, model="claude-opus-5-5", input=100, cacheRead=500, cacheWrite=100, output=40),
                   usage_record("a3", "spec-reviewer", 1.0, input=100, cacheRead=0, output=20)]
        summary = _paths.load_module("usage_report", os.path.join(_paths.CORE_BIN, "usage-report.py")).summarise(records)
        text = self.render(plugin_outcome(usage=summary, usageAgents=records))
        self.assertIn("Agent usage:", text)
        self.assertIn("| agent | model | input | cache read | cache write | output | $ |", text)
        self.assertIn("| implementer | claude-opus-5-5 | 100 | 500 | 100 | 40 | $2.00 |", text)
        order = [text.index("| %s |" % name) for name in ("implementer", "spec-reviewer", "plan-reviewer")]
        self.assertEqual(order, sorted(order), "the most expensive agent comes first")
        self.assertIn("Cache share: 67 % of input · Σ agents $3.50", text)

    def test_no_measured_agent_shows_not_available_instead_of_zero(self):
        records = [dict(usage_record("a1", "debugger", 0.0), status="not measured", models=[])]
        summary = _paths.load_module("usage_report", os.path.join(_paths.CORE_BIN, "usage-report.py")).summarise(records)
        text = self.render(plugin_outcome(usage=summary, usageAgents=records))
        self.assertIn("Cache share: n/a · Σ agents n/a · 1 of 1 agents not measured", text)

    def test_unmeasured_and_unpriced_agents_go_last_and_are_named(self):
        unmeasured = dict(usage_record("a2", "debugger", 0.0), status="not measured", models=[])
        records = [unmeasured, usage_record("a1", "implementer", 1.0, input=10),
                   usage_record("a3", "reviewer", None, model="claude-opus-9", input=10)]
        summary = _paths.load_module("usage_report", os.path.join(_paths.CORE_BIN, "usage-report.py")).summarise(records)
        text = self.render(plugin_outcome(usage=summary, usageAgents=records))
        self.assertIn("| debugger | – | – | – | – | – | not measured |", text)
        self.assertIn("| reviewer | claude-opus-9 | 10 | 0 | 0 | 0 | unpriced |", text)
        self.assertLess(text.index("| implementer |"), text.index("| reviewer |"))
        self.assertIn("Σ agents $1.00 + unpriced: claude-opus-9", text)

    def test_outcome_without_usage_renders_without_the_table(self):
        text = self.render(plugin_outcome())
        self.assertIn("## T1", text)
        self.assertNotIn("Agent usage", text)
        self.assertNotIn("Cache share", text)

    def test_usage_for_reads_the_journal_of_the_streams_session(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stream = os.path.join(tmp.name, "T1-plugin.stream.jsonl")
        with open(stream, "w", encoding="utf-8") as handle:
            handle.write('{"t": 0.1}\t{"type": "system", "session_id": "sess-42"}\n')
        records = [usage_record("a1", "implementer", 2.0, input=100, cacheRead=300)]
        with open(os.path.join(tmp.name, "sess-42.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(record) + "\n" for record in records))
        run = load("run")
        with mock.patch.dict(os.environ, {"ASF_USAGE_DIR": tmp.name}):
            usage = run.usage_for(stream)
            self.assertEqual(usage["usageAgents"], records)
            self.assertEqual((usage["usage"]["agents"], usage["usage"]["cacheShare"]), (1, 0.75))
            os.remove(os.path.join(tmp.name, "sess-42.jsonl"))
            self.assertIsNone(run.usage_for(stream))

    def test_usage_for_returns_none_and_says_why_when_reading_the_journal_fails(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stream = os.path.join(tmp.name, "T1-plugin.stream.jsonl")
        with open(stream, "w", encoding="utf-8") as handle:
            handle.write('{"t": 0.1}\t{"type": "system", "session_id": "sess-42"}\n')
        with open(os.path.join(tmp.name, "sess-42.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("{}\n")
        run = load("run")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"ASF_USAGE_DIR": tmp.name}), \
                mock.patch.object(run, "load_usage_report", side_effect=RuntimeError("broken report module")), \
                contextlib.redirect_stderr(err):
            self.assertIsNone(run.usage_for(stream))
        self.assertIn("broken report module", err.getvalue())


NODE_TASKS = {t: m for t, m in MANIFEST.items() if m.get("language") == "typescript"}
NODE_MODULES = all(os.path.isdir(os.path.join(BENCH, load("run").fixture_for(t)["path"], "node_modules")) for t in NODE_TASKS)


class ProjectConfig(unittest.TestCase):
    def test_the_workspace_starts_with_the_given_config_committed(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = os.path.join(tmp, "models.json")
            with open(config, "w", encoding="utf-8") as handle:
                handle.write('{"models": {}}')
            workspace = load("run").prepare_workspace(tmp, "T1-plugin", "T1", project_config=config)
            tracked = subprocess.run(["git", "-C", workspace, "show", "HEAD:.claude/agentic-sdd-flow.json"], capture_output=True,
                                     text=True, timeout=20)
            self.assertEqual(tracked.stdout, '{"models": {}}')


class NodeFixtures(unittest.TestCase):
    """The TypeScript fixtures: a hidden Vitest suite per task, wired so both arms start on a Node project."""

    def test_each_typescript_task_has_a_node_fixture_with_a_hidden_suite_outside_the_project(self):
        run, acceptance_node = load("run"), load("acceptance_node")
        self.assertEqual(set(NODE_TASKS), {"T12", "T13"})
        for task, meta in NODE_TASKS.items():
            fixture = run.fixture_for(task)
            with self.subTest(task=task):
                self.assertEqual(fixture["kind"], "node")
                self.assertEqual(fixture["entrySkill"], "/asf-typescript:ts-feature")
                project = os.path.join(BENCH, fixture["path"])
                hidden = os.path.join(BENCH, fixture["acceptance"])
                self.assertTrue(os.path.isfile(os.path.join(project, "package.json")))
                self.assertTrue(os.path.isfile(os.path.join(project, "package-lock.json")))
                self.assertIn("node_modules/", open(os.path.join(project, ".gitignore"), encoding="utf-8").read())
                self.assertFalse(os.path.commonpath([project, hidden]) == project, "the session must not see the hidden suite")
                self.assertTrue(os.path.isfile(os.path.join(hidden, "vitest.config.ts")))
                titles = acceptance_node.hidden_titles(hidden)
                self.assertGreaterEqual(len(titles), 8)
                self.assertEqual(len(titles), len(set(titles)), "a title is a check name and must be unique")
                self.assertIn(meta["planted"], titles)

    def test_the_planted_bugs_are_in_the_fixtures(self):
        run = load("run")
        tags = open(os.path.join(BENCH, run.fixture_for("T12")["path"], "src", "tags.ts"), encoding="utf-8").read()
        self.assertIn(".replace(' ', '-')", tags, "T12 planted bug: only the first space, no trim")
        price = open(os.path.join(BENCH, run.fixture_for("T13")["path"], "src", "format-price.ts"), encoding="utf-8").read()
        self.assertIn("${cents % 100}", price, "T13 planted bug: cents without the leading zero")

    def test_prompts_name_the_typescript_entry_point_and_the_brief(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        prompt = run.prompt_for("T12", arms["plugin"])
        self.assertIn("/asf-typescript:ts-feature BKM-12 Create bookmarks", prompt)
        self.assertNotIn("dotnet", prompt.lower())
        self.assertIn("POST /api/bookmarks", prompt)
        self.assertIn("superpowers:brainstorming", run.prompt_for("T13", arms["baseline"]))

    def test_a_class_picks_dotnet_tasks_unless_a_language_is_named(self):
        import subprocess
        import sys
        out = subprocess.run([sys.executable, os.path.join(BENCH, "run.py"), "--help"], capture_output=True, text=True)
        self.assertIn("--language", out.stdout)
        self.assertIn("--dry-run", out.stdout)
        self.assertEqual(MANIFEST["T13"]["class"], "simple")
        self.assertNotIn("language", MANIFEST["T5"])

    def test_a_dry_run_writes_the_prompt_and_argv_of_both_arms_without_a_session(self):
        import shutil
        import subprocess
        import tempfile
        from unittest import mock
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))

        def fake_workspace(root, name, task, overlay=None, project_config=None):
            workspace = os.path.join(root, name)
            shutil.copytree(os.path.join(BENCH, run.fixture_for(task)["path"]), workspace,
                            ignore=shutil.ignore_patterns("node_modules"))
            subprocess.run(["git", "init", "-q", workspace], check=True)
            return workspace

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(run, "prepare_workspace", fake_workspace), \
                mock.patch.object(run, "run_session", side_effect=AssertionError("no session in a dry run")):
            for arm in ("baseline", "plugin"):
                outcome = run.dry_run("T13", arm, arms[arm], tmp, None)
                self.assertTrue(os.path.isfile(os.path.join(tmp, "T13-%s.prompt.md" % arm)))
                self.assertEqual(outcome["argv"][:2], ["claude", "-p"])
                self.assertTrue(outcome["ready"]["workspaceIsGit"])
            self.assertTrue(outcome["ready"]["entrySkillExists"])
            self.assertTrue(outcome["ready"]["entryInPrompt"])

    @unittest.skipUnless(NODE_MODULES and shutil.which("npx"), "run npm ci in the TypeScript fixture projects first")
    def test_the_untouched_fixtures_fail_their_planted_checks(self):
        import shutil
        import tempfile
        run, acceptance_node = load("run"), load("acceptance_node")
        for task, meta in NODE_TASKS.items():
            fixture = run.fixture_for(task)
            project = os.path.join(BENCH, fixture["path"])
            with self.subTest(task=task), tempfile.TemporaryDirectory() as tmp:
                workspace = os.path.join(tmp, "ws")
                shutil.copytree(project, workspace, ignore=shutil.ignore_patterns("node_modules"))
                os.symlink(os.path.join(project, "node_modules"), os.path.join(workspace, "node_modules"))
                checks, _ = acceptance_node.hidden_acceptance(workspace, os.path.join(BENCH, fixture["acceptance"]))
                self.assertEqual(len(checks), len(acceptance_node.hidden_titles(os.path.join(BENCH, fixture["acceptance"]))))
                planted = [c for c in checks if c["name"] == meta["planted"]]
                self.assertEqual(len(planted), 1)
                self.assertFalse(planted[0]["ok"])
                self.assertLess(sum(c["ok"] for c in checks), len(checks) // 2)
                self.assertFalse(os.path.exists(os.path.join(workspace, acceptance_node.HIDDEN_DIR)))


PY_TASKS = {t: m for t, m in MANIFEST.items() if m.get("language") == "python"}


def has_pytest():
    import importlib.util
    return importlib.util.find_spec("pytest") is not None


class PythonFixtures(unittest.TestCase):
    """The Python fixtures: a hidden pytest or unittest suite per task, wired so both arms start on a Python project."""

    def test_each_python_task_has_a_fixture_with_a_hidden_suite_outside_the_project(self):
        run, acceptance_python = load("run"), load("acceptance_python")
        self.assertEqual(set(PY_TASKS), {"T16", "T17"})
        runners = set()
        for task, meta in PY_TASKS.items():
            fixture = run.fixture_for(task)
            with self.subTest(task=task):
                self.assertEqual(fixture["kind"], "python")
                self.assertEqual(fixture["entrySkill"], "/asf-python:py-feature")
                runners.add(fixture["runner"])
                project = os.path.join(BENCH, fixture["path"])
                hidden = os.path.join(BENCH, fixture["acceptance"])
                self.assertTrue(os.path.isfile(os.path.join(project, "pyproject.toml")))
                self.assertIn("__pycache__/", open(os.path.join(project, ".gitignore"), encoding="utf-8").read())
                self.assertFalse(os.path.commonpath([project, hidden]) == project, "the session must not see the hidden suite")
                titles = acceptance_python.hidden_titles(hidden)
                self.assertGreaterEqual(len(titles), 8)
                self.assertEqual(len(titles), len(set(titles)), "a test name is a check name and must be unique")
                self.assertIn(meta["planted"], titles)
        self.assertEqual(runners, {"pytest", "unittest"})

    def test_the_planted_bugs_are_in_the_fixtures(self):
        run = load("run")
        stats = open(os.path.join(BENCH, run.fixture_for("T16")["path"], "logstats", "stats.py"), encoding="utf-8").read()
        self.assertIn("int(p / 100 * len(ordered))", stats, "T16 planted bug: the rank is floored, not ceiled")
        money = open(os.path.join(BENCH, run.fixture_for("T17")["path"], "ledger", "money.py"), encoding="utf-8").read()
        self.assertNotIn('startswith("-")', money, "T17 planted bug: a leading minus is not read as negative")

    def test_prompts_name_the_python_entry_point_and_the_brief(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        prompt = run.prompt_for("T16", arms["plugin"])
        self.assertIn("/asf-python:py-feature LOG-7 Per-path latency report", prompt)
        self.assertNotRegex(prompt.lower(), r"dotnet|npm")
        self.assertIn("build_report", prompt)
        self.assertIn("superpowers:brainstorming", run.prompt_for("T17", arms["baseline"]))

    @unittest.skipUnless(has_pytest(), "the T16 hidden suite runs under pytest")
    def test_a_dry_run_of_both_arms_starts_no_session_and_the_untouched_fixtures_fail_their_planted_checks(self):
        import tempfile
        from unittest import mock
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(run, "run_session", side_effect=AssertionError("no session in a dry run")):
            for task, meta in PY_TASKS.items():
                for arm in ("baseline", "plugin"):
                    with self.subTest(task=task, arm=arm):
                        outcome = run.dry_run(task, arm, arms[arm], tmp, None, score=arm == "baseline")
                        self.assertEqual(outcome["argv"][:2], ["claude", "-p"])
                        self.assertTrue(outcome["ready"]["workspaceIsGit"])
                        if arm == "plugin":
                            self.assertTrue(outcome["ready"]["entrySkillExists"])
                            self.assertTrue(outcome["ready"]["entryInPrompt"])
                            continue
                        acceptance = outcome["untouched"]["acceptance"]
                        planted = [c for c in acceptance["checks"] if c["name"] == meta["planted"]]
                        self.assertEqual(len(planted), 1)
                        self.assertFalse(planted[0]["ok"])
                        self.assertLess(acceptance["passed"], acceptance["total"] // 2)
                        self.assertTrue(outcome["untouched"]["tests"]["ok"], "the fixture's own tests pass untouched")
                        workspace = outcome["cwd"]
                        self.assertFalse(os.path.exists(os.path.join(workspace, "acceptance_hidden")))


SWIFT_TASKS = {t: m for t, m in MANIFEST.items() if m.get("language") == "swift"}


class SwiftFixtures(unittest.TestCase):
    """The Swift fixtures: a hidden XCTest class per task, wired so both arms start on a Swift project."""

    def test_each_swift_task_has_a_fixture_with_a_hidden_class_outside_the_project(self):
        run, acceptance_swift = load("run"), load("acceptance_swift")
        self.assertEqual(set(SWIFT_TASKS), {"T14", "T15"})
        layouts = set()
        for task, meta in SWIFT_TASKS.items():
            fixture = run.fixture_for(task)
            with self.subTest(task=task):
                self.assertEqual(fixture["kind"], "swift")
                self.assertEqual(fixture["entrySkill"], "/asf-swift:swift-feature")
                layouts.add(fixture["layout"])
                project = os.path.join(BENCH, fixture["path"])
                hidden = os.path.join(BENCH, fixture["acceptance"])
                self.assertFalse(os.path.commonpath([project, hidden]) == project, "the session must not see the hidden suite")
                self.assertTrue(os.path.isdir(os.path.join(project, fixture["unitTests"])))
                klass, methods, _ = acceptance_swift.hidden_names(hidden)
                self.assertTrue(klass.endswith("AcceptanceTests"))
                self.assertGreaterEqual(len(methods), 8)
                self.assertEqual(len(methods), len(set(methods)), "a test name is a check name and must be unique")
                self.assertIn(meta["planted"], methods)
        self.assertEqual(layouts, {"xcodegen", "package"})

    def test_the_app_fixture_ships_its_generated_project_with_unit_and_ui_test_targets(self):
        run = load("run")
        project = os.path.join(BENCH, run.fixture_for("T14")["path"])
        spec = open(os.path.join(project, "project.yml"), encoding="utf-8").read()
        for kind in ("type: application", "type: bundle.unit-test", "type: bundle.ui-testing"):
            self.assertIn(kind, spec)
        self.assertTrue(os.path.isfile(os.path.join(project, "Pantry.xcodeproj", "project.pbxproj")))
        self.assertTrue(os.path.isfile(os.path.join(project, "Package.swift")) is False)

    def test_the_planted_bugs_are_in_the_fixtures(self):
        run = load("run")
        days = open(os.path.join(BENCH, run.fixture_for("T14")["path"], "Pantry", "Core", "DayMath.swift"), encoding="utf-8").read()
        self.assertIn("timeIntervalSince(from) / 86_400", days, "T14 planted bug: seconds, not calendar days")
        money = open(os.path.join(BENCH, run.fixture_for("T15")["path"], "Sources", "BillSplit", "Money.swift"), encoding="utf-8").read()
        self.assertIn("magnitude / 100", money, "T15 planted bug: two decimals for every currency")

    def test_prompts_name_the_swift_entry_point_and_the_brief(self):
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))
        prompt = run.prompt_for("T15", arms["plugin"])
        self.assertIn("/asf-swift:swift-feature BIL-4 Split a bill between people", prompt)
        self.assertNotIn("dotnet", prompt.lower())
        self.assertIn("`xcodebuild` at a time", prompt)
        self.assertIn("superpowers:brainstorming", run.prompt_for("T14", arms["baseline"]))

    def test_a_dry_run_writes_the_prompt_and_argv_of_both_arms_without_a_session(self):
        import subprocess
        import tempfile
        from unittest import mock
        run = load("run")
        arms = json.load(open(os.path.join(BENCH, "tasks", "arms.json")))

        def fake_workspace(root, name, task, overlay=None, project_config=None):
            workspace = os.path.join(root, name)
            shutil.copytree(os.path.join(BENCH, run.fixture_for(task)["path"]), workspace)
            subprocess.run(["git", "init", "-q", workspace], check=True)
            return workspace

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(run, "prepare_workspace", fake_workspace), \
                mock.patch.object(run, "run_session", side_effect=AssertionError("no session in a dry run")):
            for task in SWIFT_TASKS:
                for arm in ("baseline", "plugin"):
                    outcome = run.dry_run(task, arm, arms[arm], tmp, None)
                    self.assertTrue(os.path.isfile(os.path.join(tmp, "%s-%s.prompt.md" % (task, arm))))
                    self.assertEqual(outcome["argv"][:2], ["claude", "-p"])
                self.assertTrue(outcome["ready"]["entrySkillExists"])
                self.assertTrue(outcome["ready"]["entryInPrompt"])

    @unittest.skipUnless(shutil.which("swift"), "a Swift toolchain is needed")
    def test_the_untouched_package_fails_every_hidden_check_and_keeps_no_hidden_file(self):
        import tempfile
        run, acceptance_swift = load("run"), load("acceptance_swift")
        fixture = run.fixture_for("T15")
        with tempfile.TemporaryDirectory() as tmp:
            workspace = os.path.join(tmp, "ws")
            shutil.copytree(os.path.join(BENCH, fixture["path"]), workspace)
            result, checks, _ = acceptance_swift.check_package(workspace, fixture, os.path.join(BENCH, fixture["acceptance"]))
            self.assertTrue(result["build"]["ok"])
            self.assertTrue(result["tests"]["ok"])
            self.assertEqual(len(checks), 8)
            self.assertFalse(any(c["ok"] for c in checks))
            self.assertEqual(sorted(os.listdir(os.path.join(workspace, fixture["unitTests"]))), ["MoneyTests.swift"])


if __name__ == "__main__":
    unittest.main()
