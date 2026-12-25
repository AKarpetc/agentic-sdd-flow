"""Models by stage: the config block, a request for this time, quotas and a review by Antigravity."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _paths

sys.path.insert(0, str(Path(_paths.CORE_ROOT) / "bin"))
import asf_models as am  # noqa: E402
import models as cli  # noqa: E402

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
NEON, OPUS, SONNET = "agy:gemini-4-neon-high", "claude:opus", "claude:sonnet"
QUOTA = "error: Individual quota reached. Please upgrade your subscription. Resets in 21h37m53s."
FINDING = {"id": "F1", "file": "a.py", "line": 3, "severity": "important", "kind": "defect", "issue": "breaks", "fix": "mend"}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.agy = self.tmp / "agy"
        env = patch.dict(os.environ, {"ASF_MODELS_STATE": str(self.tmp / "models.json"), "AGY": str(self.agy)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)

    def config(self, **stages: dict) -> dict:
        return {"models": stages}


class CheckTest(Case):
    def test_a_full_block_is_fine(self):
        self.assertEqual(am.check({
            "context": {"models": [SONNET]}, "plan": {"operator": "or", "models": [OPUS]},
            "planReview": {"operator": "and", "models": [NEON, OPUS]},
            "code": {"operator": "or", "models": [SONNET, OPUS, NEON], "escalateAfter": 2, "risky": OPUS},
            "finalReview": {"operator": "and", "models": [NEON, OPUS], "reviewers": ["team-reviewer", "x:y"]}}), [])

    def test_every_mistake_names_its_place(self):
        cases = {
            "models.reveiw": {"reveiw": {"models": [OPUS]}}, "models.code.operator": {"code": {"operator": "xor", "models": [OPUS]}},
            "models.code.models": {"code": {"models": []}}, 'models.code.models: "opus"': {"code": {"models": ["opus"]}},
            "claude has": {"code": {"models": ["claude:gpt"]}}, "made in the session": {"plan": {"models": [NEON]}},
            "one model writes": {"code": {"operator": "and", "models": [OPUS, SONNET]}},
            "models.code.escalateAfter": {"code": {"models": [OPUS], "escalateAfter": 0}},
            "models.plan.risky": {"plan": {"models": [OPUS], "risky": OPUS}},
            "models.code.risky": {"code": {"models": [OPUS], "risky": "x"}},
            "models.code.risky: \"agy": {"code": {"models": [OPUS], "risky": NEON}},
            "models.review.reviewers": {"review": {"models": [OPUS], "reviewers": "ivan"}},
            "twice": {"review": {"models": [OPUS, OPUS]}}, "models must be": [],
        }
        for text, block in cases.items():
            with self.subTest(text=text):
                self.assertIn(text, "; ".join(am.check(block)))


class ResolveTest(Case):
    def test_or_takes_the_first_that_can_work(self):
        config = self.config(code={"operator": "or", "models": [SONNET, OPUS], "escalateAfter": 2, "risky": OPUS})
        got = am.resolve("code", config, now=NOW)
        self.assertEqual((got["run"], got["fallback"], got["escalateAfter"], got["risky"]), ([SONNET], [OPUS], 2, OPUS))
        am.mark(SONNET, "usage limit", NOW + timedelta(hours=3), NOW)
        got = am.resolve("code", config, now=NOW)
        self.assertEqual((got["run"], got["skipped"]),
                         ([OPUS], [{"model": SONNET, "why": "usage limit", "until": "2026-12-24T15:00:00+00:00"}]))
        self.assertEqual(am.resolve("code", config, now=NOW + timedelta(hours=4))["run"], [SONNET])

    def test_a_strong_model_missing_for_risky_paths_is_named(self):
        am.mark(OPUS, "usage limit", now=NOW)
        got = am.resolve("code", self.config(code={"models": [SONNET], "risky": OPUS}), now=NOW)
        self.assertEqual((got["risky"], [s["model"] for s in got["skipped"]]), (None, [OPUS]))

    def test_and_takes_everybody_who_can_and_names_the_others(self):
        config = self.config(review={"operator": "and", "models": [NEON, OPUS], "reviewers": ["team"]})
        self.assertEqual(am.resolve("review", config, now=NOW)["run"], [NEON, OPUS])
        am.mark(NEON, "quota", NOW + timedelta(hours=1), NOW)
        got = am.resolve("review", config, now=NOW)
        self.assertEqual((got["run"], [s["model"] for s in got["skipped"]], got["blocked"], got["reviewers"]),
                         ([OPUS], [NEON], False, ["team"]))

    def test_nobody_left_is_said(self):
        am.mark(NEON, "quota", now=NOW)
        got = am.resolve("review", self.config(review={"models": [NEON]}), now=NOW)
        self.assertEqual((got["run"], got["blocked"]), ([], True))

    def test_a_request_wins_once_and_leaves_the_config(self):
        config = self.config(code={"models": [SONNET, OPUS], "escalateAfter": 2, "risky": OPUS})
        got = am.resolve("code", config, use=[NEON], now=NOW)
        self.assertEqual((got["source"], got["run"], got["fallback"], got["risky"]), ("request", [NEON], [], None))
        self.assertEqual(am.resolve("code", config, now=NOW)["run"], [SONNET])
        self.assertEqual(am.resolve("review", {}, use=[NEON, OPUS], now=NOW)["operator"], "and")
        with self.assertRaisesRegex(am.ModelsError, "made in the session"):
            am.resolve("plan", config, use=[NEON])

    def test_without_a_block_the_stage_goes_as_before(self):
        got = am.resolve("review", {}, now=NOW)
        self.assertEqual((got["source"], got["run"], got["blocked"]), ("none", [], False))

    def test_a_missing_agy_is_out(self):
        with patch.object(am, "agy_command", return_value=None):
            got = am.resolve("review", self.config(review={"models": [NEON, OPUS]}), now=NOW)
        self.assertEqual((got["run"], got["skipped"][0]["why"]), ([OPUS], "agy is not installed here"))

    def test_the_reset_time_of_agy(self):
        self.assertEqual(am.reset_time(QUOTA, NOW), NOW + timedelta(hours=21, minutes=37, seconds=53))
        self.assertIsNone(am.reset_time("quota reached", NOW))


class RepoCase(Case):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.git("init", "-q", "-b", "main", str(self.repo), at=self.tmp)
        (self.repo / "a.py").write_text("one\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "one")
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "a.py").write_text("two\n")
        self.git("commit", "-q", "-am", "two")
        self.seen = self.tmp / "seen"

    def git(self, *argv: str, at: Path | None = None) -> str:
        return subprocess.run(["git", "-C", str(at or self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                               *argv], check=True, capture_output=True, text=True, timeout=20).stdout.strip()

    def answers(self, text: str, code: int = 0, err: str = "") -> None:
        self.agy.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {self.seen}\npwd >> {self.seen}\ncat a.py >> {self.seen}\n"
                            f"cat <<'EOF'\n{text}\nEOF\ncat >&2 <<'EOF'\n{err}\nEOF\nexit {code}\n")
        self.agy.chmod(0o755)


class ReviewTest(RepoCase):
    def test_findings_come_from_the_last_block_and_nothing_is_left_behind(self):
        self.answers("```json\n{\"findings\": 1}\n```\nI looked.\n```json\n" + json.dumps(
            {"approved": True, "findings": [FINDING, {"issue": "odd", "severity": "huge", "line": "x"}]}) + "\n```")
        got = am.review(NEON, self.repo, self.base)
        self.assertEqual((got["status"], got["approved"], got["findings"][0]), ("ok", False, FINDING))
        self.assertEqual({k: got["findings"][1][k] for k in ("id", "line", "severity")},
                         {"id": "F2", "line": 0, "severity": "important"})
        seen = self.seen.read_text()
        for part in ("--mode\nplan", "--sandbox", "gemini-4-neon-high", "two"):
            self.assertIn(part, seen)
        self.assertNotIn(f"\n{self.repo}\n", seen)
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)

    def test_an_exhausted_quota_is_remembered(self):
        self.answers("", 0, QUOTA)
        got = am.review(NEON, self.repo, self.base)
        self.assertEqual((got["status"], got["why"]), ("skipped", "quota"))
        self.seen.unlink()
        self.assertEqual(am.review(NEON, self.repo, self.base)["until"], got["until"])
        self.assertFalse(self.seen.exists())

    def test_findings_about_quotas_are_no_quota(self):
        self.answers("```json\n" + json.dumps({"approved": False, "findings": [{**FINDING, "issue": "rate limit is lost"}]})
                     + "\n```")
        self.assertEqual(am.review(NEON, self.repo, self.base)["status"], "ok")
        self.assertEqual(am.outages(), {})

    def test_other_ends(self):
        for text, code, err, want in (("", 1, "boom", ("failed", "boom")), ("", 1, "Please sign in", ("skipped", "agy is not signed in"))):
            with self.subTest(err=err):
                self.answers(text, code, err)
                got = am.review(NEON, self.repo, self.base)
                self.assertEqual((got["status"], got["why"]), want)
        self.answers("Looks fine to me.")
        got = am.review(NEON, self.repo, self.base)
        self.assertEqual((got["status"], got["unparsed"], got["text"]), ("ok", True, "Looks fine to me."))

    def test_words_of_a_review_are_not_taken_for_an_outage(self):
        long = "The new limiter drops the rate limit header, so the usage limit is never seen; please sign in again. " * 6
        for text, err in ((long + "\n```json\n{\"findings\": [],}\n```", ""), (long, "rate limit info refreshed")):
            with self.subTest(err=err):
                self.answers(text, 0, err)
                got = am.review(NEON, self.repo, self.base)
                self.assertEqual((got["status"], got.get("unparsed")), ("ok", True))
        self.assertEqual(am.outages(), {})

    def test_a_short_review_is_a_review_too(self):
        for text in ('src/auth.py:12 returns 200 with "please sign in" instead of 401. Must be fixed.',
                     'src/limit.py answers 500 instead of "Too many requests".\n```json\n{"findings": [{"line": 4}]}\n```'):
            with self.subTest(text=text):
                self.answers(text)
                self.assertTrue(am.review(NEON, self.repo, self.base).get("unparsed"))
        self.assertEqual(am.outages(), {})

    def test_a_quota_that_ends_in_the_middle_of_a_review_is_noticed(self):
        self.answers("I am reading the change and its tests. " * 20, 0, QUOTA)
        self.assertEqual(am.review(NEON, self.repo, self.base)["why"], "quota")
        self.assertIn(NEON, am.outages())

    def test_a_finding_that_cannot_be_read_never_becomes_an_approval(self):
        for raw in ({"approved": True, "findings": [{"severity": "critical", "description": "loses data"}]},
                    {"approved": "false", "findings": []}):
            with self.subTest(raw=raw):
                self.answers("```json\n" + json.dumps(raw) + "\n```")
                got = am.review(NEON, self.repo, self.base)
                self.assertFalse(got["approved"])
        self.answers("```json\n" + json.dumps({"approved": True, "findings": [{"description": "loses data"}]}) + "\n```")
        self.assertIn("loses data", am.review(NEON, self.repo, self.base)["text"])

    def refuses_tools(self, times: int) -> Path:
        """agy whose MCP tools the model refuses for the first `times` calls; the file counts them."""
        calls = self.tmp / "calls"
        self.agy.write_text(f"""#!/bin/sh
echo x >> {calls}
if [ $(wc -l < {calls}) -le {times} ]; then
  echo 'AGY_ERROR: {{"short_error":"INVALID_ARGUMENT (code 400): * GenerateContentRequest.tools[0].function_declarations[187].parameters.properties[items].items: missing field."}}'
  echo 'conversation saved' >&2
  exit 1
fi
printf '```json\\n{{"approved": true, "findings": []}}\\n```\\n'
""")
        self.agy.chmod(0o755)
        return calls

    def test_a_review_refused_for_the_schema_of_an_mcp_tool_is_asked_again(self):
        calls = self.refuses_tools(2)
        got = am.review(NEON, self.repo, self.base)
        self.assertEqual((got["status"], got["approved"]), ("ok", True))
        self.assertEqual(len(calls.read_text().splitlines()), 3)

    def test_a_schema_refused_every_time_fails_and_names_the_cause(self):
        calls = self.refuses_tools(99)
        got = am.review(NEON, self.repo, self.base)
        self.assertEqual(got["status"], "failed")
        self.assertIn("agy mcp disable", got["why"])
        self.assertEqual(len(calls.read_text().splitlines()), am.TOOL_TRIES)

    def test_a_change_in_another_encoding_is_reviewed(self):
        (self.repo / "l.txt").write_bytes(b"caf\xe9\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "latin")
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        self.assertEqual(am.review(NEON, self.repo, self.base)["status"], "ok")

    def test_a_plan_review_cannot_touch_the_checkout(self):
        plan = self.tmp / "plan.md"
        plan.write_text("p")
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        self.agy.write_text(self.agy.read_text().replace("cat a.py", "echo spoiled > a.py; cat a.py"))
        am.review(NEON, self.repo, plan=plan)
        self.assertEqual((self.git("status", "--porcelain"), len(self.git("worktree", "list").splitlines())), ("", 1))

    def test_a_plan_review_keeps_the_task_the_area_and_the_summary(self):
        plan = self.tmp / "plan.md"
        plan.write_text("p")
        self.answers("```json\n" + json.dumps({"approved": False, "summary": "two gaps", "findings": [
            {"id": "P1", "severity": "important", "task": 2, "area": "order", "issue": "task 2 needs task 3"}]}) + "\n```")
        got = am.review(NEON, self.repo, plan=plan)
        self.assertEqual((got["summary"], got["findings"][0]["task"], got["findings"][0]["area"]),
                         ("two gaps", 2, "order"))
        self.assertIn('"area"', self.seen.read_text())
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        self.assertNotIn("summary", am.review(NEON, self.repo, self.base))

    def test_a_plan_is_read_with_its_spec(self):
        plan, spec = self.tmp / "plan.md", self.tmp / "spec.md"
        plan.write_text("p")
        spec.write_text("s")
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        self.assertTrue(am.review(NEON, self.repo, plan=plan, context=[spec])["approved"])
        self.assertIn("0-plan.md - the plan under review", self.seen.read_text())

    def test_a_claude_model_is_not_asked_here(self):
        with self.assertRaisesRegex(am.ModelsError, "only agy"):
            am.review(OPUS, self.repo, self.base)


class CommandTest(Case):
    def setUp(self):
        super().setUp()
        self.file = self.tmp / ".claude" / "agentic-sdd-flow.json"
        self.file.parent.mkdir()
        self.file.write_text(json.dumps({"docsLang": "ru", "models": {
            "code": {"operator": "or", "models": [SONNET, OPUS], "escalateAfter": 2}}}, ensure_ascii=False))

    def main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--project-dir", str(self.tmp), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_set_changes_one_stage_for_good(self):
        self.assertEqual(self.main("set", "code", "--models", f"{NEON}, {SONNET}")[0], 0)
        self.assertEqual(self.main("set", "finalReview", "--models", f"{NEON},{OPUS}", "--operator", "and",
                                   "--reviewers", "team")[0], 0)
        raw = json.loads(self.file.read_text())
        self.assertEqual((raw["docsLang"], raw["models"]["code"]),
                         ("ru", {"operator": "or", "models": [NEON, SONNET], "escalateAfter": 2}))
        self.assertEqual(raw["models"]["finalReview"]["reviewers"], ["team"])
        self.main("unset", "code")
        self.main("unset", "finalReview")
        self.assertEqual(json.loads(self.file.read_text()), {"docsLang": "ru"})

    def test_set_keeps_the_operator_and_mark_reads_utc(self):
        self.main("set", "review", "--models", f"{NEON},{OPUS}", "--operator", "and")
        self.main("set", "review", "--models", f"{NEON},{SONNET}")
        self.assertEqual(json.loads(self.file.read_text())["models"]["review"]["operator"], "and")
        self.assertEqual(self.main("mark", SONNET, "--why", "limit", "--until", "2099-01-01T00:00:00Z")[0], 0)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            cli.main(["review", "--det", "--model", NEON, "--base", "x", "--out", "y"])

    def test_the_named_folder_wins_over_the_project_of_the_session(self):
        other = self.tmp / "other"
        (other / ".claude").mkdir(parents=True)
        (other / ".claude" / "agentic-sdd-flow.json").write_text("{}")
        before = self.file.read_text()
        with patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp)}):
            with redirect_stdout(io.StringIO()):
                cli.main(["--project-dir", str(other), "set", "code", "--models", SONNET])
        self.assertEqual(self.file.read_text(), before)
        self.assertIn(SONNET, (other / ".claude" / "agentic-sdd-flow.json").read_text())

    def test_a_wrong_change_is_refused_and_the_file_stays(self):
        before = self.file.read_text()
        code, _, err = self.main("set", "code", "--models", "gemini")
        self.assertEqual((code, self.file.read_text()), (2, before))
        self.assertIn("claude:<model> or agy:<model>", err)

    def test_resolve_and_show(self):
        code, out, _ = self.main("resolve", "code", "--use", NEON)
        self.assertEqual((code, json.loads(out)["run"]), (0, [NEON]))
        self.assertIn(f"code: {SONNET} or {OPUS}; next after 2 failures", self.main("show")[1])
        self.main("mark", SONNET, "--why", "limit")
        self.main("mark", OPUS, "--why", "limit")
        self.assertEqual(self.main("resolve", "code")[0], 5)


class SessionTest(Case):
    def block(self, models: object) -> str:
        (self.tmp / ".claude").mkdir(exist_ok=True)
        (self.tmp / ".claude" / "agentic-sdd-flow.json").write_text(json.dumps({"models": models} if models else {}))
        out = subprocess.run([sys.executable, str(Path(_paths.CORE_ROOT) / "scripts" / "inject-rules.py"), "session"],
                             input="{}", capture_output=True, text=True, timeout=20, cwd=self.tmp,
                             env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.tmp)})
        return out.stdout

    def test_a_session_is_told_who_works(self):
        text = self.block({"code": {"models": [SONNET, OPUS], "escalateAfter": 2, "risky": OPUS},
                           "finalReview": {"operator": "and", "models": [NEON, OPUS], "reviewers": ["team"]}})
        for part in ("models-policy", f"code: {SONNET} or {OPUS}; risk paths {OPUS}; the next model after 2 failures",
                     f"finalReview: {NEON} and {OPUS}, with team", "references/models.md"):
            self.assertIn(part, text)

    def test_a_wrong_block_is_said_and_no_block_is_silent(self):
        self.assertIn("models.reveiw: no such stage", self.block({"reveiw": {"models": [OPUS]}}))
        self.assertNotIn("<models-policy", self.block(None))


class DetachTest(RepoCase):
    def tool(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(Path(_paths.CORE_ROOT) / "bin" / "models.py"), "--project-dir",
                               str(self.repo), *argv], capture_output=True, text=True, timeout=30)

    def test_an_answer_into_a_folder_that_is_not_there_yet_is_kept(self):
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        out = self.tmp / "new" / "a.json"
        got = self.tool("review", "--model", NEON, "--base", self.base, "--out", str(out))
        self.assertEqual((got.returncode, json.loads(out.read_text())["approved"]), (0, True), got.stderr)

    def test_a_detached_review_leaves_its_answer_in_the_file(self):
        self.answers("```json\n{\"approved\": true, \"findings\": []}\n```")
        out = self.tmp / "answer.json"
        out.write_text("stale")
        self.assertEqual(self.tool("review", "--detach", "--model", NEON, "--base", self.base, "--out", str(out)).returncode, 0)
        self.assertEqual(json.loads(self.tool("wait", str(out), "--seconds", "20").stdout)["status"], "ok")
        self.assertEqual(self.tool("wait", str(self.tmp / "none"), "--seconds", "0").returncode, 4)

    def test_a_detached_review_that_cannot_start_says_so_in_the_file(self):
        out = self.tmp / "answer.json"
        self.answers("")
        self.tool("review", "--detach", "--model", NEON, "--base", "nope", "--out", str(out))
        self.assertEqual(json.loads(self.tool("wait", str(out), "--seconds", "20").stdout)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
