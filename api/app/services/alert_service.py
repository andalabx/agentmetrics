# Alert rule evaluation service.
# Reads enabled alert_rules, checks metrics_hourly data,
# fires alert_events when thresholds are crossed.

import logging
import time
import uuid
from threading import Lock, Timer
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import IS_SQLITE
from app.db_compat import hour_cutoff, id_param, timestamp_cutoff

logger = logging.getLogger(__name__)


# NOTE: Per-process in-memory debounce. In multi-replica deployments each replica
# maintains independent state — alerts may fire N times per threshold breach.
# Replace with a Redis-backed counter for multi-replica setups.
_last_realtime_eval: dict[str, float] = {}
# Organizations that already have one follow-up evaluation waiting for their window to end.
_pending_followup: set[str] = set()
_debounce_lock = Lock()
_DEBOUNCE_SECONDS = 15

# Map frontend metric names → metrics_hourly column names (migration 007)
_METRIC_COLUMN = {
    # 0.0-1.0 fraction
    "error_rate": "error_rate",
    "cost_usd": "total_cost_usd",
    # p95 latency as proxy for "duration"
    "duration_ms": "p95_duration_ms",
    "loop_count": "loop_count",
    "run_count": "run_count",
    # legacy names kept for backward compat
    "p95_latency": "p95_duration_ms",
    "p99_latency": "p99_duration_ms",
    "total_cost": "total_cost_usd",
    "duplicate_count": "duplicate_count",
    "wal_recovered_count": "wal_recovered_count",
    "access_denied_count": "access_denied_count",
    "dlq_alert_count": "dlq_alert_count",
    # raw events only
    "secrets_blocked_count": None,
}

# Both storage forms ("gt") and symbol forms (">") are accepted
_OP_NORMALIZE = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def _check_threshold(op: str, actual: float, threshold: float) -> bool:
    op = _OP_NORMALIZE.get(op, op)
    if op == ">":
        return actual > threshold
    if op == ">=":
        return actual >= threshold
    if op == "<":
        return actual < threshold
    if op == "<=":
        return actual <= threshold
    if op == "==":
        return actual == threshold
    return False


# Evaluate all enabled alert rules against recent metrics_hourly data.
# Falls back to querying raw events directly when metrics_hourly has no data.
def evaluate_alerts(db: Session) -> None:
    try:
        rules = _load_rules(db)
        if not rules:
            return

        for rule in rules:
            try:
                _evaluate_rule(db, rule)
            except Exception as exc:
                logger.error("[alerts] Rule %s failed: %s", rule["id"], exc, exc_info=True)

        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("[alerts] evaluate_alerts failed: %s", exc, exc_info=True)


def _load_rules(db: Session) -> list[dict[str, Any]]:
    try:
        rows = db.execute(
            text("""
            SELECT r.id, r.org_id, r.agent_id, r.metric, r.operator, r.threshold,
                   r.window_minutes, r.notify_email, o.email AS org_email,
                   o.company_name, o.settings AS org_settings, r.name
            FROM alert_rules r
            JOIN organizations o ON o.id = r.org_id
            WHERE r.enabled = true
        """)
        ).fetchall()
        rules = []
        for row in rows:
            d = dict(row._mapping)
            d.pop("org_settings", None)
            rules.append(d)
        return rules
    except Exception as exc:
        if "alert_rules" in str(exc).lower():
            return []
        raise


# Record that a rule fired and tell the org's channels.
#
# The firing is committed before any network call. An open write transaction would otherwise
# block event ingestion on SQLite for as long as a slow webhook takes to answer.
def _fire_alert(
    db: Session, rule: dict[str, Any], actual_value: float, threshold: float, source: str
) -> None:
    event_id = id_param(uuid.uuid4())
    db.execute(
        text("""
        INSERT INTO alert_events (id, rule_id, org_id, value, notified, fired_at)
        VALUES (:id, :rule_id, :org_id, :value, false, CURRENT_TIMESTAMP)
    """),
        {
            "id": event_id,
            "rule_id": str(rule["id"]),
            "org_id": str(rule["org_id"]),
            "value": float(actual_value),
        },
    )
    db.execute(
        text("UPDATE alert_rules SET last_fired_at = CURRENT_TIMESTAMP WHERE id = :rule_id"),
        {"rule_id": str(rule["id"])},
    )
    db.commit()

    logger.info(
        "[%s] Rule '%s' fired: %s %s %s (actual=%.4f)",
        source,
        rule.get("name", rule["id"]),
        rule["metric"],
        rule["operator"],
        threshold,
        actual_value,
    )

    if _send_alert_notification(db, rule, actual_value, threshold):
        db.execute(text("UPDATE alert_events SET notified = true WHERE id = :id"), {"id": event_id})
    db.commit()


_RAW_METRICS = frozenset(
    {"error_rate", "cost_usd", "run_count", "loop_count", "duration_ms", "secrets_blocked_count"}
)

# A rate or percentile over a handful of runs is noise: one failure out of one run is a 100% error
# rate. These metrics wait for this many runs in the window before they can fire.
_MIN_RUNS_FOR_RATE = 5
_RATE_METRICS = frozenset({"error_rate", "duration_ms"})


def _window_params(rule: dict[str, Any]) -> dict[str, Any]:
    minutes = max(5, int(rule["window_minutes"] or 60))
    return {
        "org_id": str(rule["org_id"]),
        "agent_id": rule.get("agent_id"),
        "cutoff": timestamp_cutoff(minutes=minutes),
    }


def _enough_runs(db: Session, params: dict[str, Any]) -> bool:
    count = db.execute(
        text("""
        SELECT COUNT(*) FROM events
        WHERE org_id = :org_id
          AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
          AND timestamp >= :cutoff
          AND kind = 'run'
    """),
        {
            "org_id": params["org_id"],
            "agent_id_filter": params.get("agent_id"),
            "cutoff": params["cutoff"],
        },
    ).scalar()
    return int(count or 0) >= _MIN_RUNS_FOR_RATE


def _evaluate_rule(db: Session, rule: dict[str, Any]) -> None:
    metric_col = _METRIC_COLUMN.get(rule["metric"])
    if not metric_col:
        logger.debug(
            "[alerts] Unknown metric '%s' for rule %s, skipping", rule["metric"], rule["id"]
        )
        return

    window_hours = max(1, (rule["window_minutes"] or 60) // 60)
    params = _window_params(rule)
    params["hour_cutoff"] = hour_cutoff(window_hours)

    if rule["metric"] in _RAW_METRICS:
        # Measured over exactly the rule's window and across every agent the rule covers. The
        # hourly rollups are whole-hour buckets for a single agent, so they cannot answer this.
        actual_value = _query_events_fallback(db, rule["metric"], params, window_hours)
    else:
        actual_value = _query_metrics_hourly(db, metric_col, params, window_hours)

    if actual_value is None:
        return

    threshold = float(rule["threshold"])
    if not _check_threshold(rule["operator"], actual_value, threshold):
        return

    already_fired = db.execute(
        text("""
        SELECT id FROM alert_events
        WHERE rule_id = :rule_id
          AND fired_at >= :cutoff
        LIMIT 1
    """),
        {"rule_id": str(rule["id"]), "cutoff": params["cutoff"]},
    ).fetchone()

    if already_fired:
        return

    _fire_alert(db, rule, actual_value, threshold, "alerts")


def _query_metrics_hourly(
    db: Session, metric_col: str, params: dict[str, Any], window_hours: int
) -> float | None:
    # metric_col comes from _METRIC_COLUMN lookup (hardcoded dict) - safe to interpolate.
    # agent_filter is either "" or the hardcoded string "AND agent_id = :agent_id" - safe.
    # All user-supplied values travel through named bind params only.
    try:
        row = db.execute(
            text(f"""
            SELECT {metric_col}
            FROM metrics_hourly
            WHERE org_id = :org_id
              AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
              AND hour >= :hour_cutoff
            ORDER BY hour DESC
            LIMIT 1
        """),
            {
                "org_id": params["org_id"],
                "hour_cutoff": params["hour_cutoff"],
                "agent_id_filter": params.get("agent_id"),
            },
        ).fetchone()
        return float(row[0]) if row and row[0] is not None else None
    except Exception as exc:
        if "does not exist" in str(exc).lower() or "no such table" in str(exc).lower():
            return None
        raise


def _p95_duration(db: Session, params: dict[str, Any]) -> float | None:
    where = """
        WHERE org_id = :org_id
          AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
          AND timestamp >= :cutoff
          AND duration_ms IS NOT NULL
          AND kind = 'run'
    """
    if not IS_SQLITE:
        row = db.execute(
            text(
                f"SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) FROM events {where}"
            ),
            params,
        ).fetchone()
        return float(row[0]) if row and row[0] is not None else None
    # SQLite has no percentile function; interpolate in Python.
    values = sorted(
        float(r[0])
        for r in db.execute(text(f"SELECT duration_ms FROM events {where}"), params).fetchall()
    )
    if not values:
        return None
    idx = (len(values) - 1) * 0.95
    lo = int(idx)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (idx - lo)


def _query_events_fallback(
    db: Session, metric: str, params: dict[str, Any], window_hours: int
) -> float | None:
    agent_id_filter = params.get("agent_id")
    base_params = {
        "org_id": params["org_id"],
        "cutoff": params["cutoff"],
        "agent_id_filter": agent_id_filter,
    }
    try:
        if metric in _RATE_METRICS and not _enough_runs(db, base_params):
            return None
        _nsm = "AND kind = 'run'"
        if metric == "error_rate":
            row = db.execute(
                text(f"""
                SELECT AVG(CASE WHEN status = 'failed' THEN 1.0 ELSE 0.0 END)
                FROM events
                WHERE org_id = :org_id
                  AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
                  AND timestamp >= :cutoff
                  {_nsm}
            """),
                base_params,
            ).fetchone()
        elif metric == "cost_usd":
            row = db.execute(
                text(f"""
                SELECT SUM(cost_usd)
                FROM events
                WHERE org_id = :org_id
                  AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
                  AND timestamp >= :cutoff
                  {_nsm}
            """),
                base_params,
            ).fetchone()
        elif metric == "run_count":
            row = db.execute(
                text(f"""
                SELECT COUNT(*)
                FROM events
                WHERE org_id = :org_id
                  AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
                  AND timestamp >= :cutoff
                  {_nsm}
            """),
                base_params,
            ).fetchone()
        elif metric == "loop_count":
            row = db.execute(
                text(f"""
                SELECT SUM(loop_count)
                FROM events
                WHERE org_id = :org_id
                  AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
                  AND timestamp >= :cutoff
                  {_nsm}
            """),
                base_params,
            ).fetchone()
        elif metric == "duration_ms":
            return _p95_duration(db, base_params)
        elif metric == "secrets_blocked_count":
            row = db.execute(
                text(f"""
                SELECT COALESCE(SUM(secrets_blocked_count), 0)
                FROM events
                WHERE org_id = :org_id
                  AND (CAST(:agent_id_filter AS VARCHAR) IS NULL OR agent_id = :agent_id_filter)
                  AND timestamp >= :cutoff
                  AND secrets_blocked_count IS NOT NULL
                  {_nsm}
            """),
                base_params,
            ).fetchone()
        else:
            return None
        return float(row[0]) if row and row[0] is not None else None
    except Exception:
        return None


def _send_alert_notification(
    db: Session, rule: dict[str, Any], actual_value: float, threshold: float
) -> bool:
    from app.services.notification_service import dispatch_alert

    return dispatch_alert(db, rule["org_id"], rule, actual_value, threshold) > 0


# Runs one more evaluation once a debounce window has ended. Tests replace this with a recorder.
def _schedule_followup(org_id: str, delay: float) -> None:
    timer = Timer(delay + 0.5, _run_followup, args=(org_id,))
    timer.daemon = True
    timer.start()


def _run_followup(org_id: str) -> None:
    from app.database import SessionLocal

    with _debounce_lock:
        _pending_followup.discard(org_id)
    db = SessionLocal()
    try:
        evaluate_alerts_for_org(org_id, db)
    finally:
        db.close()


# Real-time alert evaluation triggered on event ingestion.
# Uses raw events directly (metrics_hourly isn't updated yet).
# Evaluates at once, then at most once per window per org. Runs that arrive inside the window get
# one follow-up evaluation when it ends, so the end of a burst is not left waiting for the next
# event or the hourly job.
def evaluate_alerts_for_org(org_id: str, db: Session) -> None:
    org_id = id_param(org_id)
    now = time.monotonic()
    with _debounce_lock:
        # A missing entry means never evaluated. Treating it as 0 would debounce every first call
        # while the machine's uptime is under the window, since monotonic() counts from boot.
        last = _last_realtime_eval.get(org_id)
        if last is not None and now - last < _DEBOUNCE_SECONDS:
            if org_id not in _pending_followup:
                _pending_followup.add(org_id)
                _schedule_followup(org_id, _DEBOUNCE_SECONDS - (now - last))
            return
        _last_realtime_eval[org_id] = now

    try:
        rows = db.execute(
            text("""
            SELECT r.id, r.org_id, r.agent_id, r.metric, r.operator, r.threshold,
                   r.window_minutes, r.notify_email, o.email AS org_email,
                   o.company_name, r.name, o.settings AS org_settings
            FROM alert_rules r
            JOIN organizations o ON o.id = r.org_id
            WHERE r.enabled = true AND r.org_id = :org_id
        """),
            {"org_id": org_id},
        ).fetchall()

        if not rows:
            return

        rules = []
        for row in rows:
            d = dict(row._mapping)
            d.pop("org_settings", None)
            rules.append(d)
        for rule in rules:
            try:
                _evaluate_rule_realtime(db, rule)
            except Exception as exc:
                logger.error("[alerts:realtime] Rule %s failed: %s", rule["id"], exc)

        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("[alerts:realtime] evaluate_alerts_for_org failed for %s: %s", org_id, exc)


# Evaluate a single rule using raw events only (no metrics_hourly).
def _evaluate_rule_realtime(db: Session, rule: dict[str, Any]) -> None:
    metric = rule["metric"]
    if rule["operator"] not in _OP_NORMALIZE:
        return

    window_hours = max(1, (rule["window_minutes"] or 60) // 60)
    params = _window_params(rule)

    actual_value = _query_events_fallback(db, metric, params, window_hours)
    if actual_value is None:
        return

    threshold = float(rule["threshold"])
    if not _check_threshold(rule["operator"], actual_value, threshold):
        return

    already_fired = db.execute(
        text("""
        SELECT id FROM alert_events
        WHERE rule_id = :rule_id
          AND fired_at >= :cutoff
        LIMIT 1
    """),
        {"rule_id": str(rule["id"]), "cutoff": params["cutoff"]},
    ).fetchone()

    if already_fired:
        return

    _fire_alert(db, rule, actual_value, threshold, "alerts:realtime")
