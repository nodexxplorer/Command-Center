from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import consume_and_verify_state, register_oauth_state
from app.models.action_log import ActionLog
from app.models.oauth_credential import OAuthCredential
from app.models.task import Task
from app.services.briefing import run_daily_briefing
from app.services.crypto import decrypt_secret, encrypt_secret
from app.services.gemini_client import CaptureExtraction, GeminiError
from app.services.github_client import GitHubFetchError, filter_issues_excluding_prs
from app.services.google_calendar import save_google_refresh_token
from app.services.kill_switch import get_or_create_system_state
from app.services.task_service import create_task


def _make_update(user_id: int, text: str, update_id: int = 1) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user_id, "is_bot": False, "first_name": "Owner"},
            "chat": {"id": user_id, "type": "private"},
            "text": text,
        },
    }


def _make_callback(user_id: int, data: str, update_id: int = 10) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb-{update_id}",
            "from": {"id": user_id, "is_bot": False, "first_name": "Owner"},
            "data": data,
        },
    }


def test_github_issues_filter_excludes_prs() -> None:
    raw = [
        {"number": 1, "title": "Real issue", "html_url": "https://github.com/a/b/issues/1", "updated_at": ""},
        {
            "number": 2,
            "title": "Actually a PR",
            "html_url": "https://github.com/a/b/pull/2",
            "updated_at": "",
            "pull_request": {"url": "https://api.github.com/repos/a/b/pulls/2"},
        },
    ]
    filtered = filter_issues_excluding_prs(raw, "a/b")
    assert len(filtered) == 1
    assert filtered[0].number == 1
    assert filtered[0].kind == "issue"


def test_google_refresh_token_encrypted_at_rest(db_session: Session) -> None:
    raw_token = "1//0gSuperSecretRefreshToken"
    cred = save_google_refresh_token(db_session, refresh_token=raw_token, account_email="owner@example.com")
    assert cred.encrypted_refresh_token != raw_token
    assert decrypt_secret(cred.encrypted_refresh_token) == raw_token

    stored = db_session.scalar(select(OAuthCredential).where(OAuthCredential.provider == "google"))
    assert stored is not None
    assert stored.encrypted_refresh_token == encrypt_secret(raw_token) or decrypt_secret(stored.encrypted_refresh_token) == raw_token


def test_oauth_state_single_use_and_rejects_bad_state() -> None:
    register_oauth_state("good-state-123")
    assert consume_and_verify_state("wrong-state") is False
    assert consume_and_verify_state("good-state-123") is True
    # Replay must fail
    assert consume_and_verify_state("good-state-123") is False


@pytest.mark.asyncio
async def test_briefing_runs_once_per_day_idempotent(db_session: Session) -> None:
    with (
        patch("app.services.briefing.fetch_todays_calendar_events", new_callable=AsyncMock, return_value=[]),
        patch("app.services.briefing.fetch_open_github_items", new_callable=AsyncMock, return_value=([], [])),
        patch("app.services.briefing.send_telegram_message", new_callable=AsyncMock, return_value=True) as mock_send,
    ):
        first = await run_daily_briefing(db_session, date_str="2026-12-22")
        second = await run_daily_briefing(db_session, date_str="2026-12-22")

    assert first["status"] == "sent"
    assert "Nothing due today" in first["message"]
    assert second["status"] == "duplicate_skipped"
    assert mock_send.await_count == 1


@pytest.mark.asyncio
async def test_briefing_names_revoked_github_token_and_handles_empty_day(db_session: Session) -> None:
    with (
        patch("app.services.briefing.fetch_todays_calendar_events", new_callable=AsyncMock, return_value=[]),
        patch(
            "app.services.briefing.fetch_open_github_items",
            new_callable=AsyncMock,
            side_effect=GitHubFetchError("GitHub auth failed (401) — check or rotate token."),
        ),
        patch("app.services.briefing.send_telegram_message", new_callable=AsyncMock, return_value=True),
    ):
        result = await run_daily_briefing(db_session, date_str="2026-12-23")

    assert "GitHub:" in result["message"]
    assert "401" in result["message"]
    assert "Nothing due today" in result["message"]


@pytest.mark.asyncio
async def test_briefing_falls_back_to_plain_list_when_gemini_fails(db_session: Session) -> None:
    create_task(
        db_session,
        title="Review ClipX PR",
        due_at=datetime.now(UTC) - timedelta(days=1),
    )
    with (
        patch("app.services.briefing.fetch_todays_calendar_events", new_callable=AsyncMock, return_value=[]),
        patch("app.services.briefing.fetch_open_github_items", new_callable=AsyncMock, return_value=([], [])),
        patch(
            "app.services.briefing.rank_morning_briefing",
            new_callable=AsyncMock,
            side_effect=GeminiError("quota exceeded"),
        ),
        patch("app.services.briefing.send_telegram_message", new_callable=AsyncMock, return_value=True),
    ):
        result = await run_daily_briefing(db_session, date_str="2026-12-24")

    assert "Review ClipX PR" in result["message"]
    assert "Overdue tasks" in result["message"]


def test_tasks_today_done_work_without_gemini(
    client: TestClient,
    db_session: Session,
    mock_telegram_send,
) -> None:
    t = create_task(db_session, title="Ship Phase 2", due_at=datetime.now(UTC))
    headers = {"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"}

    res = client.post("/webhooks/telegram", json=_make_update(123456789, "/tasks", 1), headers=headers)
    assert res.status_code == 200
    assert "Ship Phase 2" in mock_telegram_send.call_args.args[1]

    res = client.post("/webhooks/telegram", json=_make_update(123456789, "/today", 2), headers=headers)
    assert res.status_code == 200
    assert "Ship Phase 2" in mock_telegram_send.call_args.args[1]

    res = client.post("/webhooks/telegram", json=_make_update(123456789, f"/done {t.id}", 3), headers=headers)
    assert res.status_code == 200
    db_session.refresh(t)
    assert t.status == "done"


def test_quick_capture_saves_with_undo_and_supports_undo_callback(
    client: TestClient,
    db_session: Session,
    mock_telegram_send,
) -> None:
    state = get_or_create_system_state(db_session)
    state.dry_run_mode = False
    db_session.commit()

    headers = {"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"}
    fake_capture = CaptureExtraction(kind="reminder", title="Review ClipX PR", priority="high")

    with (
        patch("app.api.telegram.extract_quick_capture", new_callable=AsyncMock, return_value=fake_capture),
        patch("app.api.telegram.answer_callback_query", new_callable=AsyncMock, return_value=True) as mock_ack,
    ):
        res = client.post(
            "/webhooks/telegram",
            json=_make_update(123456789, "remind me to review the ClipX pull request on Friday", 10),
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["command"] == "capture_saved"
        saved = db_session.scalar(select(Task))
        assert saved is not None
        assert saved.title == "Review ClipX PR"

        reply_markup = mock_telegram_send.call_args.kwargs["reply_markup"]
        callback_data = reply_markup["inline_keyboard"][0][0]["callback_data"]
        assert callback_data == f"undo:{saved.id}"

        # Unauthorized callback is ignored and logged
        unauth = client.post(
            "/webhooks/telegram",
            json=_make_callback(999999999, callback_data, 11),
            headers=headers,
        )
        assert unauth.json()["status"] == "ignored"
        assert db_session.get(Task, saved.id) is not None

        # Owner Undo deletes the task
        undo_res = client.post(
            "/webhooks/telegram",
            json=_make_callback(123456789, callback_data, 12),
            headers=headers,
        )
        assert undo_res.status_code == 200
        assert db_session.get(Task, saved.id) is None
        mock_ack.assert_awaited()

    logs = db_session.scalars(select(ActionLog)).all()
    assert any(log.action == "telegram.callback.unauthorized" for log in logs)
