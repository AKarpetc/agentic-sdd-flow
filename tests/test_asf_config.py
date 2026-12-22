import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (puts scripts/ on sys.path)
import asf_config


class TempRoot(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)
        patch = mock.patch.dict(os.environ, {}, clear=False)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        os.environ.pop("CLAUDE_PLUGIN_DATA", None)

    def write(self, rel, content):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def nested(self):
        path = os.path.join(self.root, "a", "b")
        os.makedirs(path, exist_ok=True)
        return path


class FindProjectRoot(TempRoot):
    def test_env_var_wins_over_markers(self):
        other = os.path.join(self.root, "other")
        os.makedirs(other)
        self.write(".claude/agentic-sdd-flow.json", "{}")
        os.environ["CLAUDE_PROJECT_DIR"] = other
        self.assertEqual(asf_config.find_project_root(self.nested()), other)

    def test_env_var_pointing_nowhere_is_ignored(self):
        os.environ["CLAUDE_PROJECT_DIR"] = os.path.join(self.root, "missing")
        self.write(".claude/agentic-sdd-flow.json", "{}")
        self.assertEqual(asf_config.find_project_root(self.nested()), self.root)

    def test_config_marker_is_found_walking_up(self):
        self.write(".claude/agentic-sdd-flow.json", "{}")
        self.assertEqual(asf_config.find_project_root(self.nested()), self.root)

    def test_overlay_marker_is_found_walking_up(self):
        self.write(".claude/rules/OVERLAY-CONTRACT.md", "# overlay")
        self.assertEqual(asf_config.find_project_root(self.nested()), self.root)

    def test_git_toplevel_is_the_fallback(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        found = asf_config.find_project_root(self.nested())
        self.assertEqual(os.path.realpath(found), self.root)

    def test_start_directory_when_nothing_matches(self):
        nested = self.nested()
        self.assertEqual(os.path.realpath(asf_config.find_project_root(nested)), nested)


class LoadConfig(TempRoot):
    def test_defaults_when_no_file(self):
        cfg = asf_config.load_config(self.root)
        self.assertEqual(cfg, asf_config.DEFAULTS)
        cfg["projects"]["x"] = "x.sln"
        self.assertEqual(asf_config.DEFAULTS["projects"], {}, "load_config must hand out a copy")

    def test_user_values_override_and_dicts_merge(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({
            "plansDir": "docs/plans",
            "docsPaths": ["docs"],
            "projects": {"alpha": "src/Alpha.sln"},
            "checks": {"no-moq": "off"},
        }))
        cfg = asf_config.load_config(self.root)
        self.assertEqual(cfg["plansDir"], "docs/plans")
        self.assertEqual(cfg["docsPaths"], ["docs"])
        self.assertEqual(cfg["projects"], {"alpha": "src/Alpha.sln"})
        self.assertEqual(cfg["checks"], {"no-moq": "off"})
        self.assertEqual(cfg["taskKeyPattern"], asf_config.DEFAULTS["taskKeyPattern"])
        self.assertEqual(cfg["overlayContract"], asf_config.DEFAULT_OVERLAY_REL)

    def test_invalid_json_falls_back_to_defaults(self):
        self.write(".claude/agentic-sdd-flow.json", "{not json")
        self.assertEqual(asf_config.load_config(self.root), asf_config.DEFAULTS)


class OverlayContractPath(TempRoot):
    def test_default_relative_path(self):
        path = self.write(".claude/rules/OVERLAY-CONTRACT.md", "# overlay")
        cfg = asf_config.load_config(self.root)
        self.assertEqual(asf_config.overlay_contract_path(self.root, cfg), path)

    def test_missing_file_is_none(self):
        cfg = asf_config.load_config(self.root)
        self.assertIsNone(asf_config.overlay_contract_path(self.root, cfg))

    def test_custom_relative_path_from_config(self):
        path = self.write("docs/OVERLAY.md", "# overlay")
        cfg = dict(asf_config.DEFAULTS, overlayContract="docs/OVERLAY.md")
        self.assertEqual(asf_config.overlay_contract_path(self.root, cfg), path)

    def test_custom_absolute_path_from_config(self):
        path = self.write("elsewhere/OVERLAY.md", "# overlay")
        cfg = dict(asf_config.DEFAULTS, overlayContract=path)
        self.assertEqual(asf_config.overlay_contract_path("/nonexistent", cfg), path)


class DataDir(TempRoot):
    def test_env_override_is_created(self):
        wanted = os.path.join(self.root, "state", "plugin")
        os.environ["CLAUDE_PLUGIN_DATA"] = wanted
        self.assertEqual(asf_config.data_dir(), wanted)
        self.assertTrue(os.path.isdir(wanted))


class ExtensionsConfig(TempRoot):
    def test_defaults_include_empty_extensions(self):
        cfg = asf_config.load_config(self.root)
        ext, warnings = asf_config.extensions_config(cfg)
        self.assertEqual(warnings, [])
        self.assertEqual(ext["roles"], {})
        self.assertEqual(ext["extraReviewers"], [])
        self.assertEqual(ext["onDone"], [])
        self.assertEqual(ext["contracts"], [])
        self.assertIsNone(ext["finalReview"])
        self.assertIsNone(ext["testing"])
        self.assertIsNone(ext["texts"])
        self.assertEqual(ext["handoffs"], {})

    def test_reads_extensions_block(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({
            "extensions": {
                "roles": {"reviewer": "my-reviewer"},
                "extraReviewers": ["sec-check"],
                "finalReview": "release-review",
                "onDone": ["open-mr", "deploy-preview"],
                "testing": "e2e",
                "texts": "team-voice",
                "contracts": [".claude/rules/OVERLAY-CONTRACT.md"],
                "handoffs": {"review-environment": "deploy-preview"},
            }
        }))
        cfg = asf_config.load_config(self.root)
        ext, warnings = asf_config.extensions_config(cfg)
        self.assertEqual(warnings, [])
        self.assertEqual(ext["roles"], {"reviewer": "my-reviewer"})
        self.assertEqual(ext["extraReviewers"], ["sec-check"])
        self.assertEqual(ext["finalReview"], "release-review")
        self.assertEqual(ext["onDone"], ["open-mr", "deploy-preview"])
        self.assertEqual(ext["testing"], "e2e")
        self.assertEqual(ext["texts"], "team-voice")
        self.assertEqual(ext["contracts"], [{"path": ".claude/rules/OVERLAY-CONTRACT.md", "paths": []}])
        self.assertEqual(ext["handoffs"], {"review-environment": "deploy-preview"})

    def test_contract_entries_carry_their_path_globs(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"extensions": {"contracts": [
            "docs/TEAM-RULES.md",
            {"path": "docs/SQL-RULES.md", "paths": ["**/*.sql", " db/** "]},
            {"path": "docs/ANY.md"},
            {"paths": ["**/*.sql"]},
            7,
        ]}}))
        ext, _ = asf_config.extensions_config(asf_config.load_config(self.root))
        self.assertEqual(ext["contracts"], [
            {"path": "docs/TEAM-RULES.md", "paths": []},
            {"path": "docs/SQL-RULES.md", "paths": ["**/*.sql", "db/**"]},
            {"path": "docs/ANY.md", "paths": []},
        ])

    def test_a_single_contract_string_is_one_unscoped_entry(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({"extensions": {"contracts": "docs/TEAM-RULES.md"}}))
        ext, _ = asf_config.extensions_config(asf_config.load_config(self.root))
        self.assertEqual(ext["contracts"], [{"path": "docs/TEAM-RULES.md", "paths": []}])

    def test_legacy_handoffs_emits_deprecation_warning(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({
            "handoffs": {"review-environment": "deploy-preview", "open-pr": "open-mr"}
        }))
        cfg = asf_config.load_config(self.root)
        ext, warnings = asf_config.extensions_config(cfg)
        self.assertTrue(any("handoffs" in w and "deprecated" in w.lower() for w in warnings), warnings)
        self.assertEqual(ext["handoffs"], {"review-environment": "deploy-preview", "open-pr": "open-mr"})

    def test_extensions_handoffs_win_over_the_legacy_key(self):
        self.write(".claude/agentic-sdd-flow.json", json.dumps({
            "handoffs": {"alerts": "old-alerts", "dashboards": "dash"},
            "extensions": {"handoffs": {"alerts": "alert-creator"}},
        }))
        ext, warnings = asf_config.extensions_config(asf_config.load_config(self.root))
        self.assertEqual(ext["handoffs"], {"alerts": "alert-creator", "dashboards": "dash"})
        self.assertEqual(len(warnings), 1)

    def test_schema_file_is_valid_json_with_extensions(self):
        schema_path = os.path.join(_paths.CORE_ROOT, "schemas", "agentic-sdd-flow.schema.json")
        with open(schema_path, encoding="utf-8") as handle:
            schema = json.load(handle)
        self.assertIn("extensions", schema["properties"])
        ext_props = schema["properties"]["extensions"]["properties"]
        for key in ("roles", "extraReviewers", "finalReview", "onDone", "testing", "texts", "contracts", "handoffs"):
            self.assertIn(key, ext_props)


class PathMatches(unittest.TestCase):
    def test_double_star_slash_spans_zero_or_more_directories(self):
        self.assertTrue(asf_config.path_matches("a.sql", "**/*.sql"))
        self.assertTrue(asf_config.path_matches("x/y/a.sql", "**/*.sql"))
        self.assertTrue(asf_config.path_matches("db/a.sql", "db/**/*.sql"))
        self.assertTrue(asf_config.path_matches("db/m/1/a.sql", "db/**/*.sql"))
        self.assertFalse(asf_config.path_matches("x/a.sqlx", "**/*.sql"))

    def test_single_star_stays_within_one_directory(self):
        self.assertTrue(asf_config.path_matches("db/a.sql", "db/*.sql"))
        self.assertFalse(asf_config.path_matches("db/m/a.sql", "db/*.sql"))
        self.assertFalse(asf_config.path_matches("x/a.sql", "*.sql"))

    def test_trailing_double_star_takes_everything_below(self):
        self.assertTrue(asf_config.path_matches("db/m/a.sql", "db/**"))
        self.assertFalse(asf_config.path_matches("dbx/a.sql", "db/**"))

    def test_question_mark_and_a_leading_dot_slash(self):
        self.assertTrue(asf_config.path_matches("./src/a1.py", "src/a?.py"))
        self.assertFalse(asf_config.path_matches("src/a/.py", "src/a?.py"))


class OrchestrationConfig(TempRoot):
    def test_orchestration_absent_is_none(self):
        self.assertIsNone(asf_config.orchestration_config(asf_config.load_config(self.root)))

    def test_orchestration_defaults_filled(self):
        self.write(asf_config.CONFIG_REL, json.dumps({"orchestration": {}}))
        orch = asf_config.orchestration_config(asf_config.load_config(self.root))
        self.assertEqual(orch, {
            "tools": {"claude": {"command": "claude", "model": None},
                      "antigravity": {"command": "agy", "model": None}},
            "worktreeRoot": None,
            "branchPattern": "feature/{key}",
            "lockKind": "ticket",
            "dir": "temp/plans/orchestrate",
            "trackSessions": False,
            "relay": {"at": 0.7, "max": 5, "handoffTimeout": "10m", "window": {"default": 1000000, "haiku": 200000}},
            "resources": {},
        })
        self.assertEqual(asf_config.ORCHESTRATION_TOOLS, ("claude", "antigravity"))

    def test_orchestration_tool_override_keeps_other_fields(self):
        self.write(asf_config.CONFIG_REL, json.dumps({"orchestration": {
            "tools": {"claude": {"model": "opus"}},
            "branchPattern": "task/{key}",
            "worktreeRoot": "../wt",
        }}))
        orch = asf_config.orchestration_config(asf_config.load_config(self.root))
        self.assertEqual(orch["tools"]["claude"], {"command": "claude", "model": "opus"})
        self.assertEqual(orch["tools"]["antigravity"], {"command": "agy", "model": None})
        self.assertEqual(orch["branchPattern"], "task/{key}")
        self.assertEqual(orch["worktreeRoot"], "../wt")
        self.assertEqual(orch["lockKind"], "ticket")
        self.assertEqual(orch["dir"], "temp/plans/orchestrate")
        self.assertIs(orch["trackSessions"], False)

    def test_orchestration_track_sessions_is_taken_from_the_config(self):
        self.write(asf_config.CONFIG_REL, json.dumps({"orchestration": {"trackSessions": True}}))
        orch = asf_config.orchestration_config(asf_config.load_config(self.root))
        self.assertIs(orch["trackSessions"], True)

    def test_orchestration_antigravity_ask_is_taken_from_the_config(self):
        ask = {"commands": [r"\\bmake\\s+release\\b"]}
        self.write(asf_config.CONFIG_REL, json.dumps({"orchestration": {"tools": {"antigravity": {"ask": ask}}}}))
        orch = asf_config.orchestration_config(asf_config.load_config(self.root))
        self.assertEqual(orch["tools"]["antigravity"], {"command": "agy", "model": None, "ask": ask})
        schema_path = os.path.join(_paths.CORE_ROOT, "schemas", "agentic-sdd-flow.schema.json")
        with open(schema_path, encoding="utf-8") as handle:
            schema = json.load(handle)
        tools = schema["properties"]["orchestration"]["properties"]["tools"]["properties"]
        self.assertIn("ask", tools["antigravity"]["properties"])

    def test_schema_lists_orchestration(self):
        schema_path = os.path.join(_paths.CORE_ROOT, "schemas", "agentic-sdd-flow.schema.json")
        with open(schema_path, encoding="utf-8") as handle:
            orch = json.load(handle)["properties"]["orchestration"]
        self.assertEqual(orch["additionalProperties"], False)
        self.assertIn("description", orch)
        for key in ("tools", "worktreeRoot", "branchPattern", "lockKind", "dir", "trackSessions"):
            self.assertIn(key, orch["properties"])
            self.assertIn("description", orch["properties"][key])
        self.assertEqual(sorted(orch["properties"]["tools"]["properties"]), ["antigravity", "claude"])


if __name__ == "__main__":
    unittest.main()
