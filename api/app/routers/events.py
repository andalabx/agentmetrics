from __future__ import annotations

import datetime
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Response, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.activity_store import store
from app.core.event_kinds import classify
from app.core.rate_limit import check_rate_limit
from app.database import IS_SQLITE, get_db
from app.deps import get_current_org_from_api_key
from app.models.event import Event
from app.models.organization import Organization
from app.schemas.event import BatchEventCreate, BatchEventResponse, EventCreate, EventResponse

router = APIRouter(prefix="/events", tags=["events"])

_logger = logging.getLogger("agentmetrics")


# The time a run happened, for prices that change by hour or date. A client clock that is wildly
# off must not pick the wrong rate, so only a time within a day of now is believed.
def _event_time(ts_ms: int | None) -> datetime.datetime:
    now = datetime.datetime.now(datetime.UTC)
    if ts_ms:
        try:
            given = datetime.datetime.fromtimestamp(ts_ms / 1000, datetime.UTC)
        except (OverflowError, OSError, ValueError):
            return now
        if abs(given - now) <= datetime.timedelta(days=1):
            return given
    return now


def _build_event(org_id: uuid.UUID, body: EventCreate) -> Event:
    cost = body.cost_usd
    if body.model and body.input_tokens is not None and body.output_tokens is not None:
        from app.core.pricing import calculate_cost, get_price
        from app.services.price_refresh import note_unknown

        # An unknown model asks for fresh prices in the background; ingest never waits.
        if get_price(body.model) is None:
            note_unknown(body.model)
        server_cost = calculate_cost(
            body.model,
            body.input_tokens,
            body.output_tokens,
            body.cache_read_tokens or 0,
            body.cache_write_tokens or 0,
            at=_event_time(body.ts),
        )
        cost = server_cost if server_cost else body.cost_usd

    # Only fields that have no dedicated column go into run_metadata.
    # Fields promoted to columns in migration 012 are excluded to avoid storing them twice.
    extra = {
        k: v
        for k, v in {
            "model_provider": body.model_provider,
            "tool_names": body.tool_names,
            "parent_trace_id": body.parent_trace_id,
            "event_id": body.event_id,
            "platform": body.platform,
            "event_name": body.event_name,
            "session_id": body.session_id,
            "run_id": body.run_id,
            "ts": body.ts,
            "redaction_policy_version": body.redaction_policy_version,
            "estimated_cost_usd": body.estimated_cost_usd,
            "sdk_version": body.sdk_version,
        }.items()
        if v is not None
    }
    metadata = {**(body.metadata or {}), **extra}

    return Event(
        org_id=org_id,
        trace_id=body.trace_id,
        event_id=body.event_id,
        agent_id=body.agent_id,
        status=body.status,
        duration_ms=body.duration_ms,
        cost_usd=cost,
        model=body.model,
        input_tokens=body.input_tokens,
        output_tokens=body.output_tokens,
        error_message=body.error,
        step_count=body.step_count,
        tool_calls=body.tool_calls,
        environment=body.environment,
        version=body.version,
        run_metadata=metadata or None,
        cache_read_tokens=body.cache_read_tokens,
        cache_write_tokens=body.cache_write_tokens,
        total_tokens=body.total_tokens,
        tool_errors=body.tool_errors,
        llm_calls=body.llm_calls,
        images_count=body.images_count,
        subagents_spawned=body.subagents_spawned,
        subagent_errors=body.subagent_errors,
        compactions=body.compactions,
        resets=body.resets,
        loop_count=body.loop_count,
        host_id=body.host_id,
        workflow_id=body.workflow_id,
        skill_name=body.skill_name,
        toolset=body.toolset,
        secrets_blocked_count=body.secrets_blocked_count,
        pii_detected_count=body.pii_detected_count,
        kind=classify(body.event_name, body.kind),
        span_id=body.span_id,
        parent_span_id=body.parent_span_id,
    )


# Show an ingested run in the live Activity feed.
#
# OpenClaw posts its own activity events, so its runs are skipped to avoid duplicates.
def _publish_activity(org_id: str, item: EventCreate) -> None:
    if item.platform == "openclaw" or classify(item.event_name, item.kind) != "run":
        return
    store.publish(
        org_id,
        {
            "org_id": org_id,
            "type": "run_end",
            "agent_id": item.agent_id,
            "session_key": item.session_id,
            "run_id": item.run_id,
            "ts": item.ts or int(time.time() * 1000),
            "data": {
                "trace_id": item.trace_id,
                "status": item.status,
                "cost_usd": item.cost_usd,
                "duration_ms": item.duration_ms,
                "model": item.model,
                "error": item.error,
            },
        },
    )


def _run_realtime_alerts(org_id: str) -> None:
    from app.database import SessionLocal
    from app.services.alert_service import evaluate_alerts_for_org

    db = SessionLocal()
    try:
        evaluate_alerts_for_org(org_id, db)
    finally:
        db.close()


_ALLOWED_COUNTER_COLS = frozenset(
    {
        "wal_recovered_count",
        "access_denied_count",
        "dlq_alert_count",
        "duplicate_count",
    }
)


def _increment_pipeline_counter(
    org_id: str, agent_id: str, counter_col: str, amount: int = 1
) -> None:
    if counter_col not in _ALLOWED_COUNTER_COLS:
        _logger.error(
            "[events] _increment_pipeline_counter: rejected unknown column %r", counter_col
        )
        return
    from datetime import UTC, datetime

    from sqlalchemy import text

    from app.database import SessionLocal

    db = SessionLocal()
    try:
        if IS_SQLITE:
            # Same storage conventions as the SQLite hourly aggregation: dashless-hex org id
            # and an ISO-8601 UTC hour string, so both writers hit the same row.
            db.execute(
                text(f"""
                INSERT INTO metrics_hourly (id, org_id, agent_id, hour, {counter_col})
                VALUES (:id, :org_id, :agent_id, :hour, :amount)
                ON CONFLICT (org_id, agent_id, hour)
                DO UPDATE SET {counter_col} = COALESCE({counter_col}, 0) + :amount
            """),
                {
                    "id": uuid.uuid4().hex,
                    "org_id": uuid.UUID(org_id).hex,
                    "agent_id": agent_id,
                    "hour": datetime.now(UTC)
                    .replace(minute=0, second=0, microsecond=0)
                    .isoformat(),
                    "amount": amount,
                },
            )
        else:
            db.execute(
                text(f"""
                INSERT INTO metrics_hourly (id, org_id, agent_id, hour, {counter_col})
                VALUES (gen_random_uuid(), :org_id, :agent_id, date_trunc('hour', now()), :amount)
                ON CONFLICT (org_id, agent_id, hour)
                DO UPDATE SET {counter_col} = COALESCE(metrics_hourly.{counter_col}, 0) + :amount
            """),
                {"org_id": org_id, "agent_id": agent_id, "amount": amount},
            )
        db.commit()
    except Exception as exc:
        _logger.warning("[events] _increment_pipeline_counter failed for %s: %s", counter_col, exc)
        db.rollback()
    finally:
        db.close()


def _track_audit_event(
    org_id: str, agent_id: str, event_name: str | None, metadata: dict[str, Any] | None
) -> None:
    if not event_name or not event_name.startswith("audit_"):
        return
    if event_name == "audit_wal_recovery":
        amount = 1
        if metadata:
            try:
                amount = int(metadata.get("recovered_count", 1)) or 1
            except (TypeError, ValueError):
                amount = 1
        _increment_pipeline_counter(org_id, agent_id, "wal_recovered_count", amount)
    elif event_name == "audit_access_denied":
        _increment_pipeline_counter(org_id, agent_id, "access_denied_count", 1)
    elif event_name == "audit_dlq_alert":
        _increment_pipeline_counter(org_id, agent_id, "dlq_alert_count", 1)


# Idempotency lookup: event_id when the client sent one, else (trace_id, agent_id).
def _find_existing_event(db: Session, org_id: uuid.UUID, body: EventCreate) -> uuid.UUID | None:
    cond: tuple[ColumnElement[bool], ...]
    if body.event_id:
        cond = (Event.event_id == body.event_id,)
    else:
        cond = (
            Event.event_id.is_(None),
            Event.trace_id == body.trace_id,
            Event.agent_id == body.agent_id,
        )
    return db.execute(
        select(Event.id).where(Event.org_id == org_id, *cond).limit(1)
    ).scalar_one_or_none()


def _dedup_key(body: EventCreate) -> tuple[str, ...]:
    if body.event_id:
        return ("event", body.event_id)
    return ("trace", body.trace_id, body.agent_id)


@router.post("", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
def ingest_event(
    body: EventCreate,
    background_tasks: BackgroundTasks,
    response: Response,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> EventResponse:
    check_rate_limit(str(org.id))

    existing = _find_existing_event(db, org.id, body)
    if existing:
        return EventResponse(status="accepted", event_id=str(existing))

    event = _build_event(org.id, body)
    db.add(event)
    try:
        db.commit()
    except IntegrityError:
        # A concurrent retry inserted the same event first.
        db.rollback()
        existing = _find_existing_event(db, org.id, body)
        if existing:
            return EventResponse(status="accepted", event_id=str(existing))
        raise
    db.refresh(event)

    _publish_activity(str(org.id), body)
    background_tasks.add_task(_run_realtime_alerts, str(org.id))
    if body.event_name and body.event_name.startswith("audit_"):
        background_tasks.add_task(
            _track_audit_event,
            str(org.id),
            body.agent_id,
            body.event_name,
            body.metadata,
        )

    return EventResponse(status="accepted", event_id=str(event.id))


# Accept up to 100 events in a single request. Partial success is allowed.
@router.post("/batch", response_model=BatchEventResponse, status_code=status.HTTP_201_CREATED)
def ingest_events_batch(
    body: BatchEventCreate,
    background_tasks: BackgroundTasks,
    response: Response,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> BatchEventResponse:
    check_rate_limit(str(org.id), cost=len(body.events))

    parsed: list[EventCreate] = []
    rejected = 0
    for raw in body.events:
        try:
            parsed.append(EventCreate.model_validate(raw))
        except ValidationError as exc:
            rejected += 1
            # Log field names only; the payload may contain user content.
            _logger.warning(
                "[batch] Event rejected by validation: %s",
                "; ".join(
                    ".".join(str(p) for p in e["loc"]) + f" ({e['type']})" for e in exc.errors()[:5]
                ),
            )

    accepted, refused = store_events(db, org, parsed, background_tasks)
    return BatchEventResponse(status="accepted", accepted=accepted, rejected=rejected + refused)


# Store validated events, skipping ones already stored. Shared by the batch endpoint and the
# OTLP endpoint. Returns how many were accepted (including repeats) and how many failed to store.
def store_events(
    db: Session,
    org: Organization,
    parsed: list[EventCreate],
    background_tasks: BackgroundTasks,
) -> tuple[int, int]:
    rejected = 0

    # Keys are seeded from the DB, then extended as the batch is processed so duplicates
    # inside one batch are caught too. See _find_existing_event for the key definition.
    seen: set[tuple[str, ...]] = set()
    event_ids = [i.event_id for i in parsed if i.event_id]
    if event_ids:
        for (eid,) in db.execute(
            select(Event.event_id).where(Event.org_id == org.id, Event.event_id.in_(event_ids))
        ).all():
            if eid:
                seen.add(("event", eid))
    trace_ids = [i.trace_id for i in parsed if not i.event_id]
    if trace_ids:
        for tid, aid in db.execute(
            select(Event.trace_id, Event.agent_id).where(
                Event.org_id == org.id, Event.event_id.is_(None), Event.trace_id.in_(trace_ids)
            )
        ).all():
            seen.add(("trace", tid, aid))

    accepted = 0
    stored: list[EventCreate] = []
    for item in parsed:
        key = _dedup_key(item)
        if key in seen:
            accepted += 1
            background_tasks.add_task(
                _increment_pipeline_counter,
                str(org.id),
                item.agent_id,
                "duplicate_count",
                1,
            )
            continue
        if item.event_name and item.event_name.startswith("audit_"):
            background_tasks.add_task(
                _track_audit_event,
                str(org.id),
                item.agent_id,
                item.event_name,
                item.metadata,
            )
        sp = db.begin_nested()
        try:
            event = _build_event(org.id, item)
            db.add(event)
            sp.commit()
            seen.add(key)
            stored.append(item)
            accepted += 1
        except Exception as exc:
            sp.rollback()
            _logger.warning("[batch] Event rejected: %s", exc)
            rejected += 1

    if accepted > 0:
        db.commit()
        for item in stored:
            _publish_activity(str(org.id), item)
        background_tasks.add_task(_run_realtime_alerts, str(org.id))

    return accepted, rejected
