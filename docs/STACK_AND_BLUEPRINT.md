# Command Center — Stack & Blueprint (Phases 1–7)

> Source: *Command Center: plan and flow* (Dec 22, 2026)

## Goal & Scope
Command Center is a private assistant whose first job is a useful Telegram morning briefing (07:00 `Africa/Lagos`). It grows into four modules—**Project Manager**, **Personal Secretary**, **Second Brain**, and **Email Manager**—followed by a **Next.js dashboard**.

- **Separate setup:** Dedicated Gemini API key (with billing enabled), dedicated Telegram bot, and dedicated PostgreSQL database.
- **Safety first:** Every action passes through **one backend-enforced permission check**. External/untrusted content (email, web pages, PDFs, GitHub issues/PRs) can never trigger outbound sends, invites, or deletes without explicit owner approval.
- **First two weeks:** `DRY_RUN_MODE=true` by default—writes are only proposed and logged.

---

## Target Technology Stack

| Layer | Choice | Notes |
|---|---|---|
| API | **FastAPI** + Uvicorn (Python 3.12) | Health checks, webhooks, future dashboard API |
| Database | **PostgreSQL + pgvector** | Structured state + 768-dim embeddings (enabled in Phase 5) |
| Migrations | **Alembic** + SQLAlchemy 2.x | Versioned schema migrations |
| Queue & Broker | **Redis** | Celery broker & result backend; kill-switch cache |
| Workers & Scheduler | **Celery Worker + single Celery Beat** | **Strictly one** Beat instance to prevent duplicate reminders/briefings |
| AI | **Google Gemini** (`fast` and `strong` models) | Billing enabled so usage isn't used to improve Google products |
| Messaging | **Telegram Bot API** (webhook) | Secret header verification + strict owner user-ID lock |
| Integrations | **GitHub** (Phase 2/3), **Google Calendar** (Phase 2/4), **Gmail** (Phase 6) | Read-only first; write scopes added only when needed |
| Hosting | **Render** (`render.yaml` Blueprint) | Web service, worker, beat, Postgres, Redis + external uptime monitor |
| Frontend (Phase 7) | **Next.js** (TypeScript, plain CSS) | Shared CSS variables, single-owner auth, HttpOnly/Secure/SameSite cookies |

---

## System Architecture

```mermaid
flowchart TD
    You["You, on Telegram"] <--> API["API (FastAPI)"]
    API --> Queue["Queue (Redis)"]
    Beat["Schedule (Celery Beat - single instance)"] --> Queue
    Queue --> Worker["Worker (runs orchestrator)"]
    Worker <--> DB["PostgreSQL + pgvector"]
    Worker <--> Gemini["Gemini: fast or strong"]
    Worker --> Perm["Permission Check (single gateway)"]
    Perm --> GH["GitHub (Phases 2-3)"]
    Perm --> Cal["Google Calendar (Phases 2 & 4)"]
    Perm --> Gmail["Gmail (Phase 6)"]
```

## Permission Model

```mermaid
flowchart TD
    Propose["Assistant proposes an action"] --> Allowed{"Allowed at all?"}
    Allowed -- no --> Block["Block it and log it"]
    Allowed -- yes --> Risky{"Send, delete, or invite?"}
    Risky -- no --> Run["Run it and log it"]
    Risky -- yes --> Ask["Ask you in Telegram"]
    Ask -- approve --> Run
    Ask -- reject --> Drop["Drop it and log it"]
    Ask -- no reply --> Expire["Expire & do nothing"]
```

- **Runs on its own:** reading, summarising, saving notes, creating tasks, personal calendar events (no guests).
- **Needs your yes:** sending email, inviting anyone, deleting anything, changing infrastructure.
- **After reading outside content:** nothing goes out to another person or service without your approval.
- **No reply:** request expires and nothing happens.
- **Kill switch:** stops scheduled and queued actions immediately.

---

## Phased Build Plan

### Phase 1: Foundation *(current)*
- **Build:** Repo, FastAPI, PostgreSQL, Alembic, Redis, Celery worker + single Beat, Telegram webhook locked to owner ID + secret token, single permission check gateway, `action_logs` audit table, kill switch, dry-run mode, `render.yaml` deploy blueprint, outside monitor endpoint.
- **Done when:** The bot answers only you, and an outside monitor alerts you if it stops.

### Phase 2: Briefing and Capture
- **Connections:** Fine-grained GitHub token (read-only issues, PRs, metadata); Google OAuth read-only Calendar (`state` check, encrypted refresh token).
- **Data:** `projects`, `tasks`, `integrations`, `oauth_credentials`, `agent_runs`, `model_usage`.
- **Quick capture:** Natural language → task/reminder/note with structured output + Undo button; `/tasks`, `/done`, `/today` working without Gemini.
- **Briefing:** Daily 07:00 `Africa/Lagos` (idempotent by date, independent source fetches, Gemini ranks top 3 with plain-list fallback, reports failed sources).
- **Watch out:** Filter PRs out of GitHub's issues endpoint; keep briefing readable in under a minute.
- **Done when:** Used daily for a week and worth opening.

### Phase 3: Project Manager
- **Sync:** `project_repositories`, initial full sync, GitHub webhooks (`X-Hub-Signature-256`, delivery ID dedup), nightly catch-up sync, unique index on `(source, external_id)`.
- **Planning & Insight:** `milestones` table, priorities, extract tasks from message with confirmation, flag overdue tasks, stale PRs (7d setting), quiet projects (14d setting), weekly report, changelog drafts.
- **Done when:** Project status matches GitHub for two weeks without manual fixes.

### Phase 4: Personal Secretary
- **Calendar:** Widen scope to `calendar.events`; create/move/cancel personal events; clash check + 2 free slot suggestions; store Google event ID for idempotency.
- **Reminders:** One-off & recurring; store UTC, display `Africa/Lagos`; check every minute; Done / Snooze 1h / Tomorrow buttons; single summary of missed reminders after downtime.
- **Approvals:** `approval_requests` table (action, exact inputs, status, expiry); Approve/Reject buttons (owner-only, once-only).
- **Voice notes:** Download Telegram audio → Gemini extracts task/reminder/note → confirm before changing.
- **Watch out:** Single scheduler only; run calendar writes in dry-run mode for two weeks first.
- **Done when:** Reminders arrive on time and nothing risky happens without your yes.

### Phase 5: Second Brain
- **Storage:** Enable `pgvector`; `memories` & `memory_chunks` (768-dim embedding + embedding model column).
- **Saving:** Text, voice notes, links, PDFs; overlapping chunks; skip exact duplicates; refuse passwords, API keys, and tokens.
- **Finding & Upkeep:** Hybrid semantic + keyword search; cite source & date; say "I don't have that" when weak match; list/correct/delete; weekly near-duplicate merge suggestions with approval.
- **Done when:** 9 of 10 test questions return the right saved note.

### Phase 6: Email Manager
- **Sync:** `gmail.modify` scope, initial 30-day window, 10-min sync via history ID (with fallback), skip attachments by default.
- **Triage & Replies:** Rule-based noise filter before Gemini; sort into `needs_reply` / `fyi` / `ignore`; draft replies as Gmail drafts; send only after approving exact recipient, subject, and body; 3-day no-reply reminders.
- **Safety:** Reader model gets no tools (structured output only); block sends/invites from message instructions; deletion switched off; never log email bodies.
- **Done when:** Hostile prompt-injection tests trigger nothing, and summaries save time.

### Phase 7: Dashboard
- **Setup:** Next.js (TypeScript, plain CSS, shared CSS variables), single-owner login (strong password + TOTP), `auth_sessions` with `HttpOnly`/`Secure`/`SameSite` cookies, CSRF protection, login rate limiting.
- **Pages:** Overview, Projects, Secretary, Second Brain, Email, Activity, Settings.
- **Finish:** Loading/empty/error states, mobile responsive, Gemini usage & estimated cost by module, Render deploy with strict CORS.
- **Watch out:** Never put secrets in `NEXT_PUBLIC_*`. Keep all rules in backend.
- **Done when:** You can review what the assistant did and why, and change permissions there.
