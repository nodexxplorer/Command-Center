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

## Phase 4: Personal Secretary (Implemented)

- **Database tables (`0004_phase4_personal_secretary`):**
  - `approval_requests` (action, exact inputs, status, expiry — single-use owner approval)
  - `reminders` (one-off and recurring reminders stored in UTC, shown in `Africa/Lagos`)
  - `calendar_events` (stores `google_event_id` with unique `idempotency_key` so retries never duplicate events)
- **Calendar writes (`app/services/calendar_write.py`):** clash detection with **2 free slot suggestions**, dry-run logging that leaves the calendar unchanged, and mandatory approval for any event inviting guests (`calendar.event.invite`)
- **Reminders (`app/services/reminder_service.py`):** checked every minute by Celery Beat (`check-due-reminders-every-minute`), inline **Done**, **Snooze 1 hour**, and **Tomorrow** buttons, and a **single summary** of missed reminders after downtime instead of a flood
- **Approvals (`app/services/approval_service.py`):** Telegram **Approve** / **Reject** buttons (`approve:<id>`, `reject:<id>`) locked to `TELEGRAM_OWNER_ID`, executed at most once, expired requests do nothing
- **Voice notes:** Telegram `voice`/`audio` messages are downloaded and transcribed/structured by Gemini, replying with what was understood **before** anything is changed

### Phase 4 Manual Setup Checklist

1. **Widen Google Calendar scope (when ready for writes):** add `https://www.googleapis.com/auth/calendar.events` to your Google OAuth consent screen and reconnect Calendar.
2. **Keep `DRY_RUN_MODE=true` for two weeks:** verify every proposed calendar write appears cleanly in `action_logs` without touching your real calendar before flipping it off.
3. **Run strictly ONE Celery Beat scheduler:** two Beat instances will fire every reminder twice.
4. **Test reminders & approvals:** confirm reminders survive a worker restart, pressing **Approve** twice executes only once, and an expired approval does nothing.

## Free-Tier Deployment (Supabase + Render Free + External Cron)

If you want to run Command Center at **\$0/month**, [render.yaml](render.yaml) is configured for **one Render Free Web Service** backed by **Supabase** (PostgreSQL + `pgvector`) and **external cron** instead of paid Celery worker services.

1. **Create Supabase database:**
   - Create a new project on Supabase.
   - Under **Connect → Session pooler** (port **`5432`**), copy the IPv4-compatible PostgreSQL URI.
   - Use it as `DATABASE_URL` (the app auto-converts `postgresql://` → `postgresql+psycopg://`).
2. **Deploy to Render Free:**
   - Push your repo to GitHub.
   - In Render, click **New → Blueprint** and select `Command-Center` (uses `plan: free` web service `command-center-api`).
   - Fill in `DATABASE_URL` (Supabase Session pooler), `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_ID`, `GEMINI_API_KEY`, `GITHUB_TOKEN`, `GITHUB_REPOS`, and Google OAuth values.
   - Render runs `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT` on boot.
3. **Register Telegram webhook & uptime monitor:**
   - Run `setWebhook` pointing at `https://<your-render-url>/webhooks/telegram`.
   - Point UptimeRobot or Better Stack at `https://<your-render-url>/health` (every 10 min keeps the free instance warm).
4. **Schedule jobs via GitHub Actions or `cron-job.org`:**
   - In GitHub repo **Settings → Secrets and variables → Actions**, add:
     - `API_BASE_URL` = `https://<your-render-url>` (no trailing slash)
     - `INTERNAL_API_TOKEN` = same value as on Render
   - [.github/workflows/scheduled-jobs.yml](.github/workflows/scheduled-jobs.yml) automatically triggers:
     - `POST /api/v1/jobs/briefing` at `07:00 Africa/Lagos` (`06:00 UTC`)
     - `POST /api/v1/jobs/github-sync` at `02:00 Africa/Lagos` (`01:00 UTC`)
     - `POST /api/v1/jobs/weekly-report` on Sundays at `18:00 Africa/Lagos` (`17:00 UTC`)
   - For Phase 4 minute-by-minute reminders, point a free **cron-job.org** job at `POST /api/v1/jobs/reminders` with header `Authorization: Bearer <INTERNAL_API_TOKEN>`.

## Phase 5: Second Brain (Implemented)

- **Database & `pgvector` (`0005_phase5_second_brain`):**
  - Enables `CREATE EXTENSION IF NOT EXISTS vector` on PostgreSQL/Supabase and adds a native `vector(768)` column on `memory_chunks` (portable `embedding_json` keeps SQLite tests fast).
  - Adds `memories` (SHA-256 `content_hash` unique constraint to skip exact duplicates, `is_external_content` flag for links/PDFs) and `memory_chunks` (records `embedding_model` and `embedding_dimensions=768`).
- **Safety & Chunking (`app/services/second_brain.py`):**
  - Refuses to store passwords, API keys, and tokens (`SecretDetectedError`).
  - Splits long documents into overlapping chunks preferring markdown headings and paragraph breaks.
- **Hybrid Search & Upkeep:**
  - Combines cosine similarity and keyword overlap, passes only the best few chunks to Gemini, cites source and date, and replies **`I don't have that.`** when nothing matches well.
  - Supports deleting a memory and all of its chunks (`ON DELETE CASCADE`) so a deleted memory never appears again.
  - Near-duplicate merge suggestions create pending `approval_requests` (`action="memory.merge"`) and wait for owner approval.
- **Telegram Commands:** `/remember <text>`, `/ask <question>`, `/memories`, `/forget <id>`.
- **API Endpoints (`INTERNAL_API_TOKEN`):** `GET /api/v1/memories`, `POST /api/v1/memories`, `POST /api/v1/memories/ask`, `DELETE /api/v1/memories/{id}`.

### Phase 5 Manual Setup Checklist

1. Confirm `GEMINI_EMBEDDING_MODEL=text-embedding-004` (or an available embedding model from your key) and `GEMINI_EMBEDDING_DIMENSIONS=768` in Render → **Environment**.
2. Push so Render runs `alembic upgrade head` (enables `pgvector` on Supabase and creates `memories` + `memory_chunks`).
3. Test in Telegram:
   - `/remember I chose Supabase because it includes pgvector on the free tier`
   - `/ask Why did I choose Supabase?` (should cite source + date)
   - `/ask What is my favorite color?` (should reply `I don't have that.`)
   - `/remember api_key=sk-1234567890abcdefghijklmnop` (should refuse to store!)
   - `/forget <id>` and re-ask (should reply `I don't have that.`)

## Phase 6: Email Manager (Implemented)

- **Database tables (`0006_phase6_email_manager`):**
  - `email_messages`: stores **summaries and metadata only** (never raw email bodies or attachments), deduplicated on unique `gmail_message_id`.
  - `email_drafts`: binds approval to an exact SHA-256 hash of `(recipient, subject, body)`. Editing a draft after approval invalidates `approved_hash` and forces re-approval.
- **Safety (`app/services/email_manager.py`):**
  - Rule-based filter skips newsletters and automated mail (`List-Unsubscribe`, `noreply@`, `Auto-Submitted`) **before** calling Gemini.
  - HTML comments and hidden blocks (`display:none`, `visibility:hidden`) are stripped before triage.
  - Reader model has **no tools** and returns structured fields only.
  - Any action proposed from email content goes through `evaluate_action(..., triggered_by_untrusted_content=True)`.
  - `gmail.delete` remains permanently blocked in `app/services/permissions.py`.
  - Never logs email bodies.
- **Gmail sync & commands:**
  - `GET /auth/google/start?write=true&gmail=true` requests `gmail.modify` scope.
  - `POST /api/v1/jobs/gmail-sync` syncs incrementally via `historyId` (falls back to 30-day sync on HTTP 404).
  - `/inbox` in Telegram lists emails needing reply and threads unanswered for 3+ days.

### Phase 6 Manual Setup Checklist

1. Enable **Gmail API** in Google Cloud Console and add `https://www.googleapis.com/auth/gmail.modify` to your OAuth consent screen (*restricted scope — expect Google's unverified-app warning for personal use*).
2. Keep Gemini billing on before the first sync.
3. Reconnect Google with Gmail access:
   ```bash
   curl -H "Authorization: Bearer <INTERNAL_API_TOKEN>" "https://<your-render-url>/auth/google/start?write=true&gmail=true"
   ```
4. Add a cron job every 10 minutes calling `POST https://<your-render-url>/api/v1/jobs/gmail-sync` with `Authorization: Bearer <INTERNAL_API_TOKEN>`.
5. Test `/inbox` in Telegram.

## Phase 7: Dashboard (Implemented)

- **Backend Auth (`0007_phase7_dashboard_auth`, `app/services/dashboard_auth.py`, `app/api/dashboard.py`):**
  - `auth_sessions` table with `HttpOnly`, `Secure`, `SameSite=Lax` session cookies.
  - Single-owner login requiring **strong password** (PBKDF2-SHA256) + **6-digit TOTP one-time code** (RFC 6238).
  - Rate limiting on repeated failed logins (`429`) and CSRF token check (`X-CSRF-Token`) on all state-changing requests.
  - Approving on the dashboard uses the exact same `resolve_approval` backend function as Telegram, immediately disabling the Telegram button.
  - Kill switch and dry-run toggles live under **Settings** and enforce immediately in the backend.
- **Next.js Frontend (`dashboard/`):**
  - TypeScript, **plain CSS** with shared `:root` color and spacing variables (`src/app/globals.css`), mobile responsive.
  - Pages: **Overview** (`/`), **Projects** (`/projects`), **Secretary** (`/secretary`), **Second Brain** (`/brain`), **Email** (`/email` — strictly plain text, never HTML), **Activity & Approvals** (`/activity`), **Settings** (`/settings` — includes Gemini usage & estimated cost by module), and **Login** (`/login`).
  - Zero secrets in `NEXT_PUBLIC_*` (only `NEXT_PUBLIC_API_BASE_URL`).

### Phase 7 Manual Setup Checklist

1. Generate your dashboard password hash and TOTP secret:
   ```bash
   .venv/bin/python -c "from app.services.dashboard_auth import hash_password; print(hash_password('your-strong-password'))"
   .venv/bin/python -c "import base64, secrets; print(base64.b32encode(secrets.token_bytes(20)).decode().rstrip('='))"
   ```
   Set `DASHBOARD_PASSWORD_HASH`, `DASHBOARD_TOTP_SECRET`, and `CORS_ALLOWED_ORIGINS=https://<your-dashboard-url>` in Render → **Environment**.
2. Add the Base32 `DASHBOARD_TOTP_SECRET` to your authenticator app (Google Authenticator / 1Password / Authy).
3. Run the dashboard locally:
   ```bash
   cd dashboard
   cp .env.local.example .env.local
   npm install && npm run dev
   ```
4. Deploy `dashboard/` as a Web/Static Next.js app on Render or Vercel, setting only `NEXT_PUBLIC_API_BASE_URL=https://<your-render-api-url>`.




Step 1 — Generate your password hash & TOTP secret

Run both commands from Command-Center/ (replace your-strong-password with a real strong password):

bash
cd /home/nodexxplorer/Desktop/point/blank/Command-Center
.venv/bin/python -c "from app.services.dashboard_auth import hash_password; print(hash_password('your-strong-password'))"
.venv/bin/python -c "import base64, secrets; print(base64.b32encode(secrets.token_bytes(20)).decode().rstrip('='))"

Save:

Output 1 → DASHBOARD_PASSWORD_HASH (starts with pbkdf2_sha256$...)
Output 2 → DASHBOARD_TOTP_SECRET (Base32 letters/numbers like JBSWY3DPEHPK3PXP...)
Step 2 — Add the TOTP secret to your authenticator app
Open Google Authenticator, Authy, 1Password, or Bitwarden.
Tap + → Enter a setup key (manual entry).
Enter:
Account name: Command Center
Key: paste your DASHBOARD_TOTP_SECRET
Type: Time-based
Save — it will now generate a fresh 6-digit code every 30 seconds.
Step 3 — Update your backend env vars on Render

Go to Render → command-center-api → Environment and add/update:

env
DASHBOARD_PASSWORD_HASH=pbkdf2_sha256$...
DASHBOARD_TOTP_SECRET=<YOUR_BASE32_SECRET>
DASHBOARD_SESSION_HOURS=24
DASHBOARD_COOKIE_SECURE=true
CORS_ALLOWED_ORIGINS=http://localhost:3000

(You'll update CORS_ALLOWED_ORIGINS to your live dashboard URL in Step 5.)

Make sure your latest code is pushed to GitHub so Render runs migration 0007_phase7_dashboard_auth on Supabase (creates auth_sessions).

Step 4 — Test the dashboard locally
Edit dashboard/.env.local:
env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
(Never put any password, token, or API key in a NEXT_PUBLIC_* variable.)
Start the backend locally in one terminal (with DASHBOARD_PASSWORD_HASH, DASHBOARD_TOTP_SECRET, and DASHBOARD_COOKIE_SECURE=false in .env):
bash
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
Start the dashboard in another terminal:
bash
cd dashboard
npm install
npm run dev
Open http://localhost:3000 — it should redirect to /login.
Sign in with your password + the 6-digit code from your authenticator app.
Step 5 — Deploy the dashboard (Vercel free tier — easiest)
Push your repo to GitHub.
Go to vercel.com → Add New → Project and select Command-Center.
Set:
Root Directory: dashboard
Framework Preset: Next.js
Environment Variable:
NEXT_PUBLIC_API_BASE_URL = https://command-center.onrender.com (no trailing slash)
Click Deploy and copy your live dashboard URL (e.g. https://command-center-xyz.vercel.app).

(You can also deploy dashboard/ as a Render Web Service with Root Directory dashboard, Build Command npm install && npm run build, Start Command npm start.)

Step 6 — Lock down CORS on Render

Go back to Render → command-center-api → Environment and set:

env
CORS_ALLOWED_ORIGINS=https://command-center-xyz.vercel.app

(Exact origin, https://, no trailing slash.)

Important cookie note for cross-domain deploy (Vercel + Render): Right now dashboard.py sets samesite="lax". If your dashboard (*.vercel.app) and API (*.onrender.com) are on different domains, browsers will block the session cookie on fetch(..., credentials: "include") unless either:

Both share the same parent domain (e.g. app.yourdomain.com + api.yourdomain.com), or
You change samesite="lax" → samesite="none" in dashboard.py (with secure=True, which is already enabled on Render).

Tell me if you deploy on separate .vercel.app + .onrender.com domains and I'll flip that setting cleanly!





