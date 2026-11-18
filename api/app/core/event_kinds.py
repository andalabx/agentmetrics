"""What an ingested event *is*: a run, a step inside a run, or a note.

Collectors report lifecycle hooks, LLM calls, tool calls and whole-run summaries through the
same endpoint. Counting every one of them as a run inflated run counts and tripled cost, so each
event gets a kind and only runs are counted:

  run   one finished run of an agent (carries the totals: duration, tokens, cost, steps)
  span  a step inside a run (an LLM call, a tool call, a subagent); shown in the trace view
  note  something that is not part of a run (a session starting, a gateway reconnecting, an
        audit record); shown on the timeline but never counted

A collector may send `kind` itself. Otherwise it is inferred from the event name, and an event
with no name or an unknown name is a run, which is what every SDK that predates this did.
"""

from typing import Literal

EventKind = Literal["run", "span", "note"]

_RUN_NAMES = frozenset({"agent_end", "run_end"})
_SPAN_NAMES = frozenset(
    {
        "llm_start",
        "llm_end",
        "llm_input",
        "llm_output",
        "api_error",
        "tool_start",
        "tool_end",
        "subagent_start",
        "subagent_spawn",
        "subagent_end",
    }
)
_NOTE_NAMES = frozenset(
    {
        "session_start",
        "session_metrics",
        "session_search",
        "plugin_test",
        "skill_load",
        "memory_write",
        "cron_start",
        "cron_end",
        "gateway_start",
        "gateway_stop",
        "gateway_connect",
        "gateway_disconnect",
        "gateway_reconnect",
        "compaction",
        "reset",
        "retry",
        "timeout",
        "cancel",
        "failure",
    }
)


def classify(event_name: str | None, explicit: str | None = None) -> EventKind:
    """The kind of an event. An explicit kind from the collector wins."""
    if explicit in ("run", "span", "note"):
        return explicit  # type: ignore[return-value]  # narrowed by the membership test above
    if not event_name:
        return "run"
    if event_name in _RUN_NAMES:
        return "run"
    if event_name in _SPAN_NAMES:
        return "span"
    if event_name in _NOTE_NAMES or event_name.startswith("audit_"):
        return "note"
    return "run"


def sql_case_for_backfill(name_expr: str) -> str:
    """A SQL CASE expression giving the kind for rows written before kinds existed.

    `name_expr` is the dialect's expression for the event name. Used by the SQLite upgrade at
    startup and by the PostgreSQL migration, so both classify old rows the same way.
    """
    spans = ", ".join(f"'{n}'" for n in sorted(_SPAN_NAMES))
    notes = ", ".join(f"'{n}'" for n in sorted(_NOTE_NAMES))
    return (
        f"CASE WHEN {name_expr} IS NULL THEN 'run' "
        f"WHEN {name_expr} IN ({spans}) THEN 'span' "
        f"WHEN {name_expr} IN ({notes}) OR {name_expr} LIKE 'audit\\_%' ESCAPE '\\' THEN 'note' "
        "ELSE 'run' END"
    )
