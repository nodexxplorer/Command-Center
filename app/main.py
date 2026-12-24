from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.dashboard import router as dashboard_router
from app.api.github import router as github_router
from app.api.health import router as health_router
from app.api.jobs import router as jobs_router
from app.api.memories import router as memories_router
from app.api.system import router as system_router
from app.api.telegram import router as telegram_router
from app.config import get_settings
from app.logging_config import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/docs" if not settings.is_production else None,
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    app.include_router(health_router)
    app.include_router(telegram_router)
    app.include_router(github_router)
    app.include_router(system_router)
    app.include_router(jobs_router)
    app.include_router(memories_router)
    app.include_router(dashboard_router)
    app.include_router(auth_router)
    return app


app = create_app()
