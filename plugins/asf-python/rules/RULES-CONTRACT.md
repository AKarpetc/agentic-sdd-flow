# Rules Contract (Python) — NON-NEGOTIABLE

The compact digest of the Python pack's conventions, injected into every session and subagent next to the
core contract (service first, minimal diff, process, commit format), which it does not repeat. It applies to
package code in files matching the pack's `sourceGlobs` (`.py`, `.pyi`). A project's own pattern,
`pyproject.toml` and ruff configuration win over this contract.

## Structure and modules

- Library code lives in a package; entry modules only parse arguments and call `main()`, guarded by
  `if __name__ == "__main__":`.
- `main(argv=None) -> int` returns the exit code and the guard is `sys.exit(main())`.
- Every module opens with a docstring of one or two lines saying what it owns.
- Paths are `pathlib.Path` anchored on `Path(__file__)` or an explicit root, never on the current directory.
- Target the interpreter the project runs (`requires-python`, or the system `python3` for stdlib-only tools),
  and never below 3.9; use no syntax above the target.
- Nothing runs on import: no I/O, network or environment reads at module level beyond constants.
- Docstrings are one or two lines of the idea; `#` comments say only the non-obvious why, never a ticket, plan
  or history.

## Typing

- Package code has full annotations on every function signature; one-off scripts under `tools/` or `scripts/`
  may stay untyped.
- Below Python 3.10, begin the module with `from __future__ import annotations`; use `list[str]` and
  `X | None`, not `typing.List`/`Optional`.
- `# type: ignore` carries an error code and a reason; `Any` stays at the JSON/IO boundary and is narrowed on
  entry.
- Pyright (basic) is the type check for typed packages; the language server reports its diagnostics after
  every edit — fix the ones the edit introduced.

## Data classes

- Mutable defaults use `field(default_factory=...)`; never a literal `[]`/`{}` default, in a dataclass or a
  function signature.

## Errors

- Raise a specific built-in (`ValueError`, `RuntimeError`, `OSError`) with a message that names the bad value
  and what to do.
- No bare `except:`; `except Exception` only at a process or loop boundary that records the failure (log,
  status row, exit code) and carries on; never `except ...: pass`.
- Failures at the CLI edge become a stderr message and a non-zero exit code, not a traceback.

## I/O and side effects

- Every network call and subprocess has a timeout.
- Use the HTTP client the project already has (stdlib `urllib` in zero-dependency tools); do not add
  `requests` to a stdlib-only project.
- Subprocesses take an argv list, never `shell=True`; pass `check=True` or inspect `returncode`.
- Secrets and tokens come from the environment or `.env` at the edge; a missing one raises an error naming the
  variable.

## Async

- Do not introduce `asyncio` into a synchronous project.
- Where async exists: one `asyncio.run` at the entry, no blocking call inside a coroutine, every await on I/O
  under a timeout.

## CLI and scripts

- `argparse` with subcommands; no `click`/`typer` unless already a dependency.
- Results go to stdout, diagnostics to stderr.
- A script runs from the project root without installation; a thin wrapper may pin the interpreter.

## Dependencies

- Standard library first; a new third-party package needs approval.
- Declare dependencies where the project does (`[project]` in `pyproject.toml`, or `requirements.txt`) with a
  lower bound; test tools go in a `dev` extra.

## Tests

- Use the project's runner: `unittest` (stdlib) where that is what exists, `pytest` where the project has it;
  new projects with dependencies use `pytest`.
- Files are `test_*.py`, names read as behaviour: `test_refund_is_split_by_month`.
- No network, real credentials, real clock or real data directory: inject a fake callable at the boundary, or
  `patch` the name where it is used.
- Files and databases go in `tempfile.TemporaryDirectory` / `tmp_path`; register cleanup with `addCleanup` or
  a fixture.
- Prefer a small hand-written fake (a class with the same call shape) to a chain of `MagicMock`s; never mock
  the unit under test.
- A test that still passes when the code returns `None`/empty checks nothing: assert what a caller sees.
- Acceptance-criterion id: `@pytest.mark.ac("AC-3")` (marker registered in `pyproject.toml` or `conftest.py`),
  or `test_ac3_<behaviour>` — the only form where the runner is `unittest`.

## What the write gate checks

- Scope: `*.py` and `*.pyi` files, run with ruff on the file after each Write/Edit; only violations new
  relative to the file before the edit count, existing ones never do.
- Blocking set: syntax errors and undefined names (`E9`, `F`), bugbear (`B`), `except ...: pass` (`S110`,
  `S112`), bare `except:` (`E722`), `shell=True` (`S602`), and `ASF100` — a `requests` call, `urlopen` or
  `subprocess.run`/`call`/`check_call`/`check_output` without `timeout=`.
- Report-only set: blind `except Exception` (`BLE`), naive `datetime.now()` (`DTZ`), syntax upgradable for the
  target version (`UP`), `ASF101` — `# type: ignore` without an error code.
- The project's own ruff configuration (`[tool.ruff]` in `pyproject.toml`, `ruff.toml`) replaces the built-in
  selection; its findings outside the blocking set are report-only. `--target-version` comes from
  `requires-python`, else `py39`.
- In this release the gate is advisory: it reports the blocking set as violations to fix and never rejects a
  write. Without ruff it skips silently.
- Never checked by the gate: formatting, import order, line length, docstring presence, test content.

## Delegation

| The job | Hand it to |
|---|---|
| Implement a ticket end to end (sizing, route, workflow) | `/asf-python:py-feature` |
| Review a branch, a diff or an MR | `py-reviewer` |
| Write or repair tests, close coverage or mutation gaps | `py-tests-writer` |
| Run a plan through the workflow | `py-sdd` (through `py-feature`) |
| unittest or pytest conventions, fixtures, temp dirs, AC naming | the `python-testing` skill |
