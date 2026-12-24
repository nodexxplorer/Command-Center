import base64
from pathlib import Path
import secrets
import time

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.services.approval_service import create_approval_request, resolve_approval
from app.services.dashboard_auth import _FAILED_LOGINS, _totp_code, hash_password
from app.services.kill_switch import is_kill_switch_enabled


def _configure_dashboard_auth(monkeypatch) -> tuple[str, str]:
    password = "CorrectHorseBatteryStaple!99"
    totp_secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    monkeypatch.setenv("DASHBOARD_PASSWORD_HASH", hash_password(password))
    monkeypatch.setenv("DASHBOARD_TOTP_SECRET", totp_secret)
    monkeypatch.setenv("DASHBOARD_COOKIE_SECURE", "false")
    get_settings.cache_clear()
    _FAILED_LOGINS.clear()
    return password, totp_secret


def test_every_dashboard_route_refuses_unauthenticated_visitor(client: TestClient) -> None:
    for path in (
        "/api/v1/dashboard/me",
        "/api/v1/dashboard/overview",
        "/api/v1/dashboard/projects",
        "/api/v1/dashboard/secretary",
        "/api/v1/dashboard/brain",
        "/api/v1/dashboard/email",
        "/api/v1/dashboard/activity",
        "/api/v1/dashboard/settings",
    ):
        assert client.get(path).status_code == 401


def test_dashboard_login_csrf_approval_disables_telegram_and_kill_switch(
    client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    password, totp_secret = _configure_dashboard_auth(monkeypatch)
    code = _totp_code(totp_secret, int(time.time() // 30))

    # Wrong code rejected
    bad = client.post(
        "/api/v1/dashboard/login",
        json={"password": password, "totp_code": "000000"},
    )
    assert bad.status_code == 401

    # Valid password + TOTP succeeds and sets HttpOnly cookie
    login = client.post(
        "/api/v1/dashboard/login",
        json={"password": password, "totp_code": code},
    )
    assert login.status_code == 200
    assert "httponly" in login.headers.get("set-cookie", "").lower()
    csrf = login.json()["csrf_token"]

    req = create_approval_request(
        db_session,
        action="calendar.event.invite",
        summary="Invite Alice",
        exact_inputs={"summary": "Call", "attendees": ["alice@example.com"]},
    )

    # State-changing request without CSRF is blocked
    no_csrf = client.post(f"/api/v1/dashboard/approvals/{req.id}/approve")
    assert no_csrf.status_code == 403

    # Approving on dashboard succeeds...
    ok = client.post(
        f"/api/v1/dashboard/approvals/{req.id}/approve",
        headers={"X-CSRF-Token": csrf},
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved"

    # ...and immediately disables the Telegram Approve button!
    tg_status, _ = resolve_approval(
        db_session,
        approval_id=req.id,
        decision="approve",
        resolved_by="telegram:123456789",
    )
    assert tg_status == "already_resolved"

    # Kill switch from dashboard stops scheduled/queued actions
    ks = client.patch(
        "/api/v1/dashboard/settings",
        json={"kill_switch_enabled": True, "pause_reason": "test pause"},
        headers={"X-CSRF-Token": csrf},
    )
    assert ks.status_code == 200
    assert is_kill_switch_enabled(db_session) is True


def test_dashboard_email_page_never_renders_html() -> None:
    email_page = Path("dashboard/src/app/email/page.tsx").read_text(encoding="utf-8")
    assert "dangerouslySetInnerHTML" not in email_page
    assert "innerHTML" not in email_page
