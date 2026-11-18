"""
Background worker — APScheduler jobs that run inside the FastAPI process.

Jobs:
  hourly_aggregate   every hour at :05  — aggregate metrics_hourly
  evaluate_alerts    every hour at :10  — evaluate alert rules
  monthly_aggregate  daily   at 03:00   — upsert monthly_usage (full-month scan,
                                          no need to run every hour)
  data_retention     daily   at 03:30   — delete events older than AGENTMETRICS_RETENTION_DAYS (off by default)
"""

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.database import SessionLocal
from app.db_compat import rowcount
from app.services.aggregation_service import run_hourly_aggregation, run_monthly_aggregation
from app.services.alert_service import evaluate_alerts

logger = logging.getLogger(__name__)


def _job_aggregate() -> None:
    db = SessionLocal()
    try:
        run_hourly_aggregation(db)
    finally:
        db.close()


def _job_monthly() -> None:
    db = SessionLocal()
    try:
        run_monthly_aggregation(db)
    finally:
        db.close()


def _job_alerts() -> None:
    db = SessionLocal()
    try:
        evaluate_alerts(db)
    finally:
        db.close()


def _job_retention() -> None:
    """Delete events older than AGENTMETRICS_RETENTION_DAYS. Does nothing when it is 0 (default)."""
    from sqlalchemy import text

    from app.config import settings
    from app.database import IS_SQLITE

    days = settings.RETENTION_DAYS
    if days <= 0:
        return
    db = SessionLocal()
    try:
        if IS_SQLITE:
            sql = text(
                "DELETE FROM events WHERE timestamp < datetime('now', '-' || cast(:days AS TEXT) || ' days')"
            )
        else:
            sql = text("DELETE FROM events WHERE timestamp < now() - (:days * INTERVAL '1 day')")
        deleted = rowcount(db.execute(sql, {"days": days}))
        db.commit()
        if deleted:
            logger.info("[retention] Deleted %d events older than %dd", deleted, days)
    except Exception:
        db.rollback()
        logger.exception("[retention] Failed; will retry on the next run")
    finally:
        db.close()


_scheduler: BackgroundScheduler | None = None


def start_worker() -> None:
    global _scheduler
    if _scheduler is not None:
        return

    _scheduler = BackgroundScheduler(timezone="UTC")

    # Hourly metrics aggregation at :05 past each hour
    _scheduler.add_job(
        _job_aggregate,
        CronTrigger(minute=5),
        id="hourly_aggregate",
        replace_existing=True,
        misfire_grace_time=300,
        coalesce=True,
    )

    # Alert evaluation at :10 (after aggregation)
    _scheduler.add_job(
        _job_alerts,
        CronTrigger(minute=10),
        id="evaluate_alerts",
        replace_existing=True,
        misfire_grace_time=300,
        coalesce=True,
    )

    # Monthly usage — daily at 03:00 UTC (full-month scan, no point running every hour)
    _scheduler.add_job(
        _job_monthly,
        CronTrigger(hour=3, minute=0),
        id="monthly_aggregate",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Data retention — daily at 03:30 UTC
    _scheduler.add_job(
        _job_retention,
        CronTrigger(hour=3, minute=30),
        id="data_retention",
        replace_existing=True,
        misfire_grace_time=3600,  # run within 1 hour of missed fire
        coalesce=True,
    )

    _scheduler.start()
    logger.info("[worker] Background scheduler started (4 jobs)")


def stop_worker() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("[worker] Background scheduler stopped")
