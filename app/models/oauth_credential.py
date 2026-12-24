from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class OAuthCredential(Base, TimestampMixin):
    """Encrypted OAuth tokens (refresh tokens encrypted with Fernet before storage)."""

    __tablename__ = "oauth_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    encrypted_refresh_token: Mapped[str] = mapped_column(Text, nullable=False)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    account_email: Mapped[str] = mapped_column(String(200), nullable=False, default="")
