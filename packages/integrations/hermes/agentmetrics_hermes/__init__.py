# AgentMetrics for Hermes Agent.
#
# A Hermes plugin that turns each turn of an agent into a trace: one `agent_end` run with the
# totals, and `chat` / `execute_tool` / `invoke_agent` steps inside it. It uses only the standard
# library, so it works from a plain plugin directory with nothing extra installed:
#
# mkdir -p ~/.hermes/plugins && cp -r agentmetrics_hermes ~/.hermes/plugins/agentmetrics
# # config.yaml
# plugins:
# enabled: [agentmetrics]
# agentmetrics:
#         endpoint: http://localhost:8099
#         api_key: am_...
#         agent_id: my-agent        # optional
#         capture_content: false    # true also sends prompts, answers and tool arguments (scrubbed)
#
# It also installs as a pip package that declares the `hermes_agent.plugins` entry point.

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


# The hooks this plugin declares in plugin.yaml, in the order Hermes fires them.
_HOOKS = (
    "pre_llm_call",
    "post_llm_call",
    "pre_api_request",
    "post_api_request",
    "api_request_error",
    "pre_auxiliary_call",
    "post_auxiliary_call",
    "pre_tool_call",
    "post_tool_call",
    "subagent_start",
    "subagent_stop",
    "on_session_end",
    "agent_loop_stopped",
)


def _ignore(**_kwargs: Any) -> None:
    return None


# Hermes plugin entry point, called once at startup.
def register(ctx: Any) -> None:
    global _transport
    cfg = Config.load()
    handlers: dict[str, Any] = dict.fromkeys(_HOOKS, _ignore)
    transport: Transport | None = None
    if not cfg.enabled:
        logger.info("agentmetrics: disabled (plugins.agentmetrics.enabled is false)")
    elif not cfg.api_key:
        logger.warning(
            "agentmetrics: no API key; set plugins.agentmetrics.api_key or AGENTMETRICS_API_KEY"
        )
    else:
        transport = Transport(cfg)
        transport.start()
        handlers.update(Collector(cfg, transport).handlers())

    # Every declared hook is registered even when unconfigured, so the manifest always matches
    # what register() does; an unconfigured plugin just ignores what it is told.
    registered = []
    for name in _HOOKS:
        try:
            ctx.register_hook(name, handlers[name])
            registered.append(name)
        except Exception:
            logger.exception("agentmetrics: could not register hook %s", name)

    if transport is None:
        return
    _transport = transport
    logger.info(
        "agentmetrics: sending agent %r to %s (%d hooks)",
        cfg.agent_id,
        cfg.endpoint,
        len(registered),
    )
