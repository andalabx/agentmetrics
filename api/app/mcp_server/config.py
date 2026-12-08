import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_URL = "http://localhost:8099"
DEFAULT_TOOLSETS = ("core", "costs", "alerts", "docs")
ALL_TOOLSETS = ("core", "costs", "alerts", "docs", "infra", "audit")
DEFAULT_MAX_ROWS = 25
HARD_MAX_ROWS = 100


# Something the person starting the server can fix. The message says what.
class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)
    url: str = DEFAULT_URL
    toolsets: tuple[str, ...] = DEFAULT_TOOLSETS
    max_rows: int = DEFAULT_MAX_ROWS
    include_content: bool = False
    allow_write_key: bool = False


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def read_key(env: Mapping[str, str]) -> str:
    key = (env.get("AGENTMETRICS_API_KEY") or "").strip()
    path = (env.get("AGENTMETRICS_API_KEY_FILE") or "").strip()
    if not key and path:
        try:
            key = Path(path).expanduser().read_text(encoding="utf-8").strip()
        except OSError:
            raise ConfigError(f"Could not read the key file {path}.") from None
    if not key:
        raise ConfigError(
            "No API key. Set AGENTMETRICS_API_KEY or AGENTMETRICS_API_KEY_FILE to a read-only key."
        )
    return key


def parse_toolsets(value: str | None) -> tuple[str, ...]:
    if not value:
        return DEFAULT_TOOLSETS
    names = tuple(dict.fromkeys(p.strip() for p in value.split(",") if p.strip()))
    unknown = [n for n in names if n not in ALL_TOOLSETS]
    if unknown:
        raise ConfigError(f"Unknown toolset {unknown[0]}. Choose from {', '.join(ALL_TOOLSETS)}.")
    return names


def load(env: Mapping[str, str] | None = None, **overrides: object) -> Settings:
    env = dict(os.environ if env is None else env)
    url = str(overrides.get("url") or env.get("AGENTMETRICS_URL") or DEFAULT_URL).rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ConfigError("AGENTMETRICS_URL must start with http:// or https://.")
    rows_text = str(overrides.get("max_rows") or env.get("AGENTMETRICS_MCP_MAX_ROWS") or "")
    try:
        rows = int(rows_text) if rows_text else DEFAULT_MAX_ROWS
    except ValueError:
        raise ConfigError("AGENTMETRICS_MCP_MAX_ROWS must be a number.") from None
    return Settings(
        api_key=str(overrides.get("api_key") or read_key(env)),
        url=url,
        toolsets=parse_toolsets(
            str(overrides.get("toolsets") or env.get("AGENTMETRICS_MCP_TOOLSETS") or "") or None
        ),
        max_rows=max(1, min(rows, HARD_MAX_ROWS)),
        include_content=bool(overrides.get("include_content"))
        or _truthy(env.get("AGENTMETRICS_MCP_INCLUDE_CONTENT")),
        allow_write_key=bool(overrides.get("allow_write_key")),
    )


# Settings for serving over HTTP, where each request brings its own key. The audit group is not
# offered there: it needs a key that can write, and a URL should only ever take read-only keys.
def load_for_http(env: Mapping[str, str] | None = None, **overrides: object) -> Settings:
    env = dict(os.environ if env is None else env)
    rows_text = str(overrides.get("max_rows") or env.get("AGENTMETRICS_MCP_MAX_ROWS") or "")
    try:
        rows = int(rows_text) if rows_text else DEFAULT_MAX_ROWS
    except ValueError:
        raise ConfigError("AGENTMETRICS_MCP_MAX_ROWS must be a number.") from None
    toolsets = parse_toolsets(
        str(overrides.get("toolsets") or env.get("AGENTMETRICS_MCP_TOOLSETS") or "") or None
    )
    if "audit" in toolsets:
        raise ConfigError("The audit toolset needs an admin key, so it is not served over HTTP.")
    return Settings(
        api_key="",
        url=str(overrides.get("url") or ""),
        toolsets=toolsets,
        max_rows=max(1, min(rows, HARD_MAX_ROWS)),
        include_content=bool(overrides.get("include_content"))
        or _truthy(env.get("AGENTMETRICS_MCP_INCLUDE_CONTENT")),
    )
