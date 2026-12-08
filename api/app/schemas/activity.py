from typing import Any

from pydantic import BaseModel


# An in-run event from the plugin, kept in memory and streamed to dashboard subscribers (SSE).
# `type` is one of run_start, run_end, llm_start, llm_end, tool_start, tool_end, subagent_start,
# subagent_end, gateway_start, gateway_stop, compaction or reset.
class ActivityEvent(BaseModel):
    type: str
    agent_id: str
    session_key: str | None = None
    run_id: str | None = None
    # unix epoch ms
    ts: int
    data: dict[str, Any] | None = None
