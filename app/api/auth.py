from datetime import UTC, datetime, timedelta
import hmac
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.system import require_internal_token
from app.db.session import get_db
from app.services.google_calendar import (
    CalendarFetchError,
    GMAIL_MODIFY_SCOPE,
    GOOGLE_CALENDAR_EVENTS_SCOPE,
    GOOGLE_CALENDAR_READONLY_SCOPE,
    build_google_auth_url,
    exchange_code_for_tokens,
    save_google_refresh_token,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

# In-memory single-process OAuth state store with 10-minute TTL (move to Redis when scaling >1 web worker).
_PENDING_STATES: dict[str, datetime] = {}
_STATE_TTL = timedelta(minutes=10)


def register_oauth_state(state: str) -> None:
    now = datetime.now(UTC)
    expired = [k for k, exp in _PENDING_STATES.items() if exp < now]
    for key in expired:
        _PENDING_STATES.pop(key, None)
    _PENDING_STATES[state] = now + _STATE_TTL


def consume_and_verify_state(provided_state: str | None) -> bool:
    if not provided_state:
        return False
    now = datetime.now(UTC)
    matched_key: str | None = None
    for stored_state, expires_at in list(_PENDING_STATES.items()):
        if expires_at < now:
            _PENDING_STATES.pop(stored_state, None)
            continue
        if hmac.compare_digest(stored_state, provided_state):
            matched_key = stored_state
    if matched_key is None:
        return False
    _PENDING_STATES.pop(matched_key, None)
    return True


@router.get("/google/start", dependencies=[Depends(require_internal_token)])
def google_oauth_start(
    write: bool = Query(default=False),
    gmail: bool = Query(default=False),
) -> dict[str, str]:
    """Generate a Google OAuth consent URL and store its CSRF state.

    Pass ?write=true for calendar.events (Phase 4) and ?gmail=true for gmail.modify (Phase 6).
    """
    try:
        auth_url, state = build_google_auth_url(include_write=write, include_gmail=gmail)
    except CalendarFetchError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    register_oauth_state(state)
    scopes = [GOOGLE_CALENDAR_READONLY_SCOPE]
    if write:
        scopes.append(GOOGLE_CALENDAR_EVENTS_SCOPE)
    if gmail:
        scopes.append(GMAIL_MODIFY_SCOPE)
    return {"auth_url": auth_url, "scope": " ".join(scopes)}


@router.get("/google/callback")
async def google_oauth_callback(
    code: str = Query(...),
    state: str = Query(...),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Handle Google OAuth return: verify state, exchange code, encrypt & store refresh token."""
    if not consume_and_verify_state(state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state parameter.",
        )

    tokens = await exchange_code_for_tokens(code)
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google did not return a refresh_token. Ensure prompt=consent and access_type=offline.",
        )

    save_google_refresh_token(
        db,
        refresh_token=refresh_token,
        scopes=str(tokens.get("scope", GOOGLE_CALENDAR_READONLY_SCOPE)),
    )
    return {"status": "connected", "provider": "google_calendar"}
