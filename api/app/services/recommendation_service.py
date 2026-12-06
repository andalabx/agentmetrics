# Recommendations: stored, with a status that survives refreshes.
#
# recommendation_rules finds what to flag from the last 7 days of runs. This module keeps one
# row per (agent, kind, subject) and moves it through its life:
#
#   open -> in_progress (you followed its button) -> done (the problem went away)
#   open -> snoozed (hidden for a while) -> open again if it still applies
#   open -> dismissed (hidden until the problem goes away and comes back)
#
# Everything that is not a plain column lives in the row's metadata JSON, so no schema change
# is needed. A row only moves to done after two checks in a row without the problem, so one
# quiet hour does not close it.

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Organization
from app.models import Recommendation as RecommendationRow
from app.schemas.agent import Recommendation, RecommendationAction
from app.services import recommendation_rules as rules
from app.services.recommendation_rules import Finding

logger = logging.getLogger(__name__)

STATUSES = ("open", "in_progress", "snoozed", "dismissed", "done")
_ACTIVE = ("open", "in_progress")
_HIDDEN = ("snoozed", "dismissed")
# Older versions used these for a problem that went away.
_LEGACY_DONE = ("cleared", "resolved")
_CHECKS_TO_CLOSE = 2
_STALE_AFTER = timedelta(minutes=55)
SNOOZE_DAYS = 7
MAX_NOTIFIED_PER_CHECK = 5

_EVALUATED_KEY = "recommendations_evaluated_at"
_VERSION_KEY = "recommendations_version"
# Raise this when a rule or its wording changes, so saved items are rewritten at the next visit
# instead of keeping the old text until the next hourly check.
RULES_VERSION = 3
_NOTIFY_KEY = "recommendation_notify"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return _aware(datetime.fromisoformat(str(value)))
    except ValueError:
        return None


def _status(row: RecommendationRow) -> str:
    return "done" if row.status in _LEGACY_DONE else (row.status or "open")


def _row_key(row: RecommendationRow) -> tuple[str, str, str]:
    return (row.agent_id or "", row.type, (row.extra or {}).get("subject", ""))


def _fill(row: RecommendationRow, f: Finding, now: datetime) -> None:
    row.priority = f.severity
    row.title = f.title
    row.description = f.why
    row.estimated_saving_usd = f.saving
    extra = dict(row.extra or {})
    extra.update(
        {
            "subject": f.subject,
            "area": f.area,
            "summary": f.summary,
            "evidence": f.evidence,
            "steps": f.steps,
            "fix": f.fix,
            "clears_when": f.clears_when,
            "action": {"label": f.action_label, "to": f.action_to, "apply": f.apply},
            "last_seen_at": _stamp(now),
            "quiet_checks": 0,
        }
    )
    row.extra = extra
    row.updated_at = now


def _set(row: RecommendationRow, **values: Any) -> None:
    row.extra = {**(row.extra or {}), **values}


# Bring the stored rows in line with what the rules found. Returns the rows that should be
# announced: new or returning high-priority ones.
def sync(
    db: Session,
    org_id: Any,
    findings: list[Finding],
    outcomes: dict[tuple[str, str, str], str],
    now: datetime,
) -> list[RecommendationRow]:
    rows = list(db.scalars(select(RecommendationRow).where(RecommendationRow.org_id == org_id)))
    existing = {_row_key(r): r for r in rows}
    seen: set[tuple[str, str, str]] = set()
    announce: list[RecommendationRow] = []

    for f in findings:
        seen.add(f.key)
        row = existing.get(f.key)
        if row is None:
            row = RecommendationRow(org_id=org_id, agent_id=f.agent_id, type=f.type, status="open")
            db.add(row)
            _fill(row, f, now)
            _set(row, first_seen_at=_stamp(now))
            announce.append(row)
            continue
        status = _status(row)
        _fill(row, f, now)
        if status == "done":
            row.status = "open"
            _set(
                row, first_seen_at=_stamp(now), resolved_at=None, fixed_note=None, notified_at=None
            )
            announce.append(row)
        elif status == "snoozed":
            until = _parse((row.extra or {}).get("snoozed_until"))
            if until is None or until <= now:
                row.status = "open"
                _set(row, snoozed_until=None)
        else:
            row.status = status

    for key, row in existing.items():
        if key in seen:
            continue
        status = _status(row)
        if status == "done":
            row.status = "done"
            continue
        checks = int((row.extra or {}).get("quiet_checks", 0)) + 1
        _set(row, quiet_checks=checks)
        if checks >= _CHECKS_TO_CLOSE:
            row.status = "done"
            note = outcomes.get(key) or "The problem has cleared."
            _set(row, resolved_at=_stamp(now), fixed_note=note, snoozed_until=None)
        row.updated_at = now

    db.flush()
    return [r for r in announce if r.priority == "high" and r.status == "open"]


def notify_enabled(org: Organization) -> bool:
    return bool((org.settings or {}).get(_NOTIFY_KEY))


def set_notify(db: Session, org: Organization, enabled: bool) -> None:
    org.settings = {**(org.settings or {}), _NOTIFY_KEY: bool(enabled)}
    db.commit()


# Tell the notification channels about a new high-priority recommendation, once.
def _announce(db: Session, org: Organization, rows: list[RecommendationRow], now: datetime) -> int:
    from app.services import notifiers
    from app.services.notification_service import dispatch_message

    sent = 0
    for row in rows[:MAX_NOTIFIED_PER_CHECK]:
        extra = row.extra or {}
        if extra.get("notified_at"):
            continue
        message = notifiers.AlertMessage(
            title=row.title,
            summary=extra.get("summary", ""),
            note="Open the recommendation to see what to do.",
            fired_at=now,
            url=f"{notifiers.dashboard_url()}/recommendations/{row.id}",
            link_text="See the recommendation",
        )
        try:
            dispatch_message(db, org.id, message)
        except Exception:
            logger.exception("[recommendations] could not announce %s", row.id)
            continue
        _set(row, notified_at=_stamp(now))
        sent += 1
    return sent


# Look at the runs, update the saved recommendations and announce new ones. Skipped when it
# was done within the last hour, unless forced.
def refresh(
    db: Session, org: Organization, now: datetime | None = None, force: bool = False
) -> bool:
    now = now or datetime.now(UTC)
    saved = org.settings or {}
    last = _parse(saved.get(_EVALUATED_KEY))
    current = saved.get(_VERSION_KEY) == RULES_VERSION
    if not force and current and last is not None and now - last < _STALE_AFTER:
        return False
    try:
        findings, outcomes = rules.evaluate(db, org.id, now)
        announce = sync(db, org.id, findings, outcomes, now)
        org.settings = {
            **(org.settings or {}),
            _EVALUATED_KEY: _stamp(now),
            _VERSION_KEY: RULES_VERSION,
        }
        db.flush()
        if announce and notify_enabled(org):
            _announce(db, org, announce, now)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("[recommendations] refresh failed")
        return False
    return True


def to_schema(row: RecommendationRow) -> Recommendation:
    extra = row.extra or {}
    action = extra.get("action") or {}
    return Recommendation(
        id=str(row.id),
        type=row.type,
        area=extra.get("area", ""),
        subject=extra.get("subject", ""),
        priority=row.priority or "medium",
        status=_status(row),
        title=row.title,
        summary=extra.get("summary", ""),
        why=row.description or "",
        evidence=list(extra.get("evidence") or []),
        steps=list(extra.get("steps") or []),
        fix=extra.get("fix", ""),
        clears_when=extra.get("clears_when", ""),
        action=RecommendationAction(
            label=action["label"], to=action.get("to", ""), apply=bool(action.get("apply"))
        )
        if action.get("label")
        else None,
        estimated_savings_usd=float(row.estimated_saving_usd or 0),
        agent_id=row.agent_id,
        created_at=_aware(row.created_at),
        first_seen_at=_parse(extra.get("first_seen_at")) or _aware(row.created_at),
        resolved_at=_parse(extra.get("resolved_at")),
        snoozed_until=_parse(extra.get("snoozed_until")),
        fixed_note=extra.get("fixed_note"),
    )


def list_all(db: Session, org_id: Any) -> list[Recommendation]:
    rows = db.scalars(select(RecommendationRow).where(RecommendationRow.org_id == org_id)).all()
    # Rows saved by the earlier engine carry nothing to show, so they are left out.
    shown = [r for r in rows if (r.extra or {}).get("summary")]
    oldest = datetime.min.replace(tzinfo=UTC)
    shown.sort(
        key=lambda r: (
            rules.SEVERITY_ORDER.get(r.priority or "medium", 3),
            -(r.estimated_saving_usd or 0),
            -(_aware(r.created_at) or oldest).timestamp(),
        )
    )
    return [to_schema(r) for r in shown]


def get_row(db: Session, org_id: Any, rec_id: uuid.UUID) -> RecommendationRow | None:
    return db.scalar(
        select(RecommendationRow).where(
            RecommendationRow.id == rec_id, RecommendationRow.org_id == org_id
        )
    )


def set_status(
    db: Session,
    row: RecommendationRow,
    status: str,
    now: datetime | None = None,
    days: int = SNOOZE_DAYS,
) -> None:
    now = now or datetime.now(UTC)
    row.status = status
    row.updated_at = now
    if status == "snoozed":
        _set(row, snoozed_until=_stamp(now + timedelta(days=days)))
    else:
        _set(row, snoozed_until=None)
    db.commit()


# The recommendations whose button changes something itself. Returns a sentence about what was
# done, or None when this kind has no one-click action.
def apply(
    db: Session, org: Organization, row: RecommendationRow, now: datetime | None = None
) -> str | None:
    now = now or datetime.now(UTC)
    if row.type != "quiet_alert_off" or not row.agent_id:
        return None
    from app.services import monitoring_service

    agents = rules.load(db, org.id, now)
    runs = agents[row.agent_id].week.runs_list if row.agent_id in agents else []
    gap = rules.typical_gap_minutes(runs)
    mon = monitoring_service.get_or_create(db, org.id, row.agent_id)
    mon.enabled = True
    if len(runs) >= 20:
        mon.mode = "learned"
        note = "The quiet alert is on. It works out its threshold from past runs."
    else:
        minutes = int(
            min(max(round((gap or 60) * 3), 60), monitoring_service.MAX_THRESHOLD_MINUTES)
        )
        mon.mode = "fixed"
        mon.threshold_minutes = minutes
        note = f"The quiet alert is on. It fires after {rules_span(minutes)} of silence."
    # The change is the whole fix, so the item is done at once.
    row.status = "done"
    row.updated_at = now
    _set(row, resolved_at=_stamp(now), fixed_note=note)
    db.commit()
    return note


def rules_span(minutes: int) -> str:
    from app.services import notifiers

    return notifiers.span(minutes)
