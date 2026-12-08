from logstats.parse import Entry, parse_line


def test_a_well_formed_line_becomes_an_entry():
    assert parse_line("2026-03-01T10:00:00Z GET /api/items 200 123ms\n") == Entry(
        "2026-03-01T10:00:00Z", "GET", "/api/items", 200, 123)


def test_a_line_in_another_format_is_none():
    assert parse_line("GET /api/items 200") is None
    assert parse_line("") is None
