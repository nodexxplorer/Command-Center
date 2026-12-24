from datetime import datetime
import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.schemas.telegram import TelegramUpdate
from app.services.action_logger import log_action
from app.services.approval_service import resolve_approval
from app.services.briefing import run_daily_briefing
from app.services.email_manager import find_unanswered_threads
from app.services.gemini_client import (
    GeminiError,
    extract_quick_capture,
    transcribe_and_extract_voice_note,
)
from app.services.kill_switch import get_or_create_system_state, set_kill_switch
from app.services.permissions import PermissionDecision, evaluate_action
from app.services.project_insights import (
    build_weekly_report,
    draft_changelog,
    format_projects_summary,
)
from app.services.project_sync import sync_configured_repositories
from app.services.reminder_service import apply_reminder_action, format_local_time
from app.services.second_brain import (
    SecretDetectedError,
    answer_memory_question,
    delete_memory,
    list_memories,
    save_memory,
)
from app.services.task_service import (
    complete_task,
    create_task,
    format_tasks_list,
    list_due_and_overdue_tasks,
    list_open_tasks,
    undo_task,
)
from app.services.telegram_client import (
    answer_callback_query,
    download_telegram_file,
    send_telegram_message,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["telegram"])


def _verify_webhook_secret(provided: str | None, expected: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided, expected)


def _format_status_message(kill_switch_enabled: bool, dry_run_mode: bool, pause_reason: str) -> str:
    mode = "PAUSED (kill switch ON)" if kill_switch_enabled else "ACTIVE"
    dry_run = "ON (proposals only)" if dry_run_mode else "OFF"
    lines = [
        f"Command Center status: {mode}",
        f"Dry-run mode: {dry_run}",
    ]
    if kill_switch_enabled and pause_reason:
        lines.append(f"Pause reason: {pause_reason}")
    lines.append("Phase 2 (Briefing & Capture) is online.")
    return "\n".join(lines)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_owner(sender_id: int, configured_owner_id: int) -> bool:
    return configured_owner_id > 0 and sender_id == configured_owner_id


@router.post("/telegram")
async def telegram_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, str]:
    """Receive updates from Telegram with secret header + strict owner ID checks."""
    settings = get_settings()

    if not _verify_webhook_secret(
        x_telegram_bot_api_secret_token,
        settings.telegram_webhook_secret,
    ):
        logger.warning("Rejected Telegram webhook with invalid or missing secret token.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Telegram webhook secret.",
        )

    raw_payload = await request.json()
    update = TelegramUpdate.model_validate(raw_payload)

    # --- Inline button callbacks (e.g. Undo on quick capture) ---
    if update.callback_query is not None:
        cb = update.callback_query
        if cb.from_user is None or not _is_owner(cb.from_user.id, settings.telegram_owner_id):
            sender_id = cb.from_user.id if cb.from_user else 0
            log_action(
                db,
                action="telegram.callback.unauthorized",
                actor=f"telegram:{sender_id}",
                source="telegram",
                decision="deny",
                status="blocked",
                reason="Callback sender ID does not match configured owner ID.",
                payload={"update_id": update.update_id, "sender_id": sender_id},
            )
            return {"status": "ignored", "reason": "unauthorized_sender"}

        data = cb.data or ""
        if data.startswith("undo:"):
            try:
                task_id = int(data.split(":", 1)[1])
            except ValueError:
                await answer_callback_query(cb.id, "Invalid undo action.")
                return {"status": "ignored", "reason": "invalid_callback"}

            removed = undo_task(db, task_id)
            log_action(
                db,
                action="task.undo",
                actor=f"telegram:{cb.from_user.id}",
                source="telegram",
                decision="allow",
                status="executed" if removed else "dropped",
                reason="Owner pressed Undo." if removed else "Task already removed.",
                payload={"task_id": task_id},
            )
            await answer_callback_query(cb.id, f"Removed #{task_id}." if removed else "Already removed.")
            return {"status": "ok", "command": "undo"}

        if data.startswith(("approve:", "reject:")):
            decision, raw_id = data.split(":", 1)
            if not raw_id.isdigit():
                await answer_callback_query(cb.id, "Invalid approval ID.")
                return {"status": "ignored", "reason": "invalid_callback"}
            status_code, req = resolve_approval(
                db,
                approval_id=int(raw_id),
                decision=decision,
                resolved_by=f"telegram:{cb.from_user.id}",
            )
            messages = {
                "approved": f"Approved #{raw_id}.",
                "rejected": f"Rejected #{raw_id}.",
                "expired": f"Approval #{raw_id} expired; nothing ran.",
                "already_resolved": f"Approval #{raw_id} was already handled.",
                "not_found": f"Approval #{raw_id} not found.",
            }
            await answer_callback_query(cb.id, messages.get(status_code, status_code))
            return {"status": "ok", "command": f"approval_{status_code}"}

        if data.startswith(("rem_done:", "rem_snooze1h:", "rem_tomorrow:")):
            prefix, raw_id = data.split(":", 1)
            if not raw_id.isdigit():
                await answer_callback_query(cb.id, "Invalid reminder ID.")
                return {"status": "ignored", "reason": "invalid_callback"}
            action = prefix.replace("rem_", "")
            rem = apply_reminder_action(db, reminder_id=int(raw_id), action=action)
            if rem is None:
                await answer_callback_query(cb.id, "Reminder not found.")
                return {"status": "ignored", "reason": "not_found"}
            if action == "done":
                note = "Done." if rem.status == "done" else f"Next: {format_local_time(rem.due_at)}"
            else:
                note = f"Snoozed until {format_local_time(rem.due_at)}"
            await answer_callback_query(cb.id, note)
            return {"status": "ok", "command": prefix}

        await answer_callback_query(cb.id, "Unknown action.")
        return {"status": "ignored", "reason": "unknown_callback"}

    message = update.message or update.edited_message
    if message is None or message.from_user is None:
        return {"status": "ignored", "reason": "no_message"}

    sender_id = message.from_user.id
    if not _is_owner(sender_id, settings.telegram_owner_id):
        logger.warning("Ignored Telegram message from unauthorized user_id=%s", sender_id)
        log_action(
            db,
            action="telegram.webhook.unauthorized",
            actor=f"telegram:{sender_id}",
            source="telegram",
            decision="deny",
            status="blocked",
            reason="Sender ID does not match configured owner ID.",
            payload={"update_id": update.update_id, "sender_id": sender_id},
        )
        return {"status": "ignored", "reason": "unauthorized_sender"}

    text = (message.text or "").strip()
    chat_id = message.chat.id
    command = text.split()[0].lower() if text.startswith("/") else ""

    # --- Phase 1 control commands ---
    if command in ("/start", "/status"):
        state = get_or_create_system_state(db)
        reply = _format_status_message(
            state.kill_switch_enabled,
            state.dry_run_mode,
            state.pause_reason,
        )
        await send_telegram_message(chat_id, reply)
        return {"status": "ok", "command": command}

    if command == "/pause":
        reason = text[len("/pause") :].strip() or "Paused by owner via Telegram"
        set_kill_switch(db, enabled=True, actor=f"telegram:{sender_id}", reason=reason)
        await send_telegram_message(
            chat_id,
            f"Kill switch enabled. Scheduled and queued actions are paused.\nReason: {reason}",
        )
        return {"status": "ok", "command": "/pause"}

    if command == "/resume":
        set_kill_switch(db, enabled=False, actor=f"telegram:{sender_id}")
        await send_telegram_message(chat_id, "Kill switch disabled. Command Center is active.")
        return {"status": "ok", "command": "/resume"}

    if command == "/help":
        await send_telegram_message(
            chat_id,
            "Commands:\n"
            "/today — overdue & due today (no Gemini)\n"
            "/tasks — list open tasks (no Gemini)\n"
            "/done <id> — mark task done (no Gemini)\n"
            "/projects — project progress summary\n"
            "/sync — sync configured GitHub repos\n"
            "/weekly — weekly report (done, stuck, next)\n"
            "/changelog — draft changelog from merged PRs\n"
            "/remember <text> — save note to Second Brain\n"
            "/ask <question> — search Second Brain with citations\n"
            "/memories — list recent saved memories\n"
            "/forget <id> — delete a memory and its chunks\n"
            "/inbox — unanswered threads & emails needing reply\n"
            "/briefing — run today's morning briefing now\n"
            "/status — check system & safety flags\n"
            "/pause [reason] — enable kill switch\n"
            "/resume — disable kill switch\n\n"
            "Or send any plain message for quick capture.",
        )
        return {"status": "ok", "command": "/help"}

    # --- Phase 3 Project Manager commands ---
    if command == "/projects":
        await send_telegram_message(chat_id, format_projects_summary(db))
        return {"status": "ok", "command": "/projects"}

    if command == "/weekly":
        await send_telegram_message(chat_id, build_weekly_report(db))
        return {"status": "ok", "command": "/weekly"}

    if command == "/changelog":
        await send_telegram_message(chat_id, draft_changelog(db))
        return {"status": "ok", "command": "/changelog"}

    if command == "/sync":
        result = await sync_configured_repositories(db)
        if result["status"] == "skipped":
            await send_telegram_message(chat_id, f"Sync skipped: {result['reason']}")
        else:
            synced = len(result["synced"])
            errs = len(result["errors"])
            msg = f"GitHub sync finished: {synced} repo(s) synced"
            if errs:
                msg += f", {errs} error(s):\n" + "\n".join(f"• {e}" for e in result["errors"][:5])
            await send_telegram_message(chat_id, msg)
        return {"status": "ok", "command": "/sync"}

    # --- Phase 5 Second Brain commands ---
    if command == "/remember":
        body_text = text[len("/remember") :].strip()
        if not body_text:
            await send_telegram_message(chat_id, "Usage: /remember <note or decision>")
            return {"status": "ok", "command": "/remember"}
        title = body_text.splitlines()[0][:80]
        try:
            result = await save_memory(db, title=title, content=body_text, source="telegram")
        except SecretDetectedError as exc:
            await send_telegram_message(chat_id, str(exc))
            return {"status": "ok", "command": "/remember_blocked"}
        if result["status"] == "duplicate_skipped":
            await send_telegram_message(chat_id, f"Already saved as memory #{result['memory_id']}.")
        else:
            await send_telegram_message(
                chat_id,
                f"Saved memory #{result['memory_id']} ({result['chunks']} chunk(s)).",
            )
        return {"status": "ok", "command": "/remember"}

    if command == "/ask":
        question = text[len("/ask") :].strip()
        if not question:
            await send_telegram_message(chat_id, "Usage: /ask <question>")
            return {"status": "ok", "command": "/ask"}
        answer = await answer_memory_question(db, question=question)
        await send_telegram_message(chat_id, answer)
        return {"status": "ok", "command": "/ask"}

    if command == "/memories":
        items = list_memories(db, limit=15)
        if not items:
            await send_telegram_message(chat_id, "No memories saved yet. Use /remember <note>.")
        else:
            lines = [f"Saved memories ({len(items)}):"]
            for m in items:
                lines.append(f"• #{m.id} [{m.source_type}] {m.title} ({m.created_at.strftime('%Y-%m-%d')})")
            await send_telegram_message(chat_id, "\n".join(lines))
        return {"status": "ok", "command": "/memories"}

    if command == "/forget":
        arg = text[len("/forget") :].strip().lstrip("#")
        if not arg.isdigit():
            await send_telegram_message(chat_id, "Usage: /forget <memory_id>")
            return {"status": "ok", "command": "/forget"}
        removed = delete_memory(db, int(arg))
        await send_telegram_message(
            chat_id,
            f"Deleted memory #{arg} and all its chunks." if removed else f"Memory #{arg} not found.",
        )
        return {"status": "ok", "command": "/forget"}

    # --- Phase 6 Email Manager summary command ---
    if command == "/inbox":
        from sqlalchemy import select
        from app.models.email_message import EmailMessage

        needs_reply = list(
            db.scalars(
                select(EmailMessage)
                .where(EmailMessage.category == "needs_reply", EmailMessage.is_replied.is_(False))
                .order_by(EmailMessage.received_at.desc())
                .limit(10)
            ).all()
        )
        stale = find_unanswered_threads(db, days=3)
        if not needs_reply:
            await send_telegram_message(chat_id, "Inbox clear — no emails waiting for a reply.")
        else:
            lines = [f"Needs reply ({len(needs_reply)}):"]
            for m in needs_reply:
                lines.append(f"• {m.subject} (from {m.sender}) — {m.summary}")
            if stale:
                lines.append(f"\nNo reply for 3+ days: {len(stale)} thread(s).")
            await send_telegram_message(chat_id, "\n".join(lines))
        return {"status": "ok", "command": "/inbox"}

    # --- Phase 2 commands that work WITHOUT Gemini ---
    if command == "/tasks":
        tasks = list_open_tasks(db)
        await send_telegram_message(chat_id, format_tasks_list(tasks, heading="Open tasks"))
        return {"status": "ok", "command": "/tasks"}

    if command == "/today":
        overdue, due_today = list_due_and_overdue_tasks(db)
        parts = [
            format_tasks_list(overdue, heading="Overdue"),
            format_tasks_list(due_today, heading="Due today"),
        ]
        await send_telegram_message(chat_id, "\n\n".join(parts))
        return {"status": "ok", "command": "/today"}

    if command == "/done":
        arg = text[len("/done") :].strip().lstrip("#")
        if not arg.isdigit():
            await send_telegram_message(chat_id, "Usage: /done <task_id>")
            return {"status": "ok", "command": "/done"}
        completed = complete_task(db, int(arg))
        if completed is None:
            await send_telegram_message(chat_id, f"Task #{arg} not found.")
        else:
            log_action(
                db,
                action="task.complete",
                actor=f"telegram:{sender_id}",
                source="telegram",
                decision="allow",
                status="executed",
                reason="Marked done via /done command.",
                payload={"task_id": completed.id},
            )
            await send_telegram_message(chat_id, f"Done: #{completed.id} {completed.title}")
        return {"status": "ok", "command": "/done"}

    if command == "/briefing":
        result = await run_daily_briefing(db)
        if result["status"] == "duplicate_skipped":
            await send_telegram_message(chat_id, "Today's briefing was already sent.")
        elif result["status"] == "paused":
            await send_telegram_message(chat_id, "Kill switch is enabled; briefing paused.")
        return {"status": "ok", "command": "/briefing"}

    # --- Phase 4 voice notes (understand & reply before changing anything) ---
    media = message.voice or message.audio
    if media is not None and not text:
        audio_bytes = await download_telegram_file(media.file_id)
        if not audio_bytes:
            await send_telegram_message(chat_id, "Couldn't download that voice note.")
            return {"status": "ok", "command": "voice_download_failed"}
        try:
            understood = await transcribe_and_extract_voice_note(
                db,
                audio_bytes=audio_bytes,
                mime_type=media.mime_type or "audio/ogg",
            )
        except (GeminiError, Exception) as exc:
            logger.warning("Voice note extraction failed: %s", exc)
            await send_telegram_message(chat_id, "Couldn't process that voice note right now.")
            return {"status": "ok", "command": "voice_failed"}

        if understood.clarifying_question:
            await send_telegram_message(chat_id, understood.clarifying_question)
            return {"status": "ok", "command": "voice_clarify"}

        due_note = f"\nDue: {understood.due_iso}" if understood.due_iso else ""
        await send_telegram_message(
            chat_id,
            f"Heard [{understood.kind}]: {understood.title}\n"
            f"Priority: {understood.priority}{due_note}\n"
            "Reply in text to confirm before anything is changed.",
        )
        return {"status": "ok", "command": "voice_understood"}

    # --- Phase 2 quick capture (structured output via Gemini) ---
    if not text:
        return {"status": "ignored", "reason": "empty_text"}

    try:
        captured = await extract_quick_capture(db, text)
    except (GeminiError, Exception) as exc:
        logger.warning("Quick capture Gemini call failed: %s", exc)
        await send_telegram_message(
            chat_id,
            "Couldn't parse that right now (Gemini unavailable). "
            "You can still use /tasks, /today, and /done.",
        )
        return {"status": "ok", "command": "capture_failed"}

    if captured.clarifying_question:
        await send_telegram_message(chat_id, captured.clarifying_question)
        return {"status": "ok", "command": "capture_clarify"}

    perm = evaluate_action(
        db,
        action="task.create",
        actor=f"telegram:{sender_id}",
        source="telegram",
        payload={"kind": captured.kind, "title": captured.title, "priority": captured.priority},
    )

    if perm.decision == PermissionDecision.DRY_RUN:
        await send_telegram_message(
            chat_id,
            f"[Dry-run] Would save {captured.kind}: {captured.title}\n"
            f"Priority: {captured.priority}"
            + (f" | Due: {captured.due_iso}" if captured.due_iso else ""),
        )
        return {"status": "ok", "command": "capture_dry_run"}

    if not perm.may_execute:
        await send_telegram_message(chat_id, f"Blocked: {perm.reason}")
        return {"status": "ok", "command": "capture_blocked"}

    saved = create_task(
        db,
        title=captured.title,
        kind=captured.kind,
        priority=captured.priority,
        due_at=_parse_iso_datetime(captured.due_iso),
        source="telegram",
        notes=text,
    )
    due_line = f"\nDue: {saved.due_at.strftime('%Y-%m-%d %H:%M UTC')}" if saved.due_at else ""
    reply_markup = {
        "inline_keyboard": [[{"text": "Undo", "callback_data": f"undo:{saved.id}"}]]
    }
    await send_telegram_message(
        chat_id,
        f"Saved #{saved.id} [{saved.kind}]: {saved.title}\nPriority: {saved.priority}{due_line}",
        reply_markup=reply_markup,
    )
    return {"status": "ok", "command": "capture_saved"}
