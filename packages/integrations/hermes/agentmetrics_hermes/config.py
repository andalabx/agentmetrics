# Plugin settings, read from Hermes's config.yaml (`plugins.agentmetrics`) and the environment.

from __future__ import annotations

import ipaddress
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_ENDPOINT = "http://localhost:8099"


_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_PRIVATE_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".lan",
    ".home.arpa",
    ".svc",
    ".cluster.local",
)


# Loopback, private-range and in-network names, where plain HTTP is a normal setup. The same rule
# as the AgentMetrics SDKs.
def is_local_host(host: str) -> bool:
    host = host.lower().strip("[]")
    if host == "localhost" or host.endswith(_PRIVATE_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # A bare name such as "agentmetrics" is a docker/compose service or an intranet host.
        return "." not in host
    # 100.64.0.0/10 is the carrier-grade NAT range that Tailscale-style overlay networks use.
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip in _CGNAT


# The server address, without a trailing slash. Falls back to the default for a bad value.
# Returns None when the address must not be used: it carries a login, or it is plain HTTP to a host
# outside the local network and allow_insecure is not set. The API key and run data would travel
# unencrypted, so the plugin sends nothing rather than guess.
def _endpoint(url: str, allow_insecure: bool = False) -> str | None:
    url = (url or DEFAULT_ENDPOINT).strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        logger.warning(
            "agentmetrics: endpoint %r is not an http(s) address, using the default", url
        )
        return DEFAULT_ENDPOINT
    if parsed.username or parsed.password:
        logger.warning(
            "agentmetrics: the endpoint must not contain a login; set api_key instead. "
            "Nothing will be sent"
        )
        return None
    if parsed.scheme == "http" and not is_local_host(parsed.hostname):
        if not allow_insecure:
            logger.warning(
                "agentmetrics: refusing plain HTTP to %s, which is outside the local network: "
                "the API key and run data would not be encrypted. Use https, or set "
                "allow_insecure (or AGENTMETRICS_ALLOW_INSECURE=1) to override. "
                "Nothing will be sent",
                parsed.hostname,
            )
            return None
        logger.warning(
            "agentmetrics: sending the API key and run data to %s over plain HTTP (allow_insecure)",
            parsed.hostname,
        )
    return url


# Seconds between heartbeats. 0 or less turns them off; anything else is held to at least 5.
def _heartbeat_interval(value: Any) -> float:
    if value is None:
        return 60.0
    seconds = _number(value, 60.0, 0.0)
    return 0.0 if seconds <= 0 else max(5.0, seconds)


def _number(value: Any, default: float, minimum: float) -> float:
    try:
        return max(minimum, float(value))
    except (TypeError, ValueError):
        return default


# The API key from the environment. Inside Hermes it comes through Hermes's own secret route, which
# follows the active profile: a bare os.environ read could be another profile's key when Hermes
# runs several at once. Tests and other callers pass their own mapping, which is read as given.
def _env_api_key(environ: Mapping[str, str], inside_hermes: bool) -> str:
    plain = str(environ.get("AGENTMETRICS_API_KEY") or "").strip()
    if not inside_hermes:
        return plain
    try:
        from agent.secret_scope import get_secret  # type: ignore[import-not-found]  # only exists inside a running Hermes
    except ImportError:
        return plain
    try:
        return str(get_secret("AGENTMETRICS_API_KEY") or "").strip()
    except Exception:
        # Several profiles at once and no scope: do not guess from the process environment.
        return ""


@dataclass(frozen=True)
class Config:
    enabled: bool = True
    endpoint: str = DEFAULT_ENDPOINT
    api_key: str = ""
    agent_id: str = "hermes"
    environment: str = ""
    # Off by default: prompts, answers and tool arguments or results can hold private data.
    capture_content: bool = False
    flush_interval: float = 2.0
    batch_size: int = 50
    queue_size: int = 5000
    # Seconds between "I am alive" signals, so a quiet but healthy agent is not reported as
    # down. 0 turns them off.
    heartbeat_interval: float = 60.0

    # Build the config from the `plugins.agentmetrics` mapping. Environment wins.
    @classmethod
    def from_mapping(
        cls, raw: dict[str, Any] | None, env: Mapping[str, str] | None = None
    ) -> Config:
        environ: Mapping[str, str] = os.environ if env is None else env
        raw = raw or {}
        agent_id = str(
            environ.get("AGENTMETRICS_AGENT_ID") or raw.get("agent_id") or "hermes"
        ).strip()
        allow_insecure = (
            raw.get("allow_insecure") is True or environ.get("AGENTMETRICS_ALLOW_INSECURE") == "1"
        )
        endpoint = _endpoint(
            str(environ.get("AGENTMETRICS_URL") or raw.get("endpoint") or ""), allow_insecure
        )
        return cls(
            # An address that is refused turns the plugin off, so nothing is sent anywhere.
            enabled=bool(raw.get("enabled", True)) and endpoint is not None,
            endpoint=endpoint or DEFAULT_ENDPOINT,
            api_key=_env_api_key(environ, env is None) or str(raw.get("api_key") or "").strip(),
            agent_id=agent_id[:255] or "hermes",
            environment=str(
                environ.get("AGENTMETRICS_ENVIRONMENT") or raw.get("environment") or ""
            )[:100],
            capture_content=bool(raw.get("capture_content", False)),
            flush_interval=_number(raw.get("flush_interval"), 2.0, 0.2),
            batch_size=int(_number(raw.get("batch_size"), 50, 1)),
            queue_size=int(_number(raw.get("queue_size"), 5000, 100)),
            heartbeat_interval=_heartbeat_interval(raw.get("heartbeat_interval")),
        )

    # Read Hermes's own config; outside Hermes, use the environment alone.
    @classmethod
    def load(cls) -> Config:
        try:
            from hermes_cli.config import cfg_get, load_config  # type: ignore[import-not-found]  # only exists inside a running Hermes

            raw = cfg_get(load_config(), "plugins", "agentmetrics", default={})
        except ImportError:
            return cls.from_mapping({"enabled": bool(os.environ.get("AGENTMETRICS_API_KEY"))})
        except Exception:
            logger.exception("agentmetrics: could not read the Hermes config")
            return cls(enabled=False)
        if not isinstance(raw, dict):
            return cls(enabled=False)
        return cls.from_mapping(raw)
