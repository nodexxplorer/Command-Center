from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.services.kill_switch import set_kill_switch


def test_jobs_endpoints_require_internal_token(client: TestClient) -> None:
    for path in (
        "/api/v1/jobs/briefing",
        "/api/v1/jobs/github-sync",
        "/api/v1/jobs/weekly-report",
        "/api/v1/jobs/reminders",
    ):
        assert client.post(path).status_code == 401


def test_jobs_endpoints_respect_kill_switch(client: TestClient, db_session: Session) -> None:
    set_kill_switch(db_session, enabled=True, actor="owner", reason="paused")
    headers = {"Authorization": "Bearer test-internal-token"}

    for path in (
        "/api/v1/jobs/briefing",
        "/api/v1/jobs/github-sync",
        "/api/v1/jobs/weekly-report",
        "/api/v1/jobs/reminders",
    ):
        res = client.post(path, headers=headers)
        assert res.status_code == 200
        assert res.json()["status"] == "paused"


def test_jobs_briefing_and_reminders_trigger(client: TestClient) -> None:
    headers = {"Authorization": "Bearer test-internal-token"}

    with patch(
        "app.api.jobs.run_daily_briefing",
        new_callable=AsyncMock,
        return_value={"status": "sent", "idempotency_key": "morning_briefing:2026-12-24"},
    ):
        res = client.post("/api/v1/jobs/briefing", headers=headers)
        assert res.status_code == 200
        assert res.json()["status"] == "sent"

    rem_res = client.post("/api/v1/jobs/reminders", headers=headers)
    assert rem_res.status_code == 200
    assert rem_res.json()["status"] == "none"
