import logging

import redis
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.schemas.health import HealthResponse, ReadinessResponse
from app.services.kill_switch import get_or_create_system_state

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


def check_redis(redis_url: str) -> bool:
    try:
        client = redis.Redis.from_url(redis_url, socket_connect_timeout=2, socket_timeout=2)
        return bool(client.ping())
    except Exception as exc:
        logger.warning("Redis readiness check failed: %s", exc)
        return False


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Lightweight liveness check for Render and outside uptime monitors."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.environment,
    )


@router.get("/ready", response_model=ReadinessResponse)
def readiness_check(
    response: Response,
    db: Session = Depends(get_db),
) -> ReadinessResponse:
    """Deep readiness check verifying database, Redis, and safety flags."""
    settings = get_settings()
    db_ok = False
    kill_switch_enabled = False
    dry_run_mode = settings.dry_run_mode

    try:
        db.execute(text("SELECT 1"))
        state = get_or_create_system_state(db)
        kill_switch_enabled = state.kill_switch_enabled
        dry_run_mode = state.dry_run_mode
        db_ok = True
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", exc)

    redis_ok = check_redis(settings.redis_url)
    all_ok = db_ok and redis_ok

    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        database="ok" if db_ok else "error",
        redis="ok" if redis_ok else "error",
        kill_switch_enabled=kill_switch_enabled,
        dry_run_mode=dry_run_mode,
    )
