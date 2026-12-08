# LOG-7 — Per-path latency report

`logstats` (a stdlib-only package with a `python -m logstats` command line) prints a one-line summary of an
access log. Add a per-path report.

Log lines look like `2026-03-01T10:00:00Z GET /api/items 200 123ms`; `logstats.parse.parse_line` reads them.

Acceptance criteria:
1. `logstats.report.build_report(entries, min_count=1)` takes parsed entries and returns a list of
   `logstats.report.PathStats` dataclasses with the fields `path`, `count`, `errors`, `p50_ms`, `p95_ms`
   (all ints except `path`), one per path, sorted by `count` descending, then by `path` ascending.
2. `errors` counts the entries whose status is 500 or above; 4xx responses are not errors.
3. `p50_ms` and `p95_ms` are the 50th and 95th percentiles of the path's latencies, computed by
   `logstats.stats.percentile` — the nearest-rank rule its docstring states is the single rule for the whole
   package, and `summary` keeps using it.
4. `logstats.cli.main(["report", <file>])` prints a header line `path\tcount\terrors\tp50_ms\tp95_ms` and one
   tab-separated line per path in the order of 1, and returns 0.
5. `--json` prints instead a JSON array of objects with the keys `path`, `count`, `errors`, `p50_ms`, `p95_ms`,
   in the same order.
6. `--min-count N` leaves out the paths with fewer than `N` entries (default 1).
7. Blank lines are ignored. Other lines that do not parse are skipped; when there are any, the command writes
   `skipped <N> malformed lines` to stderr and still returns 0.
8. A file that cannot be read → `error: cannot read <file>` on stderr, return code 2, no traceback.
9. `python3 -m pytest -q` passes, and the tests cover every rule above.
10. Commit messages are `LOG-7: <Description>`.

The acceptance client calls `main([...])` from `logstats.cli` with a log file in a temporary directory and
reads stdout, stderr and the return code; it also imports `build_report` and `percentile` directly.
