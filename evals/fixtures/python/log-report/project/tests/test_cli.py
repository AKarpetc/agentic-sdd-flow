from logstats.cli import main
from logstats.stats import percentile


def test_summary_prints_the_count_and_the_median(tmp_path, capsys):
    log = tmp_path / "access.log"
    log.write_text("\n".join([
        "2026-03-01T10:00:00Z GET /a 200 30ms",
        "2026-03-01T10:00:01Z GET /a 200 10ms",
        "2026-03-01T10:00:02Z GET /b 500 20ms",
    ]) + "\n", encoding="utf-8")
    assert main(["summary", str(log)]) == 0
    assert capsys.readouterr().out == "requests\t3\np50_ms\t20\n"


def test_the_median_of_an_odd_sample_is_its_middle_value():
    assert percentile([5, 1, 3, 2, 4], 50) == 3
