"""Agents that change or review code read the rule files of the repository they work in."""

import os
import unittest

import _paths

REVIEWERS = (
    os.path.join(_paths.DOTNET_ROOT, "skills", "dotnet-code-review", "SKILL.md"),
    os.path.join(_paths.DOTNET_ROOT, "agents", "code-reviewer.md"),
    os.path.join(_paths.TS_ROOT, "agents", "ts-reviewer.md"),
    os.path.join(_paths.SWIFT_ROOT, "agents", "swift-reviewer.md"),
    os.path.join(_paths.PY_ROOT, "agents", "py-reviewer.md"),
)
IMPLEMENTERS = (
    os.path.join(_paths.CORE_ROOT, "agents", "implementer.md"),
    os.path.join(_paths.DOTNET_ROOT, "agents", "dotnet-implementer.md"),
)


def flat(path):
    with open(path, encoding="utf-8") as handle:
        return " ".join(handle.read().split())


class RepositoryRules(unittest.TestCase):
    def assert_step_and_precedence(self, text):
        self.assertIn("`.claude/rules/*.md`", text)
        self.assertIn("not the session's project root", text)
        self.assertIn("the contract or the overlay wins", text)
        self.assertIn("naming both rules", text)

    def test_the_core_contract_states_the_precedence(self):
        text = flat(os.path.join(_paths.CORE_RULES, "CORE-CONTRACT.md"))
        self.assertIn("**Repository rules.**", text)
        self.assert_step_and_precedence(text)
        self.assertIn("the git top-level of the files in scope", text)
        self.assertIn("`minor` finding of kind `convention`", text)

    def test_every_reviewer_reads_the_repository_rules_and_notes_a_conflict_as_minor(self):
        for path in REVIEWERS:
            with self.subTest(os.path.relpath(path, _paths.REPO_ROOT)):
                text = flat(path)
                self.assert_step_and_precedence(text)
                self.assertIn("`minor` `convention` finding", text)
                self.assertIn("names the rule file", text)

    def test_the_dotnet_deep_pass_applies_rules_the_checklist_lacks(self):
        text = flat(REVIEWERS[0])
        self.assertIn("that no D-section covers is walked in this pass; its finding names the rule file as the source",
                      text)
        self.assertIn("repository rule files from Step 0", text)

    def test_every_implementer_reads_the_repository_rules_and_records_a_conflict(self):
        for path in IMPLEMENTERS:
            with self.subTest(os.path.relpath(path, _paths.REPO_ROOT)):
                text = flat(path)
                self.assert_step_and_precedence(text)
                self.assertIn('under "Repository rules"', text)
                self.assertIn("in `deviations`", text)


if __name__ == "__main__":
    unittest.main()
