from __future__ import annotations

import logging
import os
import pathlib
import sys
import time
import zlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.core.body_limit import BodySizeLimitMiddleware
from app.dashboard import mount_dashboard
from app.routers import (
    activity,
    agents,
    alerts,
    audit,
    audit_log,
    auth,
    channels,
    events,
    fleet,
    infra,
    keys,
    monitoring,
    otlp,
    recommendations,
    runs,
    slo,
    stats,
)
from app.worker import start_worker, stop_worker

logger = logging.getLogger("agentmetrics")


# 10 MB
_MAX_DECOMPRESSED_BYTES = 10 * 1024 * 1024


# Inflates gzip while never holding more than limit + 1 bytes of output, so a small body that
# expands enormously (a decompression bomb) is refused instead of filling memory. Returns None
# when the output would pass the limit.
def _gunzip_bounded(raw: bytes, limit: int) -> bytes | None:
    out = bytearray()
    while raw:
        inflater = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16)
        out += inflater.decompress(raw, limit + 1 - len(out))
        if len(out) > limit:
            return None
        if not inflater.eof:
            raise EOFError("truncated gzip body")
        raw = inflater.unused_data
    return bytes(out)


class GzipRequestMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if headers.get("content-encoding", "").lower() == "gzip":
                chunks: list[bytes] = []
                more = True
                while more:
                    msg = await receive()
                    chunks.append(msg.get("body", b""))
                    more = msg.get("more_body", False)
                raw = b"".join(chunks)

                try:
                    decompressed = _gunzip_bounded(raw, _MAX_DECOMPRESSED_BYTES)
                except (zlib.error, EOFError):
                    from starlette.responses import Response as _Resp

                    err = _Resp("Invalid gzip body", status_code=400, media_type="text/plain")
                    await err(scope, receive, send)
                    return
                if decompressed is None:
                    from starlette.responses import Response as _Resp

                    err = _Resp(
                        "Decompressed body exceeds 10MB limit",
                        status_code=413,
                        media_type="text/plain",
                    )
                    await err(scope, receive, send)
                    return
                raw = decompressed

                new_headers = [
                    (k, v) for k, v in scope["headers"] if k.lower() != b"content-encoding"
                ]
                scope = {**scope, "headers": new_headers}

                async def new_receive() -> dict[str, Any]:
                    return {"type": "http.request", "body": raw, "more_body": False}

                await self.app(scope, new_receive, send)
                return

        await self.app(scope, receive, send)


# Attach a StreamHandler to the root logger.
# Must be called inside the startup event, after uvicorn has run its own
# logging.config.dictConfig - otherwise basicConfig is a no-op.
def _configure_logging() -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = [handler]
    # we log requests ourselves
    logging.getLogger("uvicorn.access").propagate = False
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    # httpx logs the full URL of every request at INFO. Slack and Discord webhook URLs and
    # Telegram bot tokens are secrets that live in the URL, so keep that out of the logs.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# create_all() never alters existing tables. Add the kind and span columns that migration
# 020 adds on PostgreSQL, and classify the rows already stored.
def _ensure_sqlite_event_kinds() -> None:
    from sqlalchemy import text

    from app.core.event_kinds import sql_case_for_backfill
    from app.database import engine

    try:
        with engine.begin() as conn:
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(events)"))}
            if "kind" not in cols:
                conn.execute(
                    text("ALTER TABLE events ADD COLUMN kind VARCHAR(8) NOT NULL DEFAULT 'run'")
                )
                name = "json_extract(run_metadata, '$.event_name')"
                conn.execute(text(f"UPDATE events SET kind = {sql_case_for_backfill(name)}"))
                logger.info("[startup] Classified existing events as runs, steps and notes")
            if "span_id" not in cols:
                conn.execute(text("ALTER TABLE events ADD COLUMN span_id VARCHAR(64)"))
            if "parent_span_id" not in cols:
                conn.execute(text("ALTER TABLE events ADD COLUMN parent_span_id VARCHAR(64)"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_events_org_kind_ts ON events (org_id, kind, timestamp)"
                )
            )
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_events_org_trace ON events (org_id, trace_id)")
            )
    except Exception:
        logger.exception("[startup] Could not upgrade the events table for event kinds")
        raise


# create_all() never alters existing tables, so older SQLite DBs lack the event_id
# column and unique indexes that migration 017 adds on PostgreSQL. Mirror that migration.
def _ensure_sqlite_event_idempotency_schema() -> None:
    from sqlalchemy import text

    from app.database import engine

    try:
        with engine.begin() as conn:
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(events)"))}
            if "event_id" not in cols:
                conn.execute(text("ALTER TABLE events ADD COLUMN event_id VARCHAR(64)"))
            conn.execute(
                text("""
                UPDATE events SET event_id = substr(json_extract(run_metadata, '$.event_id'), 1, 64)
                WHERE event_id IS NULL AND json_extract(run_metadata, '$.event_id') IS NOT NULL
            """)
            )
            for partition, condition in (
                ("org_id, event_id", "event_id IS NOT NULL"),
                ("org_id, trace_id, agent_id", "event_id IS NULL"),
            ):
                conn.execute(
                    text(f"""
                    DELETE FROM events WHERE id IN (
                        SELECT id FROM (
                            SELECT id, ROW_NUMBER() OVER (
                                PARTITION BY {partition} ORDER BY timestamp ASC, id ASC
                            ) AS rn
                            FROM events WHERE {condition}
                        ) ranked WHERE rn > 1
                    )
                """)
                )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_events_org_event_id "
                    "ON events (org_id, event_id) WHERE event_id IS NOT NULL"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_events_org_trace_agent_noid "
                    "ON events (org_id, trace_id, agent_id) WHERE event_id IS NULL"
                )
            )
    except Exception as exc:
        logger.warning("[startup] Could not ensure event idempotency schema: %s", exc)


# The MCP server, served at /mcp so an agent needs only the address and a read-only access key.
# Set AGENTMETRICS_MCP=off to turn it off.
def _load_mcp() -> Any:
    if os.environ.get("AGENTMETRICS_MCP", "on").strip().lower() in ("0", "off", "false", "no"):
        return None
    try:
        from app.mcp_server.config import ConfigError, load_for_http
        from app.mcp_server.http import McpHttp
    except ImportError as exc:
        # An older install whose dependencies were not refreshed. Everything else still works.
        logger.warning("[startup] MCP is off: %s", exc)
        return None
    try:
        return McpHttp(
            load_for_http(), base_url=os.environ.get("AGENTMETRICS_MCP_UPSTREAM") or None
        )
    except ConfigError as exc:
        logger.warning("[startup] MCP is off: %s", exc)
        return None


_mcp_http = _load_mcp()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    _configure_logging()
    logger.info("[startup] ENVIRONMENT=%s", settings.ENVIRONMENT)

    if getattr(settings, "bind_host", "127.0.0.1") == "0.0.0.0":
        logger.warning(
            "AgentMetrics API is bound to 0.0.0.0. Ensure this port is not publicly "
            "accessible. For internet-facing deployments, add authentication."
        )
    from app.database import IS_SQLITE, Base, engine

    if IS_SQLITE:
        import app.models.event
        import app.models.metrics
        import app.models.organization  # noqa: F401 — the import registers the table on Base.metadata for create_all

        Base.metadata.create_all(bind=engine)
        _ensure_sqlite_event_kinds()
        _ensure_sqlite_event_idempotency_schema()
        from app.db_compat import strip_dashes_from_legacy_sqlite_ids

        with engine.begin() as conn:
            fixed = strip_dashes_from_legacy_sqlite_ids(conn)
        if fixed:
            logger.info("[startup] Normalized %d ids written by an older version", fixed)
        logger.info("[startup] SQLite schema ready")
    else:
        try:
            alembic_cfg = Config("alembic.ini")
            command.upgrade(alembic_cfg, "head")
        except Exception:
            # Starting on a half-migrated schema corrupts data silently; stop instead.
            logger.exception("[startup] Database migration failed - refusing to start")
            raise

    try:
        from app.database import SessionLocal
        from app.services.aggregation_service import backfill_missing_hours

        db = SessionLocal()
        backfill_missing_hours(db)
        db.close()
    except Exception as e:
        logger.warning("[startup] Backfill warning (non-fatal): %s", e)

    _provision_default_org()
    try:
        from app.database import SessionLocal
        from app.services.notification_service import migrate_legacy_slack

        with SessionLocal() as migrate_db:
            migrate_legacy_slack(migrate_db)
    except Exception:
        logger.exception("[startup] Could not migrate the saved Slack webhook (non-fatal)")
    try:
        from app.services.price_refresh import start as start_prices

        start_prices()
    except Exception:
        logger.exception("[startup] Could not start the model price refresh (non-fatal)")
    start_worker()

    async with AsyncExitStack() as stack:
        if _mcp_http is not None:
            await stack.enter_async_context(_mcp_http.lifespan())
            logger.info("[startup] MCP is served at /mcp")
        yield

    stop_worker()


_IS_DEV = settings.ENVIRONMENT == "development"

# JSON endpoints never render anything. The bundled dashboard needs its own scripts and styles,
# inline styles (React/recharts set them at runtime). Fonts are served from the bundle.
_API_CSP = "default-src 'none'; frame-ancestors 'none'"
_DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; img-src 'self' data: blob:; "
    "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)

# The interactive docs and the OpenAPI schema describe every route, so they are development-only.
app = FastAPI(
    title="AgentMetrics API",
    description="Real-time cost visibility & optimization for AI agents.",
    version="1.0.0",
    docs_url="/docs" if _IS_DEV else None,
    redoc_url="/redoc" if _IS_DEV else None,
    openapi_url="/openapi.json" if _IS_DEV else None,
    lifespan=lifespan,
)

allowed_origins = [settings.FRONTEND_URL]
if _IS_DEV:
    allowed_origins += ["http://localhost:5173", "http://localhost:3099", "http://localhost:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GzipRequestMiddleware)
app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.MAX_REQUEST_BYTES)


# Create the default organization and API key on first run.
def _provision_default_org() -> None:
    import hashlib
    import secrets

    try:
        from app.database import SessionLocal
        from app.models.organization import Organization

        db = SessionLocal()
        try:
            existing = db.query(Organization).first()
            if existing:
                # Already provisioned — check if key hash is missing (upgrade path)
                if existing.sdk_key_hash is None:
                    raw_key = "am_" + secrets.token_urlsafe(32)
                    existing.sdk_key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
                    db.commit()
                    _print_key_banner(raw_key)
                return

            raw_key = "am_" + secrets.token_urlsafe(32)
            key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
            org = Organization(
                email="admin@localhost",
                company_name="My Agents",
                sdk_key_hash=key_hash,
            )
            db.add(org)
            db.commit()
            _print_key_banner(raw_key)
            logger.info("[startup] Default organization provisioned")
        finally:
            db.close()
    except Exception as e:
        logger.warning("[startup] First-run provisioning failed (non-fatal): %s", e)


def _print_key_banner(raw_key: str) -> None:
    import pathlib

    sep = "=" * 60
    key_file: pathlib.Path | None = None
    try:
        # AGENTMETRICS_KEY_FILE overrides the location; set it to an empty string to skip
        # writing the file (tests do this so they never touch the real key).
        override = os.environ.get("AGENTMETRICS_KEY_FILE")
        if override == "":
            raise OSError("key file disabled")
        key_file = (
            pathlib.Path(override)
            if override
            else pathlib.Path.home() / ".config" / "agentmetrics" / "initial_api_key"
        )
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(raw_key + "\n")
        try:
            key_file.chmod(0o600)
        except OSError:
            # best-effort; write succeeded, permissions may vary on some systems
            pass
    except OSError:
        key_file = None

    print(f"\n{sep}", file=sys.stderr, flush=True)
    print("  AgentMetrics is ready", file=sys.stderr, flush=True)
    # A pip install serves the bundled dashboard on the API port; only Docker and the dev
    # server run it separately on FRONTEND_URL.
    dashboard_url = settings.API_URL if _static_dir.is_dir() else settings.FRONTEND_URL
    print(f"  Dashboard : {dashboard_url}", file=sys.stderr, flush=True)
    if _IS_DEV:
        print(f"  API docs  : {settings.API_URL}/docs", file=sys.stderr, flush=True)
    print("", file=sys.stderr, flush=True)
    print(f"  API Key   : {raw_key}", file=sys.stderr, flush=True)
    if key_file:
        print(f"  Key saved : {key_file}", file=sys.stderr, flush=True)
    else:
        print("  ^ Save this key — it is shown only once.", file=sys.stderr, flush=True)
    print(f"{sep}\n", file=sys.stderr, flush=True)


@app.middleware("http")
async def access_log(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    start = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    logger.info("%s %s %d %.0fms", request.method, request.url.path, response.status_code, ms)
    return response


@app.middleware("http")
async def security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    # The Swagger/ReDoc pages (development only) load scripts from a CDN, so they get no CSP.
    if not (_IS_DEV and request.url.path in ("/docs", "/redoc")):
        api_route = request.url.path.startswith(("/v1/", "/mcp")) or request.url.path == "/health"
        response.headers["Content-Security-Policy"] = _API_CSP if api_route else _DASHBOARD_CSP
    # Browsers ignore HSTS sent over plain HTTP, so only send it when TLS reached us (directly
    # or through a proxy that says so).
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


app.include_router(auth.router, prefix="/v1")
app.include_router(keys.router, prefix="/v1")
app.include_router(events.router, prefix="/v1")
app.include_router(otlp.router, prefix="/v1")
app.include_router(agents.router, prefix="/v1")
app.include_router(recommendations.router, prefix="/v1")
app.include_router(alerts.router, prefix="/v1")
app.include_router(activity.router, prefix="/v1")
app.include_router(stats.router, prefix="/v1")
app.include_router(fleet.router, prefix="/v1")
app.include_router(runs.router, prefix="/v1")
app.include_router(slo.router, prefix="/v1")
app.include_router(audit.router, prefix="/v1")
app.include_router(audit_log.router, prefix="/v1")
app.include_router(channels.router, prefix="/v1")
app.include_router(monitoring.router, prefix="/v1")
app.include_router(infra.router, prefix="/v1")


if _mcp_http is not None:
    for _path in ("/mcp", "/mcp/"):
        app.add_route(
            _path,
            _mcp_http.app,
            methods=["GET", "POST", "DELETE", "OPTIONS"],
            include_in_schema=False,
        )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# Serve the pre-built dashboard when it is bundled inside the pip package: build it with
# VITE_API_URL="" and copy dist/ to api/app/static/. The /v1/* routes above take precedence.
_static_dir = pathlib.Path(__file__).parent / "static"
if _static_dir.is_dir():
    mount_dashboard(app, _static_dir)
else:

    @app.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/health")
