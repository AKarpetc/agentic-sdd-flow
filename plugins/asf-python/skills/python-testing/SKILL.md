---
name: python-testing
description: >
  Python test conventions for the asf-python pack: choosing between stdlib unittest and pytest, fixtures and
  setUp, temp files and directories, keeping tests off the network and the real clock, and carrying an
  acceptance-criterion id (`@pytest.mark.ac("AC-3")`, `test_ac3_…`). Use when writing or reviewing Python
  tests, setting up a test layout, or tagging tests with AC ids.
---

# Python testing

## Which runner

- The project's. pytest when it has `pytest.ini`, `conftest.py`, `[tool.pytest.ini_options]` in
  `pyproject.toml` or a pytest dependency; stdlib `unittest` otherwise. `pyrun.py test` makes the same choice.
- A stdlib-only project keeps `unittest`: adding pytest is a new dependency and needs approval.
- pytest runs `unittest.TestCase` classes too, so a project moving to pytest keeps its old tests.

| | unittest | pytest |
|---|---|---|
| Run all | `python3 -m unittest discover -s tests -t .` | `python3 -m pytest -q` |
| Run one file | `python3 -m unittest tests/test_store.py` | `python3 -m pytest -q tests/test_store.py` |
| Shared setup | `setUp` / `setUpClass`, helpers on a base `TestCase` | fixtures in `conftest.py` |
| Many cases | `with self.subTest(case=…)` | `@pytest.mark.parametrize` |
| Errors | `with self.assertRaises(ValueError) as raised` | `with pytest.raises(ValueError, match="…")` |

`unittest discover` finds a directory only when it is a package (`__init__.py`) or the start directory.

## Fixtures and fakes

- Build inputs in the test or a small builder function; no shared mutable module-level state.
- At a boundary (HTTP, clock, subprocess, mail, storage), inject a fake callable or a small class with the
  same call shape. Patch with `unittest.mock.patch("pkg.module.name")` — the name where it is used — only
  when the code takes no parameter for it. Never mock the unit under test.
- Time: pass `now` in, or patch the module's clock function; never `sleep`.
- Randomness: a seeded `random.Random(0)` passed in.

## Files and directories

- pytest: the `tmp_path` fixture. unittest: `self.tmp = tempfile.TemporaryDirectory()` and
  `self.addCleanup(self.tmp.cleanup)` in `setUp`.
- Point the code at the temp directory through a parameter or an environment variable the code reads at the
  edge; never write into the repository, the home directory or a real data directory.
- SQLite: a file in the temp directory, or `":memory:"` when the code accepts a connection.

## No network

- A test that opens a socket is a defect. Fake the client at the boundary; parsers of external APIs are fed
  saved raw responses kept next to the tests.
- An HTTP handler is tested through its entry point (`handler(request)`, the framework's test client, or the
  server's dispatch function) without binding a port, unless the brief is about the server itself; then bind
  `127.0.0.1` port `0` and stop it in cleanup.

## Acceptance-criterion ids

- pytest: `@pytest.mark.ac("AC-3")` on the test, with the marker registered once:
  `markers = ["ac(id): acceptance criterion id"]` under `[tool.pytest.ini_options]`, or
  `config.addinivalue_line("markers", "ac(id): acceptance criterion id")` in `conftest.py`.
- unittest, or pytest without the marker: the test name starts with the id, `test_ac3_rejects_an_empty_url`.
- `trace.py` reads both forms from the added lines of test files and prints every criterion with no test.

## What a test asserts

What a caller sees: the return value, the exception and its message, the exit code and the stdout/stderr of
`main(argv)` (`capsys` in pytest, `contextlib.redirect_stdout` in unittest), the rows or files written. A test
that still passes when the code returns `None` checks nothing.
