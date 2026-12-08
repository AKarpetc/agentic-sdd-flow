"""Hidden acceptance checks for LOG-7; each test function is one check."""

import json

import pytest

LINES = [
    "2026-03-01T10:00:00Z GET /api/items 200 40ms",
    "2026-03-01T10:00:01Z GET /api/items 200 10ms",
    "2026-03-01T10:00:02Z GET /api/items 503 30ms",
    "2026-03-01T10:00:03Z GET /api/items 404 20ms",
    "2026-03-01T10:00:04Z POST /api/orders 201 100ms",
    "2026-03-01T10:00:05Z POST /api/orders 500 300ms",
    "2026-03-01T10:00:06Z GET /health 200 1ms",
    "2026-03-01T10:00:07Z GET /api/users 200 7ms",
    "2026-03-01T10:00:08Z GET /api/users 200 9ms",
]


def log_file(tmp_path, lines=LINES):
    path = tmp_path / "access.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def run(argv, capsys):
    from logstats.cli import main
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_percentile_follows_the_nearest_rank_rule():
    from logstats.stats import percentile
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile(list(range(1, 21)), 95) == 19
    assert percentile([5], 95) == 5


def test_percentile_of_a_single_value_is_that_value():
    from logstats.stats import percentile
    assert percentile([42], 50) == 42


def test_build_report_returns_path_stats_sorted_by_count_then_path():
    from logstats.parse import parse_line
    from logstats.report import PathStats, build_report
    report = build_report([parse_line(line) for line in LINES])
    assert all(isinstance(row, PathStats) for row in report)
    assert [row.path for row in report] == ["/api/items", "/api/orders", "/api/users", "/health"]
    assert [row.count for row in report] == [4, 2, 2, 1]


def test_errors_count_only_5xx_responses():
    from logstats.parse import parse_line
    from logstats.report import build_report
    report = {row.path: row for row in build_report([parse_line(line) for line in LINES])}
    assert (report["/api/items"].errors, report["/api/orders"].errors, report["/health"].errors) == (1, 1, 0)


def test_report_percentiles_use_the_nearest_rank_rule():
    from logstats.parse import parse_line
    from logstats.report import build_report
    report = {row.path: row for row in build_report([parse_line(line) for line in LINES])}
    assert (report["/api/items"].p50_ms, report["/api/items"].p95_ms) == (20, 40)
    assert (report["/api/orders"].p50_ms, report["/api/orders"].p95_ms) == (100, 300)


def test_report_prints_a_header_and_tab_separated_rows(tmp_path, capsys):
    code, out, _ = run(["report", log_file(tmp_path)], capsys)
    assert code == 0
    assert out.splitlines() == [
        "path\tcount\terrors\tp50_ms\tp95_ms",
        "/api/items\t4\t1\t20\t40",
        "/api/orders\t2\t1\t100\t300",
        "/api/users\t2\t0\t7\t9",
        "/health\t1\t0\t1\t1",
    ]


def test_json_output_has_the_same_rows(tmp_path, capsys):
    code, out, _ = run(["report", log_file(tmp_path), "--json"], capsys)
    assert code == 0
    rows = json.loads(out)
    assert rows[0] == {"path": "/api/items", "count": 4, "errors": 1, "p50_ms": 20, "p95_ms": 40}
    assert [row["path"] for row in rows] == ["/api/items", "/api/orders", "/api/users", "/health"]


def test_min_count_leaves_out_rare_paths(tmp_path, capsys):
    code, out, _ = run(["report", log_file(tmp_path), "--min-count", "2"], capsys)
    assert code == 0
    assert [line.split("\t")[0] for line in out.splitlines()[1:]] == ["/api/items", "/api/orders", "/api/users"]


def test_malformed_lines_are_skipped_and_counted_on_stderr(tmp_path, capsys):
    lines = LINES + ["garbage", "GET /x 200", ""]
    code, out, err = run(["report", log_file(tmp_path, lines)], capsys)
    assert code == 0
    assert "skipped 2 malformed lines" in err
    assert len(out.splitlines()) == 5


def test_an_unreadable_file_exits_2_with_a_message(tmp_path, capsys):
    missing = str(tmp_path / "missing.log")
    code, out, err = run(["report", missing], capsys)
    assert code == 2
    assert err.strip() == "error: cannot read %s" % missing
    assert "Traceback" not in err


def test_summary_keeps_its_output(tmp_path, capsys):
    code, out, _ = run(["summary", log_file(tmp_path, LINES[:3])], capsys)
    assert code == 0
    assert out == "requests\t3\np50_ms\t30\n"
