from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.action_log import ActionLog
from app.models.approval_request import ApprovalRequest
from app.models.calendar_event_record import CalendarEventRecord
from app.services.approval_service import create_approval_request, resolve_approval
from app.services.calendar_write import (
    create_calendar_event_checked,
    find_clashing_events,
    suggest_two_free_slots,
)
from app.services.gemini_client import CaptureExtraction
from app.services.kill_switch import get_or_create_system_state
from app.services.reminder_service import (
    apply_reminder_action,
    collect_due_reminders,
    create_reminder,
    format_due_reminders_payload,
)


def test_reminder_persists_and_missed_downtime_sends_one_summary(db_session: Session) -> None:
    past = datetime.now(UTC) - timedelta(hours=2)
    r1 = create_reminder(db_session, title="Take break", due_at=past)
    r2 = create_reminder(db_session, title="Review PR", due_at=past + timedelta(minutes=15), recurrence="daily")

    due = collect_due_reminders(db_session)
    assert [r.id for r in due] == [r1.id, r2.id]

    text, markup = format_due_reminders_payload(due)
    assert "Missed reminders summary (2):" in text
    assert markup is None

    # Done on recurring reminder advances due_at instead of closing permanently
    updated = apply_reminder_action(db_session, reminder_id=r2.id, action="done")
    assert updated is not None
    assert updated.status == "scheduled"
    updated_due = updated.due_at if updated.due_at.tzinfo else updated.due_at.replace(tzinfo=UTC)
    assert updated_due > past

    # Done on one-off reminder marks it done
    done_one = apply_reminder_action(db_session, reminder_id=r1.id, action="done")
    assert done_one is not None
    assert done_one.status == "done"


def test_pressing_approve_twice_runs_only_once(db_session: Session) -> None:
    req = create_approval_request(
        db_session,
        action="calendar.event.invite",
        summary="Invite Bob to sync",
        exact_inputs={"summary": "Sync", "attendees": ["bob@example.com"]},
    )
    first_status, _ = resolve_approval(db_session, approval_id=req.id, decision="approve", resolved_by="telegram:1")
    second_status, _ = resolve_approval(db_session, approval_id=req.id, decision="approve", resolved_by="telegram:1")

    assert first_status == "approved"
    assert second_status == "already_resolved"


def test_expired_approval_does_nothing(db_session: Session) -> None:
    req = create_approval_request(
        db_session,
        action="gmail.send",
        summary="Send follow-up",
        exact_inputs={"to": "alice@example.com"},
        expires_in_minutes=1,
    )
    req.expires_at = datetime.now(UTC) - timedelta(minutes=5)
    db_session.commit()

    status_code, updated = resolve_approval(db_session, approval_id=req.id, decision="approve", resolved_by="telegram:1")
    assert status_code == "expired"
    assert updated is not None
    assert updated.status == "expired"


def test_calendar_clash_detection_and_two_free_slots() -> None:
    base = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    existing = [(base, base + timedelta(hours=2), "Deep work")]

    clashes = find_clashing_events(existing, base + timedelta(minutes=30), base + timedelta(hours=1, minutes=30))
    assert clashes == ["Deep work"]

    slots = suggest_two_free_slots(existing, desired_start=base, duration_minutes=60)
    assert len(slots) == 2
    assert slots[0][0] >= base + timedelta(hours=2)
    assert slots[1][0] >= slots[0][1]


@pytest.mark.asyncio
async def test_dry_run_calendar_write_is_logged_and_leaves_calendar_unchanged(db_session: Session) -> None:
    start = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
    end = start + timedelta(hours=2)

    result = await create_calendar_event_checked(
        db_session,
        idempotency_key="clipx-2026-12-26-1400",
        summary="ClipX focus block",
        start_at=start,
        end_at=end,
    )
    assert result["status"] == "dry_run"
    assert db_session.scalars(select(CalendarEventRecord)).all() == []

    logs = db_session.scalars(select(ActionLog)).all()
    assert any(log.action == "calendar.event.create_personal" and log.dry_run for log in logs)


@pytest.mark.asyncio
async def test_calendar_event_with_guests_requires_approval(db_session: Session) -> None:
    state = get_or_create_system_state(db_session)
    state.dry_run_mode = False
    db_session.commit()

    start = datetime(2026, 12, 26, 14, 0, tzinfo=UTC)
    result = await create_calendar_event_checked(
        db_session,
        idempotency_key="invite-sync-1",
        summary="Project Sync",
        start_at=start,
        end_at=start + timedelta(hours=1),
        attendees=["teammate@example.com"],
    )
    assert result["status"] == "pending_approval"
    approvals = db_session.scalars(select(ApprovalRequest)).all()
    assert len(approvals) == 1
    assert approvals[0].action == "calendar.event.invite"


def test_voice_note_replies_before_changing_anything(client: TestClient, mock_telegram_send) -> None:
    headers = {"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"}
    fake = CaptureExtraction(kind="reminder", title="Call designer", priority="high", due_iso="2026-12-26T10:00:00Z")

    with (
        patch("app.api.telegram.download_telegram_file", new_callable=AsyncMock, return_value=b"fake-ogg"),
        patch("app.api.telegram.transcribe_and_extract_voice_note", new_callable=AsyncMock, return_value=fake),
    ):
        res = client.post(
            "/webhooks/telegram",
            json={
                "update_id": 900,
                "message": {
                    "message_id": 900,
                    "from": {"id": 123456789, "is_bot": False, "first_name": "Owner"},
                    "chat": {"id": 123456789, "type": "private"},
                    "voice": {"file_id": "abc123", "duration": 5, "mime_type": "audio/ogg"},
                },
            },
            headers=headers,
        )
    assert res.status_code == 200
    assert res.json()["command"] == "voice_understood"
    sent_text = mock_telegram_send.call_args.args[1]
    assert "Call designer" in sent_text
    assert "before anything is changed" in sent_text
