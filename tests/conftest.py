import os
from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Ensure test settings are loaded before importing app modules
os.environ["ENVIRONMENT"] = "test"
os.environ["DATABASE_URL"] = "sqlite:///./test_command_center.db"
os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test-webhook-secret"
os.environ["TELEGRAM_OWNER_ID"] = "123456789"
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token"
os.environ["DRY_RUN_MODE"] = "true"
os.environ["GOOGLE_TOKEN_ENCRYPTION_KEY"] = "ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg="
os.environ["GITHUB_WEBHOOK_SECRET"] = "test-github-webhook-secret"

from app.config import get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402, F401
    ActionLog,
    AgentRun,
    ApprovalRequest,
    AuthSession,
    CalendarEventRecord,
    EmailDraft,
    EmailMessage,
    GitHubWebhookDelivery,
    Integration,
    Memory,
    MemoryChunk,
    Milestone,
    ModelUsage,
    OAuthCredential,
    Project,
    ProjectRepository,
    Reminder,
    SystemState,
    Task,
)


TEST_ENGINE = create_engine(
    "sqlite:///./test_command_center.db",
    connect_args={"check_same_thread": False},
    future=True,
)
TestingSessionLocal = sessionmaker(bind=TEST_ENGINE, autoflush=False, autocommit=False)


@pytest.fixture(autouse=True)
def reset_database() -> Generator[None, None, None]:
    get_settings.cache_clear()
    Base.metadata.drop_all(bind=TEST_ENGINE)
    Base.metadata.create_all(bind=TEST_ENGINE)
    yield
    Base.metadata.drop_all(bind=TEST_ENGINE)


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def mock_telegram_send():
    with patch(
        "app.api.telegram.send_telegram_message",
        new_callable=AsyncMock,
        return_value=True,
    ) as mock_fn:
        yield mock_fn
