import asyncio
import logging

from app.config import get_settings
from app.db.session import SessionLocal
from app.services.action_logger import log_action
from app.services.briefing import run_daily_briefing
from app.services.kill_switch import is_kill_switch_enabled, record_worker_heartbeat
from app.services.project_insights import build_weekly_report
from app.services.project_sync import sync_configured_repositories
from app.services.reminder_service import (
    collect_due_reminders,
    format_due_reminders_payload,
    mark_reminders_sent,
)
from app.services.telegram_client import send_telegram_message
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


@celery_app.task(name="app.worker.tasks.nightly_github_sync")
def nightly_github_sync() -> dict:
    """Nightly catch-up sync for configured GitHub repositories."""
    with SessionLocal() as db:
        if is_kill_switch_enabled(db):
            return {"status": "paused"}
        return asyncio.run(sync_configured_repositories(db))


@celery_app.task(name="app.worker.tasks.send_weekly_report")
def send_weekly_report() -> dict:
    """Send weekly project report (done, stuck, next) to the owner on Telegram."""
    with SessionLocal() as db:
        if is_kill_switch_enabled(db):
            return {"status": "paused"}
        report = build_weekly_report(db)
        owner_id = get_settings().telegram_owner_id
        sent = False
        if owner_id > 0:
            sent = asyncio.run(send_telegram_message(owner_id, report))
        return {"status": "sent" if sent else "generated", "report_length": len(report)}


@celery_app.task(name="app.worker.tasks.dispatch_due_reminders")
def dispatch_due_reminders() -> dict:
    """Check due reminders every minute; send one summary if multiple were missed."""
    with SessionLocal() as db:
        if is_kill_switch_enabled(db):
            return {"status": "paused", "count": 0}
        due = collect_due_reminders(db)
        if not due:
            return {"status": "none", "count": 0}
        text, reply_markup = format_due_reminders_payload(due)
        owner_id = get_settings().telegram_owner_id
        sent = False
        if owner_id > 0:
            sent = asyncio.run(send_telegram_message(owner_id, text, reply_markup=reply_markup))
        if sent:
            mark_reminders_sent(db, due)
        return {"status": "sent" if sent else "unsent", "count": len(due)}
