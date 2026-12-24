from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.action_log import ActionLog
from app.services.kill_switch import is_kill_switch_enabled


def _make_update(user_id: int, text: str, update_id: int = 1) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user_id, "is_bot": False, "first_name": "Tester"},
            "chat": {"id": user_id, "type": "private"},
            "text": text,
        },
    }


def test_webhook_rejects_bad_secret(client: TestClient) -> None:
    response = client.post(
        "/webhooks/telegram",
        json=_make_update(123456789, "/status"),
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
    )
    assert response.status_code == 403


def test_webhook_ignores_unauthorized_user(
    client: TestClient,
    db_session: Session,
    mock_telegram_send,
) -> None:
    response = client.post(
        "/webhooks/telegram",
        json=_make_update(999999999, "/status"),
        headers={"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ignored"
    mock_telegram_send.assert_not_awaited()

    logs = db_session.scalars(select(ActionLog)).all()
    assert len(logs) == 1
    assert logs[0].action == "telegram.webhook.unauthorized"
    assert logs[0].decision == "deny"


def test_webhook_owner_status_pause_resume(
    client: TestClient,
    db_session: Session,
    mock_telegram_send,
) -> None:
    headers = {"X-Telegram-Bot-Api-Secret-Token": "test-webhook-secret"}

    res = client.post("/webhooks/telegram", json=_make_update(123456789, "/status", 1), headers=headers)
    assert res.status_code == 200
    assert res.json()["command"] == "/status"
    mock_telegram_send.assert_awaited()

    res = client.post(
        "/webhooks/telegram",
        json=_make_update(123456789, "/pause going offline", 2),
        headers=headers,
    )
    assert res.status_code == 200
    assert is_kill_switch_enabled(db_session) is True

    res = client.post("/webhooks/telegram", json=_make_update(123456789, "/resume", 3), headers=headers)
    assert res.status_code == 200
    assert is_kill_switch_enabled(db_session) is False
