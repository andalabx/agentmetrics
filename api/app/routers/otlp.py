from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from google.protobuf import json_format
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.rate_limit import check_rate_limit
from app.database import get_db
from app.deps import get_current_org_from_api_key
from app.models.organization import Organization
from app.routers.events import store_events
from app.services import otlp

router = APIRouter(tags=["otlp"])

_logger = logging.getLogger("agentmetrics")
_PROTOBUF = "application/x-protobuf"
_JSON = "application/json"


def _ingest(
    db: Session, org: Organization, request: ExportTraceServiceRequest, tasks: BackgroundTasks
) -> int:
    translated = otlp.translate(request)
    check_rate_limit(str(org.id), cost=max(len(translated.events), 1))
    _, failed = store_events(db, org, translated.events, tasks)
    otlp.refresh_run_totals(db, org.id, translated.trace_ids)
    return translated.rejected + failed


# OpenTelemetry's trace export endpoint, so any OTel-instrumented app can report here. Exporters
# add /v1/traces to the endpoint they are given; authenticate with the x-api-key header.
@router.post("/traces")
async def export_traces(
    request: Request,
    background_tasks: BackgroundTasks,
    org: Organization = Depends(get_current_org_from_api_key),
    db: Session = Depends(get_db),
) -> Response:
    content_type = request.headers.get("content-type", _PROTOBUF).split(";")[0].strip().lower()
    if content_type not in (_PROTOBUF, _JSON):
        raise HTTPException(
            status_code=415, detail="Send application/x-protobuf or application/json"
        )
    body = await request.body()
    try:
        parsed = otlp.decode(body, content_type)
    except otlp.OtlpError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    rejected = await run_in_threadpool(_ingest, db, org, parsed, background_tasks)
    if rejected:
        _logger.warning("[otlp] %d span(s) rejected", rejected)

    reply = ExportTraceServiceResponse()
    if rejected:
        reply.partial_success.rejected_spans = rejected
    if content_type == _JSON:
        return Response(json_format.MessageToJson(reply), media_type=_JSON)
    return Response(reply.SerializeToString(), media_type=_PROTOBUF)
