# Background jobs (APScheduler), run inside the FastAPI process: metrics_hourly at :05, alert rules
# at :10, recommendations at :20, the agent-down check every minute, monthly usage daily at 03:00,
# data retention daily at 03:30 (off unless AGENTMETRICS_RETENTION_DAYS is set), and the model
# price download daily at 02:40.

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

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


# Look for monitored agents that have gone quiet, or come back. Runs every minute.
def _job_monitoring() -> None:
    from app.services.monitoring_service import check_all

    db = SessionLocal()
    try:
        check_all(db)
    except Exception:
        logger.exception("[monitor] check failed; will retry next minute")
    finally:
        db.close()


# Look at the last 7 days of runs for every workspace, update its recommendations and announce
# new high-priority ones. Runs once an hour.
def _job_recommendations() -> None:
    from sqlalchemy import select

    from app.models import Organization
    from app.services.recommendation_service import refresh

    db = SessionLocal()
    try:
        for org in db.scalars(select(Organization)).all():
            refresh(db, org, force=True)
    except Exception:
        logger.exception("[recommendations] check failed; will retry next hour")
    finally:
        db.close()


# Delete events older than AGENTMETRICS_RETENTION_DAYS. Does nothing when it is 0 (default).
def _job_retention() -> None:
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


# Download the latest model prices from ModelPrices (does nothing when AGENTMETRICS_PRICE_SOURCE=off).
def _job_prices() -> None:
    from app.services.price_refresh import job

    job()


_scheduler: BackgroundScheduler | None = None


def start_worker() -> None:
    global _scheduler
    if _scheduler is not None:
        return

    _scheduler = BackgroundScheduler(timezone="UTC")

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

    # Agent-down check: the limits are in minutes, so once a minute is fine enough.
    _scheduler.add_job(
        _job_monitoring,
        IntervalTrigger(minutes=1),
        id="agent_monitoring",
        replace_existing=True,
        misfire_grace_time=60,
        coalesce=True,
        max_instances=1,
    )

    _scheduler.add_job(
        _job_recommendations,
        CronTrigger(minute=20),
        id="recommendations",
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
        max_instances=1,
    )

    _scheduler.add_job(
        _job_retention,
        CronTrigger(hour=3, minute=30),
        id="data_retention",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Model prices, daily at 02:40 UTC (before the 03:00 monthly totals pick up any cost it fills in).
    _scheduler.add_job(
        _job_prices,
        CronTrigger(hour=2, minute=40),
        id="model_prices",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
        max_instances=1,
    )

    _scheduler.start()
    logger.info("[worker] Background scheduler started (7 jobs)")


def stop_worker() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("[worker] Background scheduler stopped")
