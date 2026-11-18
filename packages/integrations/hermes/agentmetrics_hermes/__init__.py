"""AgentMetrics for Hermes Agent.

A Hermes plugin that turns each turn of an agent into a trace: one `agent_end` run with the
totals, and `chat` / `execute_tool` / `invoke_agent` steps inside it. It uses only the standard
library, so it works from a plain plugin directory with nothing extra installed:

    mkdir -p ~/.hermes/plugins && cp -r agentmetrics_hermes ~/.hermes/plugins/agentmetrics
    # config.yaml
    plugins:
      enabled: [agentmetrics]
      agentmetrics:
        endpoint: http://localhost:8099
        api_key: am_...
        agent_id: my-agent        # optional
        capture_content: false    # true also sends prompts, answers and tool arguments (scrubbed)

It also installs as a pip package that declares the `hermes_agent.plugins` entry point.
"""

from __future__ import annotations

import logging
from typing import Any

from .collector import Collector
from .config import Config
from .transport import Transport

__version__ = "0.3.0"
__all__ = ["register"]

logger = logging.getLogger(__name__)

_transport: Transport | None = None


def _valid_hooks() -> set[str] | None:
    """The hook names this Hermes defines, or None outside Hermes."""
    try:
        from hermes_cli.plugins import VALID_HOOKS  # type: ignore[import-not-found]  # only exists inside a running Hermes

        return set(VALID_HOOKS)
    except Exception:
        return None


def register(ctx: Any) -> None:
    """Hermes plugin entry point, called once at startup."""
    global _transport
    cfg = Config.load()
    if not cfg.enabled:
        logger.info("agentmetrics: disabled (plugins.agentmetrics.enabled is false)")
        return
    if not cfg.api_key:
        logger.warning(
            "agentmetrics: no API key; set plugins.agentmetrics.api_key or AGENTMETRICS_API_KEY"
        )
        return

    transport = Transport(cfg)
    transport.start()
    handlers = Collector(cfg, transport).handlers()

    known = _valid_hooks()
    registered = []
    for name, handler in handlers.items():
        # Hermes warns about every hook it does not define, so register only the ones it has.
        if known is not None and name not in known:
            continue
        try:
            ctx.register_hook(name, handler)
            registered.append(name)
        except Exception:
            logger.exception("agentmetrics: could not register hook %s", name)

    _transport = transport
    logger.info(
        "agentmetrics: sending agent %r to %s (%d hooks)",
        cfg.agent_id,
        cfg.endpoint,
        len(registered),
    )
