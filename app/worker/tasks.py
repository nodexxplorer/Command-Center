import asyncio
import logging

from app.db.session import SessionLocal
from app.services.action_logger import log_action
from app.services.briefing import run_daily_briefing
from app.services.kill_switch import is_kill_switch_enabled, record_worker_heartbeat
from app.worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.worker.tasks.heartbeat")
def heartbeat() -> dict[str, str]:
    """Periodic worker heartbeat so the API/monitor knows Celery is alive."""
    with SessionLocal() as db:
        if is_kill_switch_enabled(db):
            logger.info("Kill switch enabled; heartbeat recorded without running scheduled jobs.")
            record_worker_heartbeat(db)
            return {"status": "paused"}

        record_worker_heartbeat(db)
        log_action(
            db,
            action="system.heartbeat",
            actor="celery_worker",
            source="beat",
            decision="allow",
            status="executed",
            reason="Scheduled worker heartbeat.",
        )
        return {"status": "ok"}


@celery_app.task(name="app.worker.tasks.send_morning_briefing")
def send_morning_briefing(date_str: str | None = None) -> dict:
    """Idempotent daily morning briefing scheduled at 07:00 Africa/Lagos."""
    with SessionLocal() as db:
        return asyncio.run(run_daily_briefing(db, date_str=date_str))
