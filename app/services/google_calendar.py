from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
import secrets
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.integration import Integration
from app.models.oauth_credential import OAuthCredential
from app.services.crypto import decrypt_secret, encrypt_secret

GOOGLE_CALENDAR_READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
GOOGLE_CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
GMAIL_MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


class CalendarFetchError(RuntimeError):
    pass


@dataclass(frozen=True)
class CalendarEvent:
    event_id: str
    summary: str
    start: str
    end: str


def build_google_auth_url(
    state: str | None = None,
    *,
    include_write: bool = False,
    include_gmail: bool = False,
) -> tuple[str, str]:
    settings = get_settings()
    if not settings.google_client_id:
        raise CalendarFetchError("GOOGLE_CLIENT_ID is not configured.")
    oauth_state = state or secrets.token_urlsafe(32)
    scopes = [GOOGLE_CALENDAR_READONLY_SCOPE]
    if include_write:
        scopes.append(GOOGLE_CALENDAR_EVENTS_SCOPE)
    if include_gmail:
        scopes.append(GMAIL_MODIFY_SCOPE)
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "state": oauth_state,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}", oauth_state


def save_google_refresh_token(
    db: Session,
    *,
    refresh_token: str,
    scopes: str = GOOGLE_CALENDAR_READONLY_SCOPE,
    account_email: str = "",
) -> OAuthCredential:
    encrypted = encrypt_secret(refresh_token)
    cred = db.query(OAuthCredential).filter_by(provider="google").first()
    if cred is None:
        cred = OAuthCredential(
            provider="google",
            scopes=scopes,
            encrypted_refresh_token=encrypted,
            account_email=account_email,
        )
        db.add(cred)
    else:
        cred.scopes = scopes
        cred.encrypted_refresh_token = encrypted
        cred.account_email = account_email

    integration = db.query(Integration).filter_by(provider="google_calendar").first()
    if integration is None:
        integration = Integration(
            provider="google_calendar",
            enabled=True,
            status="connected",
            last_error="",
        )
        db.add(integration)
    else:
        integration.status = "connected"
        integration.last_error = ""

    db.commit()
    db.refresh(cred)
    return cred


async def exchange_code_for_tokens(code: str) -> dict:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        resp.raise_for_status()
        return resp.json()


async def _refresh_access_token(refresh_token: str) -> str:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "refresh_token": refresh_token,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code in (400, 401):
            raise CalendarFetchError("Google refresh token rejected — reconnect Google Calendar.")
        resp.raise_for_status()
        return str(resp.json()["access_token"])


async def fetch_todays_calendar_events(db: Session) -> list[CalendarEvent]:
    cred = db.query(OAuthCredential).filter_by(provider="google").first()
    if cred is None:
        raise CalendarFetchError("Google Calendar is not connected.")

    refresh_token = decrypt_secret(cred.encrypted_refresh_token)
    access_token = await _refresh_access_token(refresh_token)

    tz = ZoneInfo(get_settings().timezone)
    today = datetime.now(tz).date()
    start_dt = datetime.combine(today, time.min, tzinfo=tz).astimezone(UTC)
    end_dt = (datetime.combine(today, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(UTC)

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            GOOGLE_EVENTS_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            params={
                "timeMin": start_dt.isoformat(),
                "timeMax": end_dt.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 25,
            },
        )
        if resp.status_code in (401, 403):
            raise CalendarFetchError(f"Google Calendar auth failed ({resp.status_code}).")
        resp.raise_for_status()
        data = resp.json()

    events: list[CalendarEvent] = []
    for item in data.get("items", []):
        start = item.get("start", {}).get("dateTime") or item.get("start", {}).get("date") or ""
        end = item.get("end", {}).get("dateTime") or item.get("end", {}).get("date") or ""
        events.append(
            CalendarEvent(
                event_id=str(item.get("id", "")),
                summary=str(item.get("summary", "(No title)")).strip(),
                start=start,
                end=end,
            )
        )
    return events
