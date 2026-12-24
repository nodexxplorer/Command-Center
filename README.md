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

## Phase 2: Briefing and Capture (Implemented)

- **Database tables (`0002_phase2_briefing_capture`):** `projects`, `tasks`, `integrations`, `oauth_credentials`, `agent_runs`, and `model_usage`
- **Read-only GitHub client** (`app/services/github_client.py`): fetches open issues & PRs separately and filters `"pull_request"` entries out of `/issues` so nothing is counted twice
- **Read-only Google Calendar OAuth** (`app/services/google_calendar.py`, `app/api/auth.py`): `calendar.readonly` scope, single-use CSRF `state` verification, and Fernet-encrypted refresh token storage (`app/services/crypto.py`)
- **Quick capture with Undo:** plain-text messages use Gemini structured output (`app/services/gemini_client.py`), respect `DRY_RUN_MODE`, and reply with an owner-locked **Undo** button
- **No-Gemini Telegram commands:** `/tasks`, `/today`, and `/done <id>` work even if Gemini is unavailable
- **Daily morning briefing (07:00 `Africa/Lagos`):** idempotent once-per-day run via `agent_runs`, independent source fetches, Gemini top-3 ranking with plain-list fallback, and named source failures

### Telegram Commands

| Command | Description | Needs Gemini? |
|---|---|---|
| `/today` | Overdue and due-today tasks | No |
| `/tasks` | List open tasks | No |
| `/done <id>` | Mark a task done | No |
| `/briefing` | Trigger today's briefing manually (once per day) | Optional (falls back to plain list) |
| `<plain text>` | Quick capture into task, reminder, or note | Yes |
| `/status` | Check system state, kill switch, and dry-run flag | No |
| `/pause [reason]` | Enable kill switch | No |
| `/resume` | Disable kill switch | No |
| `/help` | Show command summary | No |

### Phase 2 Manual Setup Checklist

1. **GitHub (read-only):**
   - Go to GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   - Select only the repositories you want tracked and set **Issues: Read-only**, **Pull requests: Read-only**, and **Metadata: Read-only**.
   - Set `GITHUB_TOKEN` and `GITHUB_REPOS` (comma-separated `owner/repo` list) in `.env` and Render.
2. **Encryption key for Google refresh tokens:**
   ```bash
   python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
   Save the output as `GOOGLE_TOKEN_ENCRYPTION_KEY` in `.env` and Render.
3. **Google Calendar OAuth (read-only):**
   - In Google Cloud Console, enable the **Google Calendar API** and configure the OAuth consent screen.
   - Switch the OAuth app to **In production** before connecting so refresh tokens do not expire every 7 days.
   - Create an OAuth 2.0 Web Client with redirect URI `https://<your-render-url>/auth/google/callback` (and `http://localhost:8000/auth/google/callback` for local testing).
   - Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI` in `.env` and Render.
4. **Connect Calendar:**
   ```bash
   curl -H "Authorization: Bearer <INTERNAL_API_TOKEN>" https://<your-render-url>/auth/google/start
   ```
   Open the returned `auth_url` in your browser, approve read-only Calendar access, and confirm `/auth/google/callback` returns `{"status":"connected","provider":"google_calendar"}`.
5. **Verify the briefing:**
   - Send `/briefing` to your bot in Telegram (or wait for the 07:00 `Africa/Lagos` Celery Beat schedule).
   - Confirm running `/briefing` a second time on the same day reports it was already sent.

## Phase 3: Project Manager (Implemented)

- **Database changes (`0003_phase3_project_manager`):**
  - `project_repositories` (links each repo to a project using immutable numeric `github_repo_id`, so renamed repos stay linked)
  - `milestones` (project milestones with target dates)
  - `github_webhook_deliveries` (deduplicates repeated `X-GitHub-Delivery` IDs)
  - Added `progress_pct` & `last_activity_at` to `projects`
  - Upgraded `tasks(source, external_id)` to a **unique index** so syncs and webhooks never duplicate tasks
- **GitHub webhooks (`POST /webhooks/github`):** constant-time `X-Hub-Signature-256` HMAC verification, delivery-ID deduplication, handles `issues` (opened/closed/reopened), `pull_request` (opened/closed/merged), and `repository` (renamed), recalculates project progress automatically, and flags all GitHub content as `triggered_by_untrusted_content=True`
- **Scheduled jobs (Celery Beat):**
  - Nightly GitHub catch-up sync at **02:00 `Africa/Lagos`**
  - Weekly project report (done, stuck, next) on **Sundays at 18:00 `Africa/Lagos`**
- **Configurable insight thresholds:** `STALE_PR_DAYS` (default `7`) and `QUIET_PROJECT_DAYS` (default `14`)
- **New Telegram commands:** `/projects`, `/sync`, `/weekly`, `/changelog`

### Phase 3 Manual Setup Checklist

1. **Generate a GitHub webhook secret:**
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   Save it as `GITHUB_WEBHOOK_SECRET` in `.env` and Render.
2. **Optional threshold tuning:** Set `STALE_PR_DAYS` (default `7`) and `QUIET_PROJECT_DAYS` (default `14`) in `.env` / Render if you want different alert windows.
3. **Add webhook on each GitHub repo you want live-synced:**
   - Go to Repo → **Settings → Webhooks → Add webhook**.
   - **Payload URL:** `https://<your-render-url>/webhooks/github`
   - **Content type:** `application/json`
   - **Secret:** your `GITHUB_WEBHOOK_SECRET`
   - **Events:** select **Issues**, **Pull requests**, and **Repositories** (to catch renames).
4. **Run the first full sync:** Send `/sync` to your bot in Telegram, then check `/projects` to verify progress matches GitHub.
5. **Test insights:** Send `/weekly` for the done/stuck/next report and `/changelog` for recent merged PRs.




