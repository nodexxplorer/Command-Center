from celery import Celery
from celery.schedules import crontab

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "command_center",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # IMPORTANT: Run strictly ONE Celery Beat scheduler instance in production.
    # Running two Beat instances will fire every scheduled reminder/briefing twice.
    beat_schedule={
        "worker-heartbeat-every-5-minutes": {
            "task": "app.worker.tasks.heartbeat",
            "schedule": crontab(minute="*/5"),
        },
        "morning-briefing-daily-0700": {
            "task": "app.worker.tasks.send_morning_briefing",
            "schedule": crontab(hour=7, minute=0),
        },
        "nightly-github-sync-0200": {
            "task": "app.worker.tasks.nightly_github_sync",
            "schedule": crontab(hour=2, minute=0),
        },
        "weekly-project-report-sun-1800": {
            "task": "app.worker.tasks.send_weekly_report",
            "schedule": crontab(day_of_week=0, hour=18, minute=0),
        },
        "check-due-reminders-every-minute": {
            "task": "app.worker.tasks.dispatch_due_reminders",
            "schedule": crontab(minute="*"),
        },
    },
)
