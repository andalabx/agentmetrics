# Turning what the server returns into something an agent can quote without recomputing it.

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from agentmetrics_mcp.errors import fail

# Text that comes from monitored agents (errors, ids, tool names) can be written by anyone who
# can talk to them. It is cut short, stripped of control characters and returned only in named
# data fields.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SPACE = re.compile(r"\s+")

MAX_CHARS = 20_000


def clean(value: Any, limit: int = 300) -> str | None:
    if value is None:
        return None
    text = _SPACE.sub(" ", _CONTROL.sub("", str(value))).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def money(value: float | None) -> str | None:
    if value is None:
        return None
    if value == 0:
        return "$0"
    return f"${value:,.2f}" if value >= 0.01 else f"${value:.4f}"


def duration(ms: float | None) -> str | None:
    if ms is None:
        return None
    if ms < 1000:
        return f"{ms:.0f} ms"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes} min {rest} s" if rest else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def percent(fraction: float | None) -> str | None:
    if fraction is None:
        return None
    return f"{fraction * 100:.1f}".rstrip("0").rstrip(".") + "%"


def now() -> datetime:
    return datetime.now(UTC)


def as_of() -> str:
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


_RELATIVE = re.compile(r"^(\d+)\s*([hd])$")


# An ISO 8601 time or a relative one: 24h, 7d, today, yesterday, this_week.
def parse_time(value: str | None, at: datetime | None = None) -> datetime | None:
    if not value:
        return None
    at = at or now()
    word = value.strip().lower()
    match = _RELATIVE.match(word)
    if match:
        amount = int(match.group(1))
        return at - (timedelta(hours=amount) if match.group(2) == "h" else timedelta(days=amount))
    midnight = at.replace(hour=0, minute=0, second=0, microsecond=0)
    if word == "today":
        return midnight
    if word == "yesterday":
        return midnight - timedelta(days=1)
    if word == "this_week":
        return midnight - timedelta(days=midnight.weekday())
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        raise fail(
            "invalid_argument",
            f"'{value}' is not a time. Use an ISO 8601 time or 24h, 7d, today, yesterday, this_week.",
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(value: Any) -> str | None:
    """A server time as UTC with a Z, whether or not the server marked it as UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return clean(value, 40)
    return iso(parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC))


# A list result in one shape. `total` is how many exist, `next_offset` where the next page starts.
def page(items: list[dict[str, Any]], total: int, offset: int, limit: int) -> dict[str, Any]:
    end = offset + len(items)
    return {
        "as_of": as_of(),
        "items": items,
        "total": total,
        "next_offset": end if end < total else None,
        "truncated": False,
        "limit": limit,
    }


# Keep one result under the size an agent can take. A list loses rows from the end and says so.
def fit(result: dict[str, Any], limit: int = MAX_CHARS) -> dict[str, Any]:
    def size() -> int:
        return len(json.dumps(result, default=str))

    if size() <= limit:
        return result
    items = result.get("items")
    if isinstance(items, list):
        while items and size() > limit:
            items.pop()
        result["truncated"] = True
        if result.get("next_offset") is None and result.get("total", 0) > len(items):
            result["next_offset"] = result.get("offset", 0) + len(items)
        result["note"] = "The list was cut to fit. Ask for the next page to see the rest."
        return result
    result["truncated"] = True
    result["note"] = "This result was cut to fit. Ask for a narrower section."
    return {k: v for k, v in result.items() if len(json.dumps(v, default=str)) < limit // 2}
