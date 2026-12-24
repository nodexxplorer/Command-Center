import base64
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import secrets
import struct
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.auth_session import AuthSession

SESSION_COOKIE_NAME = "cc_session"
_MAX_LOGIN_ATTEMPTS = 5
_RATE_WINDOW_SECONDS = 300  # 5 minutes
_FAILED_LOGINS: dict[str, deque[float]] = defaultdict(deque)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def hash_password(password: str, *, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 260_000)
    return f"pbkdf2_sha256${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not password:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    expected = hash_password(password, salt_hex=parts[1])
    return hmac.compare_digest(expected, stored_hash)


def _totp_code(secret_b32: str, counter: int) -> str:
    padded = secret_b32.strip().upper().replace(" ", "")
    padding = "=" * ((8 - len(padded) % 8) % 8)
    key = base64.b32decode(padded + padding, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def verify_totp(code: str, secret_b32: str, *, window: int = 1, now_ts: int | None = None) -> bool:
    """RFC 6238 TOTP check allowing +/- 1 time step (30s) for clock drift."""
    clean = (code or "").strip()
    if not secret_b32 or not clean.isdigit() or len(clean) != 6:
        return False
    step = int((now_ts if now_ts is not None else time.time()) // 30)
    for delta in range(-window, window + 1):
        if hmac.compare_digest(_totp_code(secret_b32, step + delta), clean):
            return True
    return False


def is_rate_limited(client_key: str) -> bool:
    now = time.monotonic()
    bucket = _FAILED_LOGINS[client_key]
    while bucket and (now - bucket[0]) > _RATE_WINDOW_SECONDS:
        bucket.popleft()
    return len(bucket) >= _MAX_LOGIN_ATTEMPTS


def record_failed_login(client_key: str) -> None:
    _FAILED_LOGINS[client_key].append(time.monotonic())


def clear_failed_logins(client_key: str) -> None:
    _FAILED_LOGINS.pop(client_key, None)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_session(db: Session) -> tuple[str, AuthSession]:
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    ttl = timedelta(hours=get_settings().dashboard_session_hours)
    now = datetime.now(UTC)
    session = AuthSession(
        token_hash=_hash_token(raw_token),
        csrf_token=csrf_token,
        expires_at=now + ttl,
        created_at=now,
        last_seen_at=now,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return raw_token, session


def get_valid_session(db: Session, raw_token: str | None) -> AuthSession | None:
    if not raw_token:
        return None
    digest = _hash_token(raw_token)
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == digest))
    if session is None:
        return None
    if _as_utc(session.expires_at) <= datetime.now(UTC):
        db.delete(session)
        db.commit()
        return None
    session.last_seen_at = datetime.now(UTC)
    db.commit()
    return session


def revoke_session(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    digest = _hash_token(raw_token)
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == digest))
    if session is not None:
        db.delete(session)
        db.commit()
