# Runs: a list of them, and one run with the steps that make it up.

import csv
import io
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.pricing import price_basis, price_status
from app.database import IS_SQLITE, get_db
from app.db_compat import id_param, timestamp_bound
from app.deps import get_current_org_from_jwt
from app.models.organization import Organization

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runs", tags=["runs"])


# ISO time marked as UTC. Raw SQL yields a datetime on PostgreSQL but unmarked text on
# SQLite, and a browser reads an unmarked time as local.
def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text_value = value.replace(" ", "T", 1)
        return (
            text_value
            if ("+" in text_value[10:] or text_value.endswith("Z"))
            else text_value + "+00:00"
        )
    # PostgreSQL hands back the time in the session's zone; always report UTC.
    aware = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return str(aware.isoformat())


# A JSON column as a dict; SQLite hands it back as text from raw SQL.
def _json(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


# Stored timestamps have one-second resolution, so steps that happen within the same second are
# ordered by the collector's own millisecond clock.
_CLIENT_TS = (
    "json_extract(run_metadata, '$.ts')"
    if IS_SQLITE
    else "CASE WHEN run_metadata->>'ts' ~ '^[0-9]{1,15}$' THEN (run_metadata->>'ts')::bigint END"
)

_RUN_COLUMNS = """
    e.trace_id, e.agent_id, e.status, e.duration_ms, e.cost_usd, e.model, e.input_tokens,
    e.output_tokens, e.error_message, e.step_count, e.tool_calls, e.timestamp
"""


# A request time as a bind parameter comparable with events.timestamp.
#
# SQLite keeps naive-UTC "YYYY-MM-DD HH:MM:SS" text, so the string form must match exactly.
def _run_summary(r: Any) -> dict[str, Any]:
    return {
        "trace_id": r["trace_id"],
        "agent_id": r["agent_id"],
        "status": r["status"],
        "duration_ms": r["duration_ms"],
        "cost_usd": float(r["cost_usd"] or 0),
        "price_status": price_status(r["model"]),
        "price_basis": price_basis(r["model"]),
        "model": r["model"],
        "input_tokens": r["input_tokens"],
        "output_tokens": r["output_tokens"],
        "error_message": r["error_message"],
        "step_count": r["step_count"],
        "tool_calls": r["tool_calls"],
        "span_count": int(r["span_count"] or 0),
        "timestamp": _iso(r["timestamp"]),
    }


def _run_filter(
    org: Organization,
    agent_id: str | None,
    status: str | None,
    since: datetime | None,
    until: datetime | None,
) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {"org_id": id_param(org.id)}
    where = "e.org_id = :org_id AND e.kind = 'run'"
    if agent_id:
        where += " AND e.agent_id = :agent_id"
        params["agent_id"] = agent_id
    if status:
        where += " AND e.status = :status"
        params["status"] = status
    if since:
        where += " AND e.timestamp >= :since"
        params["since"] = timestamp_bound(since)
    if until:
        where += " AND e.timestamp <= :until"
        params["until"] = timestamp_bound(until)
    return where, params


# Runs across all agents, newest first. Steps and notes are not runs and are left out.
@router.get("")
def list_runs(
    agent_id: str | None = None,
    status: str | None = Query(default=None, max_length=50),
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    where, params = _run_filter(org, agent_id, status, since, until)
    params.update(limit=limit, offset=offset)
    total = db.execute(text(f"SELECT COUNT(*) FROM events e WHERE {where}"), params).scalar() or 0
    rows = (
        db.execute(
            text(f"""
        SELECT {_RUN_COLUMNS},
               (SELECT COUNT(*) FROM events s
                 WHERE s.org_id = e.org_id AND s.trace_id = e.trace_id
                   AND s.agent_id = e.agent_id AND s.kind = 'span') AS span_count
        FROM events e
        WHERE {where}
        ORDER BY e.timestamp DESC
        LIMIT :limit OFFSET :offset
    """),
            params,
        )
        .mappings()
        .all()
    )
    return {"total": int(total), "runs": [_run_summary(r) for r in rows]}


def _step(row: Any) -> dict[str, Any]:
    meta = _json(row["run_metadata"])
    return {
        "id": str(row["id"]),
        "kind": row["kind"],
        "name": meta.get("event_name"),
        "span_id": row["span_id"],
        "parent_span_id": row["parent_span_id"],
        "timestamp": _iso(row["timestamp"]),
        "status": row["status"],
        "duration_ms": row["duration_ms"],
        "model": row["model"],
        "input_tokens": row["input_tokens"],
        "output_tokens": row["output_tokens"],
        "cost_usd": float(row["cost_usd"] or 0),
        "tool_calls": row["tool_calls"],
        "tool_names": meta.get("tool_names"),
        "error_message": row["error_message"],
        "started_at_ms": meta.get("started_at_ms"),
        "ts": meta.get("ts"),
        "details": {
            k: meta[k]
            for k in (
                "finish_reason",
                "response_model",
                "first_chunk_ms",
                "aux_task",
                "status_code",
                "outcome",
                "child_role",
            )
            if meta.get(k) is not None
        },
    }


_EXPORT_MAX_RUNS = 10_000
_CSV_FIELDS = (
    "timestamp", "agent_id", "trace_id", "status", "model", "duration_ms", "cost_usd",
    "input_tokens", "output_tokens", "step_count", "span_count", "tool_calls", "error_message",
)  # fmt: skip


# Stop a spreadsheet from running a cell as a formula: agent text is not trusted.
def _csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


# Download runs, newest first, as CSV (one row per run) or JSON Lines (a run with its steps), at
# most 10,000; narrow with agent, status or dates for more.
@router.get("/export")
def export_runs(
    format: str = Query(default="jsonl", pattern="^(jsonl|csv)$"),
    agent_id: str | None = None,
    status: str | None = Query(default=None, max_length=50),
    since: datetime | None = None,
    until: datetime | None = None,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    where, params = _run_filter(org, agent_id, status, since, until)
    params["limit"] = _EXPORT_MAX_RUNS
    rows = (
        db.execute(
            text(f"""
        SELECT {_RUN_COLUMNS},
               (SELECT COUNT(*) FROM events s
                 WHERE s.org_id = e.org_id AND s.trace_id = e.trace_id
                   AND s.agent_id = e.agent_id AND s.kind = 'span') AS span_count
        FROM events e WHERE {where} ORDER BY e.timestamp DESC LIMIT :limit
    """),
            params,
        )
        .mappings()
        .all()
    )
    runs = [_run_summary(r) for r in rows]
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")

    if format == "csv":
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for run in runs:
            writer.writerow({k: _csv_cell(run.get(k)) for k in _CSV_FIELDS})
        body: Iterator[str] = iter([buffer.getvalue()])
        media = "text/csv"
    else:
        # Built now, not while streaming: the database session closes when this handler returns.
        body = iter(list(_jsonl_with_steps(db, org, runs)))
        media = "application/x-ndjson"

    return StreamingResponse(
        body,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="agentmetrics-runs-{stamp}.{format}"'
        },
    )


def _jsonl_with_steps(db: Session, org: Organization, runs: list[dict[str, Any]]) -> Iterator[str]:
    org_id = id_param(org.id)
    for start in range(0, len(runs), 200):
        chunk = runs[start : start + 200]
        marks = ", ".join(f":t{i}" for i in range(len(chunk)))
        binds: dict[str, Any] = {"org_id": org_id} | {
            f"t{i}": r["trace_id"] for i, r in enumerate(chunk)
        }
        steps: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in (
            db.execute(
                text(f"""
            SELECT id, kind, trace_id, agent_id, span_id, parent_span_id, timestamp, status,
                   duration_ms, model, input_tokens, output_tokens, cost_usd, tool_calls,
                   error_message, run_metadata
            FROM events
            WHERE org_id = :org_id AND kind != 'run' AND trace_id IN ({marks})
            ORDER BY timestamp, {_CLIENT_TS}
        """),
                binds,
            )
            .mappings()
            .all()
        ):
            steps.setdefault((row["agent_id"], row["trace_id"]), []).append(_step(row))
        for run in chunk:
            yield (
                json.dumps({**run, "steps": steps.get((run["agent_id"], run["trace_id"]), [])})
                + "\n"
            )


# Full detail for a single run by trace_id.
@router.get("/{trace_id}")
def get_run(
    trace_id: str,
    agent_id: str | None = None,
    org: Organization = Depends(get_current_org_from_jwt),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    org_id = id_param(org.id)

    row = (
        db.execute(
            text("""
        SELECT
            id, trace_id, agent_id, status, duration_ms,
            cost_usd, model, input_tokens, output_tokens,
            error_message, step_count, tool_calls,
            environment, version, timestamp,
            run_metadata,
            loop_count, cache_read_tokens, cache_write_tokens,
            llm_calls, subagents_spawned, subagent_errors,
            compactions, resets, images_count, tool_errors, total_tokens, kind
        FROM events
        WHERE org_id = :org_id AND trace_id = :trace_id
          AND (CAST(:agent_id AS VARCHAR) IS NULL OR agent_id = :agent_id)
        ORDER BY CASE WHEN kind = 'run' THEN 0 ELSE 1 END, timestamp DESC
        LIMIT 1
    """),
            {"org_id": org_id, "trace_id": trace_id, "agent_id": agent_id},
        )
        .mappings()
        .fetchone()
    )

    if not row:
        raise HTTPException(status_code=404, detail=f"Run '{trace_id}' not found")

    r = dict(row)

    metadata = r.get("run_metadata") or {}
    if isinstance(metadata, str):
        # SQLite returns JSON columns as text from raw SQL.
        try:
            metadata = json.loads(metadata)
        except ValueError:
            metadata = {}
    if not isinstance(metadata, dict):
        metadata = {}
    parent_trace_id = metadata.get("parent_trace_id")
    llm_calls_meta = metadata.get("llm_calls") or r.get("llm_calls")

    _promoted = {
        "parent_trace_id",
        "cache_read_tokens",
        "cache_write_tokens",
        "llm_calls",
        "subagents_spawned",
        "compactions",
        "resets",
        "images_count",
        "tool_errors",
        "subagent_errors",
        "platform",
        "tool_names",
        "redaction_policy_version",
        "session_id",
        "run_id",
        "event_id",
        "event_name",
        "ts",
        "estimated_cost_usd",
    }

    result = {
        "id": str(r["id"]),
        "trace_id": r["trace_id"],
        "agent_id": r["agent_id"],
        "status": r["status"],
        "duration_ms": r["duration_ms"],
        "cost_usd": float(r["cost_usd"] or 0),
        "price_status": price_status(r["model"]),
        "price_basis": price_basis(r["model"]),
        "model": r["model"],
        "input_tokens": r["input_tokens"],
        "output_tokens": r["output_tokens"],
        "error_message": r["error_message"],
        "step_count": r["step_count"],
        "tool_calls": r["tool_calls"],
        "environment": r["environment"],
        "version": r["version"],
        "timestamp": _iso(r["timestamp"]),
        "loop_count": r.get("loop_count"),
        "cache_read_tokens": r.get("cache_read_tokens") or metadata.get("cache_read_tokens"),
        "cache_write_tokens": r.get("cache_write_tokens") or metadata.get("cache_write_tokens"),
        "total_tokens": r.get("total_tokens") or metadata.get("total_tokens"),
        "llm_calls": r.get("llm_calls") or llm_calls_meta,
        "subagents_spawned": r.get("subagents_spawned") or metadata.get("subagents_spawned"),
        "subagent_errors": r.get("subagent_errors") or metadata.get("subagent_errors"),
        "compactions": r.get("compactions") or metadata.get("compactions"),
        "resets": r.get("resets") or metadata.get("resets"),
        "images_count": r.get("images_count") or metadata.get("images_count"),
        "tool_errors": r.get("tool_errors") or metadata.get("tool_errors"),
        "parent_trace_id": parent_trace_id,
        "platform": metadata.get("platform"),
        "tool_names": metadata.get("tool_names"),
        "redaction_policy_version": metadata.get("redaction_policy_version"),
        "session_id": metadata.get("session_id"),
        "run_id": metadata.get("run_id"),
        "event_name": metadata.get("event_name"),
        "estimated_cost_usd": float(metadata["estimated_cost_usd"])
        if metadata.get("estimated_cost_usd") is not None
        else None,
        "metadata": {k: v for k, v in metadata.items() if k not in _promoted},
        "kind": r["kind"],
    }
    steps = (
        db.execute(
            text(f"""
        SELECT id, kind, span_id, parent_span_id, timestamp, status, duration_ms, model,
               input_tokens, output_tokens, cost_usd, tool_calls, error_message, run_metadata
        FROM events
        WHERE org_id = :org_id AND trace_id = :trace_id AND agent_id = :agent_id
          AND kind IN ('span', 'note')
        ORDER BY timestamp ASC, {_CLIENT_TS} ASC, id ASC
        LIMIT 500
    """),
            {"org_id": org_id, "trace_id": trace_id, "agent_id": r["agent_id"]},
        )
        .mappings()
        .all()
    )
    result["steps"] = [_step(row) for row in steps]
    return result
