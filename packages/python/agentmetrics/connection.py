# Where an SDK learns the server address and key when the code does not say.
#
# Order: what the code passes, then AGENTMETRICS_URL and AGENTMETRICS_API_KEY in the environment,
# then a private file that `agentmetrics setup` writes. The JavaScript SDK reads the same file,
# so setting up once connects every language on the machine.

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

DEFAULT_URL = "http://localhost:8099"
ENV_URL = "AGENTMETRICS_URL"
ENV_KEY = "AGENTMETRICS_API_KEY"
ENV_FILE = "AGENTMETRICS_CONNECTION_FILE"


def connection_path(
    env: "Mapping[str, str] | None" = None,
    home: "Path | None" = None,
    platform: "str | None" = None,
) -> Path:
    values: Mapping[str, str] = os.environ if env is None else env
    override = values.get(ENV_FILE)
    if override:
        return Path(override).expanduser()
    if (platform or sys.platform) == "win32":
        base = Path(values.get("APPDATA") or (home or Path.home()) / "AppData" / "Roaming")
        return base / "agentmetrics" / "connection.json"
    base = Path(values.get("XDG_CONFIG_HOME") or (home or Path.home()) / ".config")
    return base / "agentmetrics" / "connection.json"


def load_connection(path: "Path | None" = None) -> "dict[str, str]":
    """What the connection file says, or nothing when it is missing or unreadable."""
    try:
        data: Any = json.loads((path or connection_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in ("url", "api_key") and isinstance(v, str) and v}


def save_connection(url: str, api_key: str, path: "Path | None" = None) -> Path:
    """Write the connection so that only the current user can read it."""
    target = path or connection_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"url": url, "api_key": api_key}, indent=2) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(body)
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def resolve(api_key: "str | None" = None, base_url: "str | None" = None) -> "tuple[str, str]":
    """The key and address to use: the arguments, then the environment, then the file."""
    stored = load_connection()
    key = api_key or os.environ.get(ENV_KEY) or stored.get("api_key") or ""
    url = base_url or os.environ.get(ENV_URL) or stored.get("url") or DEFAULT_URL
    return key, url
