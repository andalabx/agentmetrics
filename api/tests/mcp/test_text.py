from datetime import UTC, datetime

import pytest
from app.mcp_server import text
from mcp.server.mcpserver.exceptions import ToolError

AT = datetime(2026, 12, 6, 15, 30, tzinfo=UTC)


def test_clean_strips_control_characters_and_caps_length():
    assert text.clean("a\x00b\x1b[31m\n\n c") == "ab[31m c"
    capped = text.clean("x" * 1000)
    assert capped is not None and len(capped) == 300 and capped.endswith("…")
    assert text.clean(None) is None


@pytest.mark.parametrize(
    ("value", "words"),
    [(0, "$0"), (0.0041, "$0.0041"), (12.4, "$12.40"), (1234.5, "$1,234.50")],
)
def test_money(value, words):
    assert text.money(value) == words


@pytest.mark.parametrize(
    ("ms", "words"),
    [
        (850, "850 ms"),
        (18420, "18.4 s"),
        (200000, "3 min 20 s"),
        (3_600_000, "1 h"),
        (5_400_000, "1 h 30 min"),
    ],
)
def test_duration(ms, words):
    assert text.duration(ms) == words


def test_percent():
    assert (
        text.percent(0.1) == "10%" and text.percent(0.125) == "12.5%" and text.percent(None) is None
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("24h", "2026-12-05T15:30:00Z"),
        ("7d", "2026-11-29T15:30:00Z"),
        ("today", "2026-12-06T00:00:00Z"),
        ("yesterday", "2026-12-05T00:00:00Z"),
        ("this_week", "2026-11-30T00:00:00Z"),
        ("2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"),
        ("2026-12-01T10:00:00", "2026-12-01T10:00:00Z"),
    ],
)
def test_times(value, expected):
    assert text.iso(text.parse_time(value, AT)) == expected


def test_a_bad_time_says_what_is_accepted():
    with pytest.raises(ToolError, match="invalid_argument"):
        text.parse_time("last tuesday-ish")


def test_server_times_are_marked_utc():
    assert text.utc("2026-12-06T19:05:33") == "2026-12-06T19:05:33Z"
    assert text.utc("2026-12-06T19:05:33+00:00") == "2026-12-06T19:05:33Z"
    assert text.utc(None) is None


def test_a_page_says_where_the_next_one_starts():
    assert text.page([{}] * 25, 60, 0, 25)["next_offset"] == 25
    assert text.page([{}] * 10, 10, 0, 25)["next_offset"] is None


def test_a_long_list_is_cut_and_says_so():
    result = {
        "items": [{"x": "y" * 500} for _ in range(100)],
        "total": 100,
        "next_offset": None,
        "truncated": False,
    }
    fitted = text.fit(result)
    assert fitted["truncated"] is True and len(fitted["items"]) < 100
    assert fitted["next_offset"] == len(fitted["items"])
    assert "cut to fit" in fitted["note"]


def test_a_small_result_is_untouched():
    result = {"items": [1, 2], "truncated": False}
    assert text.fit(result) == {"items": [1, 2], "truncated": False}
