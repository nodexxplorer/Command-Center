# Command Center

Private, Telegram-first personal assistant built in 7 phases. See [docs/STACK_AND_BLUEPRINT.md](docs/STACK_AND_BLUEPRINT.md) for the full architecture, security model, and phased plan.

## Phase 1: Foundation (Implemented)

- **FastAPI** API with `/health` (liveness) and `/ready` (DB + Redis + safety flags)
- **PostgreSQL + pgvector** ready (SQLAlchemy 2.x + **Alembic** migrations)
- **Redis + Celery worker + single Celery Beat scheduler** (heartbeat task)
- **Telegram webhook** (`POST /webhooks/telegram`) locked with:
  1. `X-Telegram-Bot-Api-Secret-Token` constant-time verification
  2. Strict numeric `TELEGRAM_OWNER_ID` lock (unauthorized senders are ignored & logged)
- **Single permission check gateway** (`app/services/permissions.py`) enforcing:
  - Block list & fail-closed default for unknown actions
  - Kill switch enforcement
  - External/untrusted content approval gate
  - Approval required for send, delete, invite, and infra changes
  - Dry-run mode (`DRY_RUN_MODE=true` default for the first two weeks)
- **Action log** (`action_logs` table) with automatic secret/email-body redaction
- **Kill switch** controllable via Telegram (`/pause [reason]`, `/resume`, `/status`) or internal API (`POST /api/v1/system/kill-switch`)
- **Docker Compose** (local stack with `pgvector/pgvector:pg16` + `redis:7-alpine`) & **Render Blueprint** (`render.yaml`)

## Quick Start (Local)

```bash
cp .env.example .env
# Edit .env with your dedicated TELEGRAM_BOT_TOKEN, TELEGRAM_OWNER_ID, TELEGRAM_WEBHOOK_SECRET, and GEMINI_API_KEY
docker compose up --build
```

Verify the stack:
```bash
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

## Running Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

## Phase 1 Manual Setup Checklist

1. Create a **new** Telegram bot via `@BotFather` and grab your numeric Telegram user ID (e.g. via `@userinfobot`).
2. Create a **new** Gemini API key with **billing enabled**.
3. Deploy `render.yaml` on Render and fill in the `sync: false` secrets.
4. Register the Telegram webhook:
   ```bash
   curl -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" \
     -H "Content-Type: application/json" \
     -d '{"url":"https://<your-render-url>/webhooks/telegram","secret_token":"<TELEGRAM_WEBHOOK_SECRET>"}'
   ```
5. Point an outside uptime monitor (e.g. UptimeRobot / Better Stack) at `https://<your-render-url>/health` (and optionally `/ready`).
6. Message `/status` to your bot from your account and verify it answers only you.


