#!/usr/bin/env python3
"""The asf-python pack's commands: build, test, lint, typecheck, coverage-diff and mutation-diff.

`test` runs pytest where the project configures it and stdlib unittest otherwise, with the project's
virtualenv when it has one. The two diff gates print `{coverage|mutation: pass|fail|not run: <reason>, …}`
as JSON and write it to `--out`; a missing tool is `not run`, never `pass`.
"""

import argparse
import ast
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT = os.path.dirname(SCRIPTS)
SKIP_DIRS = {".venv", "venv", "site-packages", "__pycache__", "build", "dist", ".tox", ".pytest_cache",
             ".mypy_cache", ".git", "node_modules"}
PYTEST_CONFIG = (("pytest.ini", None), ("conftest.py", None), ("tests/conftest.py", None),
                 ("pyproject.toml", r"^\[tool\.pytest"), ("setup.cfg", r"^\[tool:pytest\]"), ("tox.ini", r"^\[pytest\]"))
PYTEST_DEPENDENCY = re.compile(r"^\s*[\"']?pytest\b", re.MULTILINE)
TEST_FILE = re.compile(r"(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.py$|(?:^|/)tests?/")


class NotRun(Exception):
    """A command that cannot run here; its message is the reason."""


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return ""


class Tools:
    """The interpreter and tools a project uses: its virtualenv when present, else this interpreter."""

    def __init__(self, project_dir, which=shutil.which, importable=None):
        self.project_dir = os.path.abspath(project_dir)
        self.python = sys.executable
        for venv in (".venv", "venv"):
            candidate = os.path.join(self.project_dir, venv, "bin", "python")
            if os.path.isfile(candidate):
                self.python = candidate
                break
        self.which = which
        self._importable = importable
        self._cache = {}

    def importable(self, module):
        if self._importable is not None:
            return self._importable(module)
        if module not in self._cache:
            try:
                proc = subprocess.run([self.python, "-c", "import %s" % module], capture_output=True, timeout=30)
                self._cache[module] = proc.returncode == 0
            except (OSError, subprocess.SubprocessError):
                self._cache[module] = False
        return self._cache[module]


def uses_pytest(project_dir):
    for rel, pattern in PYTEST_CONFIG:
        path = os.path.join(project_dir, rel)
        if os.path.isfile(path) and (pattern is None or re.search(pattern, _read(path), re.MULTILINE)):
            return True
    for name in os.listdir(project_dir):
        if fnmatch.fnmatch(name, "requirements*.txt") and PYTEST_DEPENDENCY.search(_read(os.path.join(project_dir, name))):
            return True
    return False


def test_argv(tools, files):
    """The argv of the project's test runner, for the named files or the whole suite."""
    if uses_pytest(tools.project_dir):
        if not tools.importable("pytest"):
            raise NotRun("pytest is configured but `%s -m pytest` cannot import it; install the project's dev "
                         "dependencies" % tools.python)
        return [tools.python, "-m", "pytest", "-q", *files]
    if files:
        return [tools.python, "-m", "unittest", *files]
    start = "tests" if os.path.isdir(os.path.join(tools.project_dir, "tests")) else "."
    return [tools.python, "-m", "unittest", "discover", "-s", start, "-t", "."]


def source_files(project_dir):
    for current, dirs, files in os.walk(project_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for name in sorted(files):
            if name.endswith((".py", ".pyi")):
                yield os.path.join(current, name)


def build(project_dir):
    """Parses every source file; a syntax error fails the build."""
    errors = 0
    for path in source_files(project_dir):
        try:
            ast.parse(_read(path), filename=path)
        except (SyntaxError, ValueError) as error:
            errors += 1
            print("%s:%s: %s" % (os.path.relpath(path, project_dir), getattr(error, "lineno", 0) or 0,
                                 getattr(error, "msg", str(error))))
    print("build: %s" % ("ok" if not errors else "%d file(s) do not parse" % errors))
    return 1 if errors else 0


def gate_rules():
    try:
        gate = json.loads(_read(os.path.join(PLUGIN_ROOT, "pack.json"))).get("gate") or {}
    except ValueError:
        gate = {}
    return [rule for rule in gate.get("block") or ["E9", "F"] if not rule.startswith("ASF")], gate.get("targetVersion", "py39")


def has_ruff_config(project_dir):
    if any(os.path.isfile(os.path.join(project_dir, name)) for name in ("ruff.toml", ".ruff.toml")):
        return True
    return bool(re.search(r"^\[tool\.ruff[\].]", _read(os.path.join(project_dir, "pyproject.toml")), re.MULTILINE))


def lint_argv(tools):
    ruff = tools.which("ruff")
    if not ruff:
        raise NotRun("ruff is not on PATH")
    if has_ruff_config(tools.project_dir):
        return [ruff, "check", "."]
    rules, target = gate_rules()
    found = re.search(r"""^requires-python\s*=\s*["'][^"'\d]*3\.(\d+)""", _read(os.path.join(tools.project_dir, "pyproject.toml")), re.MULTILINE)
    return [ruff, "check", "--isolated", "--select", ",".join(rules), "--target-version",
            "py3%s" % found.group(1) if found else target, "."]


def typecheck_argv(tools):
    pyright = tools.which("pyright")
    if not pyright:
        raise NotRun("pyright is not on PATH")
    return [pyright, "--pythonpath", tools.python]


def changed_files(project_dir, base):
    proc = subprocess.run(["git", "-C", project_dir, "diff", "--name-only", "--relative", base + "...HEAD", "--", "*.py"],
                          capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise NotRun("cannot diff against %s: %s" % (base, proc.stderr.strip()[:200]))
    return [path for path in proc.stdout.split() if not TEST_FILE.search(path)]


def uncovered_lines(report):
    return [{"file": path, "line": line} for path, stats in sorted((report.get("src_stats") or {}).items())
            for line in stats.get("violation_lines") or []]


def _run(argv, cwd, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NotRun("budget")
    try:
        return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=remaining)
    except subprocess.TimeoutExpired:
        raise NotRun("budget")
    except OSError as error:
        raise NotRun(str(error))


def coverage_diff(tools, base, out, minutes=15):
    """Changed lines without coverage, through coverage.py or pytest-cov and diff-cover."""
    try:
        diff_cover = tools.which("diff-cover")
        if not diff_cover and not tools.importable("diff_cover"):
            raise NotRun("diff-cover is not installed")
        pytest = uses_pytest(tools.project_dir)
        xml = os.path.join(out, "coverage.xml")
        if pytest and tools.importable("pytest_cov"):
            steps = [[tools.python, "-m", "pytest", "-q", "--cov=.", "--cov-report=xml:" + xml]]
        elif tools.importable("coverage"):
            tests = test_argv(tools, [])[1:]
            steps = [[tools.python, "-m", "coverage", "run", *tests], [tools.python, "-m", "coverage", "xml", "-o", xml]]
        else:
            raise NotRun("no coverage tool (coverage or pytest-cov)")
        os.makedirs(out, exist_ok=True)
        deadline = time.monotonic() + minutes * 60
        for step in steps:
            proc = _run(step, tools.project_dir, deadline)
            if not os.path.isfile(xml) and proc.returncode != 0 and step is steps[-1]:
                raise NotRun("the test run produced no coverage report: %s" % (proc.stdout + proc.stderr)[-300:])
        report_path = os.path.join(out, "diff-cover.json")
        tool = [diff_cover] if diff_cover else [tools.python, "-m", "diff_cover.diff_cover_tool"]
        proc = _run(tool + [xml, "--compare-branch=" + base, "--json-report", report_path], tools.project_dir, deadline)
        if proc.returncode != 0 and not os.path.isfile(report_path):
            proc = _run(tool + [xml, "--compare-branch=" + base, "--format", "json:" + report_path], tools.project_dir, deadline)
        if not os.path.isfile(report_path):
            raise NotRun("diff-cover wrote no report: %s" % (proc.stdout + proc.stderr)[-300:])
        uncovered = uncovered_lines(json.loads(_read(report_path) or "{}"))
        return {"coverage": "fail" if uncovered else "pass", "uncovered": uncovered}
    except NotRun as reason:
        return {"coverage": "not run: %s" % reason, "uncovered": []}


SECTION = re.compile(r"^(Survived|Killed|Timed out|Suspicious|Untested|Skipped)\b")
FILE_HEADER = re.compile(r"^---- (.+?) \(\d+\) ----$")
STATUS_LINE = re.compile(r"^\s*([\w.]+__mutmut_\d+):\s*(\w[\w ]*)$")


def survivors(text):
    """Surviving mutants from `mutmut results`: the sectioned 2.x listing or the `name: status` 3.x lines."""
    found, section, current = [], None, None
    for line in text.splitlines():
        status = STATUS_LINE.match(line)
        if status:
            if status.group(2).strip() == "survived":
                found.append({"file": status.group(1).split(".x_")[0], "mutant": status.group(1)})
            continue
        heading = SECTION.match(line.strip())
        if heading:
            section, current = heading.group(1), None
            continue
        header = FILE_HEADER.match(line.strip())
        if header:
            current = header.group(1)
            continue
        if section == "Survived" and current and re.match(r"^\d+(-\d+)?(,\s*\d+(-\d+)?)*$", line.strip()):
            for part in line.replace(" ", "").split(","):
                low, _, high = part.partition("-")
                for number in range(int(low), int(high or low) + 1):
                    found.append({"file": current, "mutant": str(number)})
    return found


def mutation_diff(tools, base, out, minutes=15):
    """Surviving mutants in the changed source files, through mutmut."""
    try:
        mutmut = tools.which("mutmut")
        if not mutmut and not tools.importable("mutmut"):
            raise NotRun("no mutation tool (mutmut)")
        files = changed_files(tools.project_dir, base)
        if not files:
            raise NotRun("no changed source files")
        tool = [mutmut] if mutmut else [tools.python, "-m", "mutmut"]
        os.makedirs(out, exist_ok=True)
        deadline = time.monotonic() + minutes * 60
        version = _run(tool + ["--version"], tools.project_dir, deadline).stdout
        if re.search(r"\b[3-9]\.\d", version):
            run = tool + ["run"]
        else:
            runner = " ".join(test_argv(tools, []) + (["-x"] if uses_pytest(tools.project_dir) else []))
            run = tool + ["run", "--paths-to-mutate", ",".join(files), "--runner", runner]
        _run(run, tools.project_dir, deadline)
        results = _run(tool + ["results"], tools.project_dir, deadline)
        found = survivors(results.stdout)
        return {"mutation": "fail" if found else "pass", "survivors": found}
    except NotRun as reason:
        return {"mutation": "not run: %s" % reason, "survivors": []}


def _exec(argv, cwd):
    print("$ " + " ".join(argv), flush=True)
    try:
        return subprocess.run(argv, cwd=cwd).returncode
    except OSError as error:
        print("not run: %s" % error)
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["build", "test", "lint", "typecheck", "coverage-diff", "mutation-diff"])
    parser.add_argument("files", nargs="*", help="test: the files to run instead of the whole suite")
    parser.add_argument("--project-dir", default=os.getcwd())
    parser.add_argument("--base", default="main", help="diff gates: the branch or commit to compare with")
    parser.add_argument("--out", default=None, help="diff gates: where reports and the gate JSON go")
    parser.add_argument("--minutes", type=float, default=15, help="diff gates: time budget")
    args = parser.parse_args(argv)
    tools = Tools(args.project_dir)
    if args.command == "build":
        return build(tools.project_dir)
    if args.command in ("coverage-diff", "mutation-diff"):
        out = os.path.abspath(args.out or os.path.join(tools.project_dir, ".superpowers", "gates"))
        gate = coverage_diff if args.command == "coverage-diff" else mutation_diff
        result = gate(tools, args.base, out, args.minutes)
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, args.command + ".json"), "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
        print(json.dumps(result))
        return 0
    try:
        command = {"test": lambda: test_argv(tools, args.files), "lint": lambda: lint_argv(tools),
                   "typecheck": lambda: typecheck_argv(tools)}[args.command]()
    except NotRun as reason:
        print("not run: %s" % reason)
        return 1 if args.command == "test" else 0
    return _exec(command, tools.project_dir)


if __name__ == "__main__":
    sys.exit(main())
