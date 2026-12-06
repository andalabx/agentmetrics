# "Is this agent still alive?" Settings, status and the once-a-minute check.
#
# An agent is silent when nothing has been heard from it for longer than its limit. Anything
# counts as hearing from it: a run arriving or a heartbeat. The alert is opt-in per agent.

import itertools
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.event import Event
from app.models.monitoring import AgentMonitoring
from app.services import notifiers
from app.services.notification_service import dispatch_message

logger = logging.getLogger(__name__)

MIN_THRESHOLD_MINUTES = 5
MAX_THRESHOLD_MINUTES = 7 * 24 * 60
DEFAULT_THRESHOLD_MINUTES = 60

# Learned limits need history to be meaningful.
_LEARN_DAYS = 14
_LEARN_MIN_RUNS = 20
_LEARN_MULTIPLIER = 3
_LEARN_FLOOR_MINUTES = 15


def _aware(value: datetime) -> datetime:
    # SQLite hands timestamps back without a zone; everything here is UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _aware_or_none(value: datetime | None) -> datetime | None:
    return None if value is None else _aware(value)


# The limit learned from the agent's own rhythm: three times its 95th-percentile gap between
# runs, never under 15 minutes. None until it has enough runs to learn from.
def learned_threshold_minutes(timestamps: list[datetime]) -> int | None:
    ordered = sorted(_aware(t) for t in timestamps)
    if len(ordered) < _LEARN_MIN_RUNS:
        return None
    gaps = sorted((b - a).total_seconds() / 60 for a, b in itertools.pairwise(ordered))
    p95 = gaps[min(len(gaps) - 1, int(len(gaps) * 0.95))]
    return int(min(MAX_THRESHOLD_MINUTES, max(_LEARN_FLOOR_MINUTES, p95 * _LEARN_MULTIPLIER)))


# The status of one agent at `now`: "ok", "silent", "stopped" (it said it shut down cleanly),
# or "learning" (learned mode without enough history yet, so nothing can be judged).
def compute_status(
    *,
    now: datetime,
    last_activity: datetime | None,
    heartbeat_state: str | None,
    heartbeat_at: datetime | None,
    limit_minutes: int | None,
) -> str:
    last_activity = _aware_or_none(last_activity)
    heartbeat_at = _aware_or_none(heartbeat_at)
    # A clean stop only counts while nothing newer has been heard.
    if (
        heartbeat_state == "stopped"
        and heartbeat_at
        and (last_activity is None or last_activity <= heartbeat_at)
    ):
        return "stopped"
    if limit_minutes is None:
        return "learning"
    if last_activity is None:
        return "ok"
    return "silent" if now - last_activity > timedelta(minutes=limit_minutes) else "ok"


def _run_timestamps(db: Session, org_id: uuid.UUID, agent_id: str, now: datetime) -> list[datetime]:
    since = now - timedelta(days=_LEARN_DAYS)
    rows = db.scalars(
        select(Event.timestamp)
        .where(Event.org_id == org_id, Event.agent_id == agent_id, Event.timestamp >= since)
        .order_by(Event.timestamp)
        .limit(5000)
    ).all()
    return [t for t in rows if t is not None]


def _last_event(db: Session, org_id: uuid.UUID, agent_id: str) -> datetime | None:
    return _aware_or_none(
        db.scalar(
            select(func.max(Event.timestamp)).where(
                Event.org_id == org_id, Event.agent_id == agent_id
            )
        )
    )


def get_or_create(db: Session, org_id: uuid.UUID, agent_id: str) -> AgentMonitoring:
    row = db.scalar(
        select(AgentMonitoring).where(
            AgentMonitoring.org_id == org_id, AgentMonitoring.agent_id == agent_id
        )
    )
    if row is None:
        row = AgentMonitoring(
            org_id=org_id,
            agent_id=agent_id,
            enabled=False,
            mode="fixed",
            threshold_minutes=DEFAULT_THRESHOLD_MINUTES,
            status="ok",
        )
        db.add(row)
        db.flush()
    return row


# Record a heartbeat. "running" means alive now; "stopped" means a clean shutdown, which is
# not an outage and so never alerts.
def record_heartbeat(db: Session, org_id: uuid.UUID, agent_id: str, state: str) -> AgentMonitoring:
    row = get_or_create(db, org_id, agent_id)
    row.heartbeat_state = state
    row.last_heartbeat_at = datetime.now(UTC)
    return row


# The row as the API returns it, with the live status and the limit actually in force.
def describe(
    db: Session, org_id: uuid.UUID, agent_id: str, now: datetime | None = None
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    row = db.scalar(
        select(AgentMonitoring).where(
            AgentMonitoring.org_id == org_id, AgentMonitoring.agent_id == agent_id
        )
    )
    mode = row.mode if row else "fixed"
    fixed = row.threshold_minutes if row else DEFAULT_THRESHOLD_MINUTES
    last_event = _last_event(db, org_id, agent_id)
    heartbeat_at = _aware_or_none(row.last_heartbeat_at) if row else None
    learned = learned_threshold_minutes(_run_timestamps(db, org_id, agent_id, now))
    limit = learned if mode == "learned" else fixed
    candidates = [t for t in (last_event, heartbeat_at) if t is not None]
    last_activity = max(candidates) if candidates else None
    status = compute_status(
        now=now,
        last_activity=last_activity,
        heartbeat_state=row.heartbeat_state if row else None,
        heartbeat_at=heartbeat_at,
        limit_minutes=limit,
    )
    return {
        "agent_id": agent_id,
        "enabled": bool(row and row.enabled),
        "mode": mode,
        "threshold_minutes": fixed,
        "learned_minutes": learned,
        "limit_minutes": limit,
        "status": status,
        "last_activity_at": last_activity.isoformat() if last_activity else None,
        "last_heartbeat_at": heartbeat_at.isoformat() if heartbeat_at else None,
        "heartbeat_state": row.heartbeat_state if row else None,
    }


def _message(agent_id: str, kind: str, minutes: float, limit: float) -> notifiers.AlertMessage:
    base = notifiers.dashboard_url()
    if kind == "alert":
        title = f"{agent_id} stopped reporting"
        summary = (
            f"Nothing has been heard from {agent_id} for {notifiers.span(minutes)}. "
            f"The threshold is {notifiers.span(limit)}."
        )
        note = "It may have crashed or lost its connection. If you stopped it on purpose, you can ignore this."
    else:
        title = f"{agent_id} is back"
        summary = f"{agent_id} reported again after {notifiers.span(minutes)} of silence."
        note = ""
    return notifiers.AlertMessage(
        title=title,
        summary=summary,
        note=note,
        fired_at=datetime.now(UTC),
        url=f"{base}/agents/{agent_id}",
        link_text="Open the agent",
        kind="silent" if kind == "alert" else "recovered",
    )


# One pass over every monitored agent. Notifies on a change only: silent after being ok, and
# recovered after being silent. Returns how many notifications went out.
def check_all(db: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(UTC)
    sent = 0
    rows = db.scalars(select(AgentMonitoring).where(AgentMonitoring.enabled.is_(True))).all()
    for row in rows:
        try:
            info = describe(db, row.org_id, row.agent_id, now)
            new = info["status"]
            old = row.status
            if new == "learning" or new == old:
                continue
            silent_since = row.status_since
            row.status = new
            row.status_since = now
            limit = info["limit_minutes"] or row.threshold_minutes
            if new == "silent":
                last = info["last_activity_at"]
                gap = (now - datetime.fromisoformat(last)).total_seconds() / 60 if last else limit
                sent += dispatch_message(
                    db, row.org_id, _message(row.agent_id, "alert", gap, limit)
                )
            elif new == "ok" and old == "silent":
                # The agent was silent from its last activity until it was heard again. The
                # check ran a little after the limit passed, so count from when it was flagged.
                came_back = info["last_activity_at"]
                heard = datetime.fromisoformat(came_back) if came_back else now
                started = _aware_or_none(silent_since)
                quiet = (heard - started).total_seconds() / 60 + limit if started else limit
                sent += dispatch_message(
                    db, row.org_id, _message(row.agent_id, "recovered", max(quiet, limit), limit)
                )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("[monitor] check failed for agent %s", row.agent_id)
    return sent
