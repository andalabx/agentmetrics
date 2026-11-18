"""Scrubbing for anything free-form that leaves the machine (error text, and content when it is
turned on). The server scrubs again; this is the first line of defence."""

from __future__ import annotations

import re
from typing import Any

_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"am_[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bey[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"),
    re.compile(
        r"(?i)((?:api[-_]?key|access[-_]?token|secret|password|passwd|token|authorization)"
        r"[\"']?\s*[=:]\s*[\"']?)[^\s\"'&,}\]]{6,}"
    ),
)


def scrub(text: str) -> str:
    """Replace anything that looks like a credential."""
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: f"{m.group(1)}[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text


def clean(value: Any, limit: int) -> str:
    """Scrubbed text cut to `limit` characters, with a marker when something was cut."""
    text = value if isinstance(value, str) else str(value)
    text = scrub(text)
    if len(text) > limit:
        return f"{text[:limit]}… [{len(text) - limit} more characters]"
    return text
