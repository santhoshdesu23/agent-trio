# Agent Trio — AI-Powered Event Planning and Management System

Agent Trio is a Flask and PostgreSQL web application that combines structured event management with a **three-agent collaborative AI workflow** (`Mastermind`, `Workhorse`, and `Devil's Advocate`) powered by Groq, paired with deterministic backend sanity checks and versioned draft plans.

---

## Table of Contents

1. [Problem Statement & Objectives](#1-problem-statement--objectives)
2. [Key Features](#2-key-features)
3. [How the Three AI Agents Work](#3-how-the-three-ai-agents-work)
4. [Technology Stack](#4-technology-stack)
5. [System Architecture](#5-system-architecture)
6. [Application Screenshots](#6-application-screenshots)
7. [Installation & Local Setup](#7-installation--local-setup)
8. [PostgreSQL Database Configuration](#8-postgresql-database-configuration)
9. [Environment Variable Configuration](#9-environment-variable-configuration)
10. [Database Migrations](#10-database-migrations)
11. [Running the Application & Tests](#11-running-the-application--tests)
12. [Deployment Guide (Render + Neon PostgreSQL)](#12-deployment-guide-render--neon-postgresql)
13. [Health-Check & REST API Overview](#13-health-check--rest-api-overview)
14. [Security Considerations](#14-security-considerations)
15. [Project Folder Structure](#15-project-folder-structure)
16. [Limitations & Future Improvements](#16-limitations--future-improvements)
17. [License & Contribution](#17-license--contribution)

---

## 1. Problem Statement & Objectives

Planning an event requires coordinating budgets, schedules, venues, guest counts, vendors, and advance checklists. Manual planning often causes budget overruns, overlapping activities, missing setup/teardown buffers, or overlooked tasks, while a single unconstrained AI prompt frequently produces arithmetic errors, impossible timelines, and fabricated vendor quotes.

**Objectives:**
- Manage structured personal event records securely with PostgreSQL persistence (`NUMERIC` currency precision, timezone-aware timestamps, and ownership enforcement).
- Orchestrate three specialized AI agents using strict JSON contracts so strategy, detailed drafting, and critical review are cleanly separated.
- Pair AI planning drafts with deterministic Python checks (`Decimal` sums, timezone conversion, schedule overlap/bound checks, setup/teardown minimums, and unverified cost/capacity gates).

---

## 2. Key Features

### Implemented (Phases 1–3 + Phase 4 Correction Loop)
- **Authentication & Security:** User registration, sign-in/sign-out, profile/timezone settings, password updates, Argon2id password hashing, CSRF protection, and login rate limiting.
- **Public Landing & Trust Pages:** Homepage (`/`) with interactive planning preview tabs plus `/terms`, `/privacy`, `/cookies`, `/security`, `/faq`, and `/roadmap`.
- **Event Management & Dashboard:** Full Event CRUD across UI and REST APIs (`/api/events`, `/api/v1/events`), currency-grouped dashboard budget totals, multi-day timezone preservation, and confirmed delete modals.
- **Groq Three-Agent Workflow, Bounded Correction Loop & AI Planning Studio:** Sequential orchestration (`Mastermind` → `Workhorse` → `Devil's Advocate`) with per-agent API keys (`GROQ_API_KEY_1..3`), strict Pydantic validation, header-aware rate-limit backoff and pacing, completion-token truncation handling, deterministic planning checks (`app/services/planning_checks.py`), a bounded **≤3-attempt correction loop** (`AI_MAX_CORRECTION_ATTEMPTS=3`), versioned draft `EventPlan` history, and an interactive Studio UI on `/events/<event_id>` showing attempt progress (`1/3`–`3/3`), feedback summaries, and resolved vs unresolved issues.

### Planned (Remaining Phases 4–8 — Not Yet Implemented)
- Normalized relational `schedule_items` / `budget_items` / `tasks` / `review_issues` tables with inline editing, version comparison, and Chart.js charts.
- Team/organization workspaces with Owner/Admin/Member RBAC.
- Background task queue (Redis/worker), PDF export, notifications, and email/OTP verification.

---

## 3. How the Three AI Agents Work

```text
Authenticated Event Owner
        │
        ▼
Event Record (PostgreSQL)
        │
        ▼
[1] Mastermind (GROQ_API_KEY_1) ──► Strategy, task categories, dependencies, assumptions
        │
        ▼
┌──► [2] Workhorse (GROQ_API_KEY_2) ──► Schedule, AI-estimated budget, checklist, resources
│       │
│       ▼
│   [3] Devil's Advocate (GROQ_API_KEY_3) ──► Critical review, severity-ranked issues
│       │
│       ▼
│   Pydantic Validation + Deterministic Checks (planning_checks.py)
│       │
│       └──[Actionable issues & attempts < 3]──► Send structured feedback to Workhorse
        │
        ▼ [0 actionable issues OR 3 attempts reached]
Versioned Draft EventPlan (status='needs_review'|'draft', ai_verified=false) + Audit Logs
```

- **Mastermind (`mastermind_v1`):** Runs once per workflow; analyzes event type, guest count, duration, location, and budget; defines prioritized categories summing near `100%` target share plus instructions for Workhorse.
- **Workhorse (`workhorse_v2`):** Generates event-day schedule blocks, pre-event checklist tasks, resource requirements, and category budget allocations (`price_source="ai_estimate"`). On correction attempts (`1/3`–`3/3`), preserves valid existing items and revises only affected elements from structured feedback.
- **Devil's Advocate (`devils_advocate_v2`):** Audits both outputs, distinguishing `critical`/`high` actionable issues from `medium`/`low` warnings and `non_blocking_suggestions`. `backend_validation_required` is always `True`, and `"approved"` review status is disallowed by schema.
- **Safety Cap (Max 3 Correction Attempts):** The loop stops immediately when zero actionable issues remain, or after at most 3 correction attempts (`AI_MAX_CORRECTION_ATTEMPTS`), saving unresolved plans as `needs_review` with `ai_verified=False`.

---

## 4. Technology Stack

| Layer | Technology |
|---|---|
| **Language** | Python (`3.14.2` local runtime; `3.12.8` recommended in cloud deploys), HTML5, CSS3, Vanilla JS |
| **Web Framework** | Flask `3.1.2`, Jinja2, Flask-WTF `1.2.2` (CSRF), Werkzeug `ProxyFix` |
| **Database & ORM** | PostgreSQL, SQLAlchemy `2.0.40`, Flask-SQLAlchemy `3.1.1`, Flask-Migrate `4.1.0` / Alembic `1.15.2`, `psycopg[binary]` `3.3.6` |
| **Validation & Security** | Pydantic `[email]` `2.12.5`, `argon2-cffi` `23.1.0` |
| **AI Integration** | Groq Python SDK `1.0.0`, `gpt-oss-120b` (`GROQ_MODEL=openai/gpt-oss-120b`) |
| **Server & Testing** | Gunicorn `26.2.0`, `python-dotenv` `1.2.2`, Pytest `8.3.5` |

---

## 5. System Architecture

Agent Trio uses a modular Flask application factory (`create_app()` in [app/__init__.py](app/__init__.py)):

- **Routes (`app/routes/`):** `web.py` (HTML templates & forms) and `api_v1.py` (`/api/v1/*` & `/api/events*` JSON endpoints).
- **Schemas (`app/schemas/`):** Pydantic input validation (`auth.py`, `event.py`) and strict AI JSON output contracts (`ai.py` with `ConfigDict(extra="forbid")`).
- **AI Layer (`app/ai/`):** Reusable header-aware `GroqClient` (`client.py`), compact versioned system prompts & payload builders (`prompts.py`), and specialist wrappers (`agents.py`).
- **Services (`app/services/`):** `auth_service.py`, `event_service.py`, `ai_orchestrator.py` (sequential execution, duplicate `409` concurrency guard, heartbeat lease recovery, token tracking), `planning_checks.py` (`Decimal` budget/catering/schedule/timezone audits), and `health_service.py`.
- **Models (`app/models/`):** `User`, `Event`, `AgentRun`, `AgentLog`, and `EventPlan`.

---

## 6. Application Screenshots

> No image captures are committed to the repository yet. You can view the live UI locally at `http://127.0.0.1:5000` or on your deployed Render URL, and place verified captures in `docs/screenshots/` before linking them here.

---

## 7. Installation & Local Setup

```bash
git clone https://github.com/adityaph-17/PromptWars-x-syntax-squad.git
cd PromptWars-x-syntax-squad

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 8. PostgreSQL Database Configuration

Ensure PostgreSQL is running locally (`127.0.0.1:5432`), then create both the development and isolated test databases:

```bash
psql -h 127.0.0.1 -d postgres -c "CREATE DATABASE agent_trio;"
psql -h 127.0.0.1 -d postgres -c "CREATE DATABASE agent_trio_test;"
```

---

## 9. Environment Variable Configuration

Copy `.env.example` to `.env` (`.gitignore` excludes `.env`; never commit real credentials):

```bash
cp .env.example .env
```

Generate a cryptographic `SECRET_KEY` (at least 32 characters required in `production`):

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

| Variable | Default / Example | Description |
|---|---|---|
| `FLASK_ENV` | `development` | `development`, `testing`, or `production` |
| `SECRET_KEY` | *(32+ random chars)* | Session cookie & CSRF signing secret |
| `DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/agent_trio` | PostgreSQL URI (`postgres://` and `postgresql://` auto-normalize to `postgresql+psycopg://`) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, or `ERROR` |
| `AI_PROVIDER` | `groq` | Active AI backend (`groq`) |
| `GROQ_API_KEY_1` | *(secret)* | Groq API key for Mastermind |
| `GROQ_API_KEY_2` | *(secret)* | Groq API key for Workhorse |
| `GROQ_API_KEY_3` | *(secret)* | Groq API key for Devil's Advocate |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Model identifier used by all three agents |
| `GROQ_TIMEOUT` | `60` | Per-request timeout in seconds (`5..120`) |
| `GROQ_MAX_RETRIES` | `3` | Bounded transient retry attempts (`0..5`) |
| `GROQ_MAX_RETRY_WAIT` | `25` | Max seconds slept on `Retry-After` / backoff (`1..60`) |
| `GROQ_MAX_COMPLETION_TOKENS` | `4096` | Fallback completion token cap (`1024..8192`) |
| `GROQ_MAX_TOKENS_MASTERMIND` | `2400` | Completion cap for Mastermind (`1024..8192`) |
| `GROQ_MAX_TOKENS_WORKHORSE` | `4500` | Completion cap for Workhorse (`3000..8192`) |
| `GROQ_MAX_TOKENS_DEVILS_ADVOCATE` | `2600` | Completion cap for Devil's Advocate (`1024..8192`) |

---

## 10. Database Migrations

Apply all Alembic migrations (`users` → `events` → `agent_runs`, `agent_logs`, `event_plans`):

```bash
flask --app run db upgrade
flask --app run db current
```

Migration revisions in `migrations/versions/`:
1. `152666695aa9_create_users_table.py`
2. `01effa8bc910_create_events_table.py`
3. `f203d9c4460a_create_agent_runs_agent_logs_and_event_.py`

---

## 11. Running the Application & Tests

### Development Server
```bash
python3 run.py
```
Visit `http://127.0.0.1:5000`.

### Production WSGI Server
```bash
gunicorn run:app --bind 0.0.0.0:5000 --workers 2 --timeout 120
```

### Automated Verification
Tests run against `agent_trio_test` (or `TEST_DATABASE_URL` containing `"test"`) with mocked Groq SDK responses:

```bash
.venv/bin/python -m compileall -q app tests run.py
.venv/bin/python -m pytest -v
```

---

## 12. Deployment Guide (Render + Neon PostgreSQL)

1. **Database (Neon):** Create a free project at [neon.tech](https://neon.tech) and copy the connection string (`postgresql://...?sslmode=require`).
2. **Web Service (Render):** Connect `adityaph-17/PromptWars-x-syntax-squad` (`main`) as a Python 3 **Free** Web Service:
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `flask --app run db upgrade && gunicorn run:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`
   - **Health Check Path:** `/api/v1/health`
3. **Environment Variables on Render:** Set `PYTHON_VERSION=3.12.8`, `FLASK_ENV=production`, a 64-char `SECRET_KEY`, `DATABASE_URL` (Neon URI), and all `GROQ_*` variables listed in [Section 9](#9-environment-variable-configuration).

---

## 13. Health-Check & REST API Overview

- **Health Check:** `GET /api/v1/health` → `200` `{"data": {"status": "ok", "database": "connected"}}` or `503` when DB is unavailable.
- **Auth:** `GET /api/v1/auth/csrf`, `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET/PATCH /api/v1/auth/profile`, `POST /api/v1/auth/password`.
- **Events** *(exposed on `/api/events*` and `/api/v1/events*`)*: `GET`, `POST`, `GET /<event_id>`, `PUT/PATCH /<event_id>`, `DELETE /<event_id>`.
- **AI Planning** *(exposed on `/api/events/<event_id>/*` and `/api/v1/events/<event_id>/*`)*: `POST /ai/runs`, `GET /ai/runs`, `GET /ai/runs/<run_id>`, `GET /plans`, `GET /plans/latest`, `GET /plans/<plan_id>`.

---

## 14. Security Considerations

- **Password Storage:** Argon2id hashing (`argon2-cffi`); plaintext passwords are never logged or stored.
- **Sessions & CSRF:** `HttpOnly` + `SameSite=Lax` cookies (`Secure=True` in production via `ProxyFix` over HTTPS); `CSRFProtect` enforced on HTML forms and non-GET JSON requests.
- **Ownership & Enumeration Safety:** Cross-user or missing events/runs/plans return `404` consistently across API and HTML routes; login returns generic `401` messages with sliding-window rate limiting.
- **Credential Protection:** `redact_sensitive_text()` masks API key prefixes, `Bearer` tokens, passwords, cookies, and JSON-quoted API keys in logs and persisted `error_detail` fields; secrets never reach frontend JS/HTML.

---

## 15. Project Folder Structure

```text
PromptWars-x-syntax-squad/
├── app/
│   ├── ai/                  # GroqClient, versioned prompts, Mastermind/Workhorse/Devil's Advocate agents
│   ├── models/              # User, Event, AgentRun, AgentLog, EventPlan
│   ├── routes/              # web.py (HTML) and api_v1.py (REST JSON)
│   ├── schemas/             # Pydantic validation schemas (auth, event, ai)
│   ├── security/            # Argon2 passwords, auth decorators, login rate limiter
│   ├── services/            # auth_service, event_service, ai_orchestrator, planning_checks, health_service
│   ├── static/              # Official design system CSS and Vanilla JS
│   ├── templates/           # base.html, macros, landing, auth, dashboard, events, profile, legal, errors
│   ├── __init__.py          # Application factory and startup validation
│   ├── config.py            # Environment config classes and DATABASE_URL normalizer
│   ├── errors.py            # Standardized HTML and JSON error handlers
│   ├── extensions.py        # db, migrate, csrf singletons
│   └── logging_config.py    # JSON formatter and secret redaction
├── docs/                    # PROJECT_PLAN.md, TASK_TRACKER.md, CHANGELOG.md, TOOLS_USED.md, PROMPTS_USED.md
├── migrations/              # Alembic migration environment and 3 PostgreSQL revisions
├── tests/                   # Isolated PostgreSQL Pytest suite (55 tests)
├── .env.example             # Safe configuration template
├── pyproject.toml           # Pytest settings
├── requirements.txt         # Pinned dependencies
├── run.py                   # Unified entry point (`python3 run.py` & `gunicorn run:app`)
└── USER_GUIDE.md            # End-user manual
```

---

## 16. Limitations & Future Improvements

- **Draft Status Only:** Generated plans carry `ai_verified=false` and `AI Estimate` badges; users must verify vendor quotes and venue capacities before booking until Phase 4 verification workflows are built.
- **Synchronous AI Requests:** Planning runs execute inline during HTTP requests (typically `15–45s`, longer if Groq enforces a `~19s` TPM reset wait). Async background workers (Redis) are planned.
- **Groq Free-Tier Limits:** Shared organization TPM (`8,000 TPM`) may pause execution briefly between stages to stay within limits.
- **In-Memory Login Limiter:** Single-process rate limiting; multi-worker deployments should adopt a shared store in Phase 8.

---

## 17. License & Contribution

- **License:** No `LICENSE` file is currently included in the repository root; contact the repository owner before commercial redistribution.
- **Contributing:**
  1. Branch from `main` (never commit `.env` or API keys).
  2. Run `.venv/bin/python -m compileall -q app tests run.py` and `.venv/bin/python -m pytest -v`.
  3. Update `docs/TASK_TRACKER.md` and `docs/CHANGELOG.md` alongside code changes, then open a pull request for review.
