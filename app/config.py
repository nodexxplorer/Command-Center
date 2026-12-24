from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App runtime
    app_name: str = "Command Center"
    environment: Literal["development", "staging", "production", "test"] = "development"
    log_level: str = "INFO"
    timezone: str = "Africa/Lagos"

    # Safety & control flags
    dry_run_mode: bool = True
    kill_switch_default: bool = False
    approval_expiry_minutes: int = Field(default=60, ge=1, le=1440)

    # API & security
    cors_allowed_origins: str = "http://localhost:3000"
    internal_api_token: str = ""

    # Database & Redis
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/command_center"
    redis_url: str = "redis://localhost:6379/0"

    # Telegram
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    telegram_owner_id: int = 0

    # Gemini (dedicated key with billing enabled)
    gemini_api_key: str = ""
    gemini_fast_model: str = "gemini-2.5-flash"
    gemini_strong_model: str = "gemini-2.5-pro"
    gemini_embedding_model: str = "text-embedding-004"
    gemini_embedding_dimensions: int = Field(default=768, ge=128, le=3072)

    # Phase 2: GitHub (read-only fine-grained token)
    github_token: str = ""
    github_repos: str = ""  # comma-separated owner/repo list

    # Phase 3: Project Manager (GitHub webhooks + configurable insight thresholds)
    github_webhook_secret: str = ""
    stale_pr_days: int = Field(default=7, ge=1, le=90)
    quiet_project_days: int = Field(default=14, ge=1, le=180)

    # Phase 7: Dashboard single-owner authentication
    dashboard_password_hash: str = ""  # pbkdf2_sha256$<salt_hex>$<hash_hex>
    dashboard_totp_secret: str = ""  # Base32 secret for RFC 6238 one-time codes
    dashboard_session_hours: int = Field(default=24, ge=1, le=720)
    dashboard_cookie_secure: bool = True

    # Phase 2: Google OAuth (read-only Calendar)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/google/callback"
    google_token_encryption_key: str = ""  # Fernet key (base64 32 bytes)

    @property
    def github_repos_list(self) -> list[str]:
        return [r.strip() for r in self.github_repos.split(",") if r.strip()]

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Render supplies postgres:// or postgresql://; coerce to psycopg v3 driver."""
        if not isinstance(value, str):
            return value
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg://", 1)
        if value.startswith("postgresql://") and "+psycopg" not in value:
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
