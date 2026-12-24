import logging
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.system import require_internal_token
from app.config import get_settings
from app.db.session import get_db
from app.services.briefing import run_daily_briefing
from app.services.email_manager import sync_gmail_messages
from app.services.kill_switch import is_kill_switch_enabled
from app.services.project_insights import build_weekly_report
from app.services.project_sync import sync_configured_repositories
from app.services.reminder_service import (
    collect_due_reminders,
    format_due_reminders_payload,
    mark_reminders_sent,
)
from app.services.telegram_client import send_telegram_message

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/api/v1/jobs",
    tags=["jobs"],
    dependencies=[Depends(require_internal_token)],
)


@router.post("/briefing")
async def trigger_morning_briefing(
    date_str: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Trigger the idempotent daily morning briefing (07:00 Africa/Lagos)."""
    return await run_daily_briefing(db, date_str=date_str)


@router.post("/github-sync")
async def trigger_github_sync(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Trigger the nightly read-only GitHub repository sync."""
    if is_kill_switch_enabled(db):
        return {"status": "paused"}
    return await sync_configured_repositories(db)


@router.post("/weekly-report")
async def trigger_weekly_report(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Build and send the weekly project report (done, stuck, next)."""
    if is_kill_switch_enabled(db):
        return {"status": "paused"}
    report = build_weekly_report(db)
    owner_id = get_settings().telegram_owner_id
    sent = False
    if owner_id > 0:
        sent = await send_telegram_message(owner_id, report)
    return {"status": "sent" if sent else "generated", "report_length": len(report)}


@router.post("/reminders")
async def trigger_due_reminders(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Check due reminders; send one summary if multiple were missed."""
    if is_kill_switch_enabled(db):
        return {"status": "paused", "count": 0}
    due = collect_due_reminders(db)
    if not due:
        return {"status": "none", "count": 0}
    text, reply_markup = format_due_reminders_payload(due)
    owner_id = get_settings().telegram_owner_id
    sent = False
    if owner_id > 0:
        sent = await send_telegram_message(owner_id, text, reply_markup=reply_markup)
    if sent:
        mark_reminders_sent(db, due)
    return {"status": "sent" if sent else "unsent", "count": len(due)}


@router.post("/gmail-sync")
async def trigger_gmail_sync(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Trigger incremental Gmail metadata/summary sync (falls back to 30-day window on 404)."""
    if is_kill_switch_enabled(db):
        return {"status": "paused"}
    return await sync_gmail_messages(db)
