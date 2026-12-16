# Agent Trio

**Collaborative Three-Agent AI Event Planning & Execution Platform**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask 3.1.2](https://img.shields.io/badge/Flask-3.1.2-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![MongoDB](https://img.shields.io/badge/Database-MongoDB-47A248?logo=mongodb&logoColor=white)](https://www.mongodb.com/)
[![AI Providers](https://img.shields.io/badge/AI-Gemini%20%2B%20Groq-4E46E5)](#technology-stack)
[![Vercel](https://img.shields.io/badge/Deployed%20on-Vercel-000000?logo=vercel&logoColor=white)](https://agent-trio-ruby.vercel.app)

Agent Trio is a full-stack Flask and MongoDB event management platform powered by **three collaborating AI agents**—**Mastermind**, **Workhorse**, and **Devil's Advocate**—paired with deterministic Python backend validation, interactive planning workspaces, vendor quote intelligence, What-If simulations, and multi-page PDF reporting.

Instead of relying on a single-pass LLM prompt, Agent Trio separates strategy, execution, and adversarial review into structured Pydantic contracts connected by a bounded self-correction loop.

- **Live Demo:** [https://agent-trio-ruby.vercel.app](https://agent-trio-ruby.vercel.app)
- **GitHub Repository:** [https://github.com/santhoshdesu23/agent-trio](https://github.com/santhoshdesu23/agent-trio)

---

## Table of Contents

- [Meet the Three AI Agents](#meet-the-three-ai-agents)
- [Key Features](#key-features)
- [Architecture](#architecture)
- [Screenshots and Demo](#screenshots-and-demo)
- [Technology Stack](#technology-stack)
- [Getting Started](#getting-started)
- [Environment Variables](#environment-variables)
- [Project Structure](#project-structure)
- [API Documentation](#api-documentation)
- [Testing](#testing)
- [Security](#security)
- [Deployment](#deployment)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Acknowledgements](#acknowledgements)

---

## Meet the Three AI Agents

Agent Trio models real-world event planning as a structured collaboration between three specialized AI agents (`app/ai/agents.py`, `app/schemas/ai.py`), orchestrated by `app/services/ai_orchestrator.py`.

| Agent | Role | Core Responsibilities | Output Contract |
|---|---|---|---|
| **Mastermind** | Strategist | Understands the event brief, sets planning strategy, defines prioritized categories and target budget shares, identifies dependencies, and writes handoff instructions. | `MastermindOutput` |
| **Workhorse** | Executor | Converts Mastermind's strategy into a concrete schedule, category budget estimates, resource list, and preparation checklist; applies targeted fixes during correction attempts. | `WorkhorseOutput` |
| **Devil's Advocate** | Reviewer | Independently audits Mastermind and Workhorse outputs for timing conflicts, budget inconsistencies, missing requirements, and operational risks with actionable corrections. | `DevilsAdvocateOutput` |

### Three-Agent Collaboration Workflow

```mermaid
flowchart TD
    U["Authenticated Organizer"] -->|"Create Event or Quick Pre-fill"| E["Event Saved in MongoDB"]
    E -->|"Start Planning Run"| M["Mastermind<br/>Strategy, Categories & Priorities"]
    M -->|"Handoff Instructions"| W["Workhorse<br/>Schedule, Budget & Checklist"]
    W -->|"Draft Plan"| D["Devil's Advocate<br/>Risk & Consistency Review"]
    D --> V["Deterministic Backend Validation<br/>Decimal Math, Overlaps & Cycles"]
    V -->|"Actionable Issues & Attempts < 3"| W
    V -->|"0 Blockers OR Max 3 Attempts"| P["Versioned EventPlan Saved"]
    P --> S["Event Studio, Decision Room & PDF Export"]
```

> **Backend Authority & Human Oversight:** Deterministic Python validation (`app/services/planning_checks.py`) is responsible for authoritative checks—including `Decimal` budget arithmetic, schedule overlap and window validation, and circular dependency detection. **No AI agent can independently approve a plan** (`backend_validation_required=True`, `ai_verified=false` until reviewed and confirmed by the organizer).

---

## Key Features

### 1. AI Event Planning
Automates end-to-end event plan generation from natural-language input through a bounded three-agent pipeline.
- **Natural-Language Quick Pre-fill:** Extracts structured event details from English or Hinglish descriptions without inventing missing dates or budgets.
- **Intelligent Event Intake:** Captures core event parameters alongside optional style/vibe, custom event type (`Other`), priorities, and special requirements.
- **Automatic Pipeline & Cancellation:** Starts planning automatically upon event creation with live status polling and active-run cancellation.

### 2. Intelligent Scheduling
Provides an interactive timeline workspace backed by deterministic conflict and dependency checks.
- **Schedule Workspace:** Add, edit, delete, and reorder activities with offsets, durations, buffer minutes, priorities, and dependencies.
- **Downstream Impact Preview:** Evaluates how timing shifts affect overlapping or dependent activities before saving changes.
- **Conflict Detection:** Flags schedule overlaps, planning-window overflows, tight buffers, and circular dependencies.

### 3. Budget Intelligence
Separates AI-generated cost estimates from confirmed vendor quotes and actual spending using exact financial math.
- **Authoritative `Decimal` Accounting:** Computes estimated, actual, committed, paid, and remaining totals (`ROUND_HALF_UP`) on the server.
- **Category Locking & Metrics:** Lock categories against accidental estimate changes and inspect cost per guest, 10% contingency guidance, and unverified estimate exposure.
- **Final Cost Forecasting:** Projects expected total expenditure from confirmed quotes, actuals, remaining estimates, and contingency.

### 4. Task & Checklist Management
Tracks preparation milestones from initial AI-generated tasks through human verification and approval.
- **Granular Status Model:** Separates execution progress (`todo`, `in_progress`, `done`, `blocked`) from review states (`verified`, `approved`).
- **Delay Impact Analysis:** Detects overdue tasks relative to the event start date and previews downstream deadline impacts.

### 5. Vendor Intelligence
Centralizes vendor sourcing, quotation parsing, and booking decisions in one place.
- **Vendor Tracking & Comparison:** Manage vendor contacts, booking statuses (`not_contacted` through `confirmed`/`cancelled`), and category comparisons.
- **Safe Quote Extraction:** Parses pricing, inclusions, exclusions, cancellation terms, and extra fees from pasted text or `.txt`/`.md`/`.csv` uploads (`<= 512 KB`) without auto-saving.
- **Decision Audit Trail:** Records explicit `accept`, `reject`, and `verify_quote` actions with timestamped `decision_history`.

### 6. AI Assistant & Brainstorming
Embeds a context-aware assistant inside each event workspace rather than using a generic disconnected chat.
- **Event-Grounded Q&A:** Answers questions using the event's live MongoDB state (schedule, budget, tasks, vendors, and review findings).
- **Confirmable Proposals & Brainstorming:** Generates actionable plan proposals with optimistic concurrency confirmation and creative ideas across themes, food, activities, decor, guest experience, and invitations.

### 7. Decision Room & Risk Intelligence
Makes the AI planning process transparent, inspectable, and auditable.
- **Decision Room:** Inspect Mastermind's strategy, initial vs. final Workhorse diffs, correction-loop history, interactive Issue Explorer, and sanitized run logs.
- **Readiness & Risk Scoring:** Computes a deterministic `0–100` readiness score (`ready`, `needs_attention`, `not_ready`) and prioritizes operational risks.

### 8. What-If Simulation
Lets organizers test planning trade-offs safely before modifying their saved plan.
- **Stateless Scenario Modeling:** Simulates changes to guest count, total budget, event duration, and contingency percentage without mutating MongoDB records.

### 9. Human Approvals
Provides an explicit governance layer for sign-off on budgets, schedules, vendors, and final event readiness.
- **Auditable Approval Log:** Records scoped human approvals (`event_approvals` collection) with reviewer identity, decision notes, and timestamps.

### 10. Event Dashboard & Command Center
Surfaces portfolio-level operational signals across all of an organizer's events.
- **Command Center Metrics:** Aggregates average readiness scores, overdue tasks, unconfirmed vendors, and critical risks on `/dashboard`.

### 11. Event History & Version Management
Preserves every planning iteration so organizers can compare changes or roll back safely.
- **Versioned `EventPlan` Snapshots:** Tracks plan versions across AI runs, workspace edits, and non-destructive restorations from history.

### 12. PDF Reporting & Export
Delivers client-ready and calendar-ready outputs directly from persisted event data.
- **Multi-Page PDF Report:** Generates an in-memory branded ReportLab PDF (`report.pdf`) with cover page, table of contents, repeating table headers, and complete event/agent/workspace sections.
- **Printable & Structured Exports:** Supports printable HTML reports, Markdown schedules (`.md`), RFC 5545 calendars (`.ics`), and spreadsheet-safe CSV exports (`budget.csv`, `checklist.csv`), plus revocable read-only share links (`/shared/<token>`).

### 13. Security & Access Control
Enforces strict ownership isolation, input validation, and credential protection across web and API surfaces.
- **Owner-Scoped Isolation & CSRF:** Every event, plan, run, vendor, assistant, approval, export, and share endpoint enforces `owner_user_id` ownership and CSRF validation.
- **Secret Redaction & Safe Uploads:** Masks API keys, credentials, and tokens in structured logs while sanitizing CSV cells and uploaded quote files.

---

## Architecture

Agent Trio follows a layered Flask application factory architecture (`app/__init__.py`) with blueprint routing, dedicated domain services, multi-provider AI routing, and MongoDB persistence.

```mermaid
flowchart LR
    Browser["Browser<br/>Jinja2 + main.js"] -->|"HTTPS / Session / CSRF"| Flask["Flask App<br/>run:app -> create_app()"]
    Flask --> Web["Web Blueprint<br/>app/routes/web.py"]
    Flask --> API["REST API Blueprint<br/>app/routes/api_v1.py"]
    Web --> Services["Service Layer<br/>app/services/"]
    API --> Services
    Services --> Validation["Deterministic Validation<br/>planning_checks & intelligence"]
    Services --> PDF["PDF Reporting<br/>pdf_report_service / ReportLab"]
    Services --> Router["AI Router<br/>app/ai/router.py"]
    Router -->|"Primary Pool"| Gemini["Google Gemini<br/>Round-Robin + Cooldowns"]
    Router -->|"Fallback Pool"| Groq["Groq<br/>Round-Robin + Cooldowns"]
    Services --> Mongo["MongoDB<br/>9 Collections + Indexes"]
```

### Core Architectural Modules
- **`app/ai/`:** `key_pool.py` (thread-safe key rotation and cooldown tracking), `gemini_client.py` (per-key model selection and Gemini schema sanitization), `client.py` (Groq client), `router.py` (provider fallback and bounded retries), `prompts.py`, and `agents.py`.
- **`app/services/`:** `ai_orchestrator.py`, `event_service.py`, `event_prefill_service.py`, `plan_workspace_service.py`, `planning_checks.py`, `vendor_service.py`, `assistant_service.py`, `assistant_context_service.py`, `decision_room_service.py`, `reporting_service.py`, `pdf_report_service.py`, `intelligence_service.py`, `auth_service.py`, and `health_service.py`.
- **`app/db/mongo.py`:** `MongoManager` with per-collection idempotent index initialization across `users`, `events`, `event_plans`, `agent_runs`, `agent_logs`, `event_vendors`, `event_assistant_messages`, `event_shares`, and `event_approvals`.

---

## Screenshots and Demo

- **Live Application:** [https://agent-trio-ruby.vercel.app](https://agent-trio-ruby.vercel.app)

No screenshot image files are currently committed in this repository. Recommended captures can be placed under `docs/screenshots/` and linked using the layout below:

| View | Planned Asset Path | Description |
|---|---|---|
| Dashboard & Command Center | `docs/screenshots/dashboard.png` | Portfolio overview with readiness scores, overdue tasks, and risk alerts |
| Event Creation & Quick Pre-fill | `docs/screenshots/event-intake.png` | Natural-language extraction form with core and preference fields |
| Event Studio & Planning Result | `docs/screenshots/event-studio.png` | Complete event workspace with three-agent outputs and live status |
| Decision Room | `docs/screenshots/decision-room.png` | Mastermind strategy, Workhorse diffs, and Devil's Advocate Issue Explorer |
| Schedule & Budget Workspaces | `docs/screenshots/workspaces.png` | Conflict-checked timeline editor and `Decimal` budget tracker |
| Complete PDF Report | `docs/screenshots/pdf-report.png` | Multi-page ReportLab dossier export |

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Backend & Web** | Python 3.11+, Flask `3.1.2`, Jinja2, Flask-WTF `1.2.2`, Werkzeug `ProxyFix`, Gunicorn `26.2.0` |
| **Frontend** | Server-rendered Jinja2 templates, custom CSS (`app/static/css/main.css`), Vanilla JavaScript (`app/static/js/main.js`) |
| **Database** | MongoDB via PyMongo `4.11.3` (`mongomock==4.3.0` for isolated unit/integration tests) |
| **Validation & Security** | Pydantic `[email]` `2.12.5`, `argon2-cffi==23.1.0`, `tzdata>=2024.1` |
| **AI Providers** | Google Gemini REST via `httpx>=0.27.0` (primary pool) + Groq Python SDK `1.0.0` (fallback pool) |
| **PDF Generation** | ReportLab `>=4.2.0` (in-memory `io.BytesIO` rendering) |
| **Testing & CI** | Pytest `8.3.5`, GitHub Actions (`.github/workflows/ci.yml` with `mongo:7` service) |
| **Deployment** | Vercel Python (`pyproject.toml` `[tool.vercel] entrypoint = "run:app"`, `vercel.json`) |

---

## Getting Started

### Prerequisites
- **Python 3.11+** (verified on Python `3.11.9`)
- **MongoDB** (local MongoDB service or MongoDB Atlas URI)
- **At least one Gemini or Groq API key** for AI planning, pre-fill, quote extraction, and assistant features (core CRUD, workspace edits, vendors, and exports work without AI keys)

### Local Setup (Windows PowerShell)

1. **Clone the repository and create a virtual environment:**

```powershell
git clone https://github.com/santhoshdesu23/agent-trio.git
cd agent-trio

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt
```

2. **Configure environment variables:**

```powershell
Copy-Item .env.example .env
```

Generate a strong `SECRET_KEY` (32+ characters required in production):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Update `.env` with your `SECRET_KEY`, `MONGODB_URI`, and at least one AI provider key.

3. **Run the development server:**

```powershell
python run.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## Environment Variables

All variable names below are verified against `app/config.py`, `app/__init__.py`, and `.env.example`. Never commit `.env` or real credentials.

### Flask & Application

| Variable | Required | Default / Placeholder | Purpose |
|---|---|---|---|
| `FLASK_ENV` | No | `development` | Environment mode (`development`, `testing`, `production`) |
| `SECRET_KEY` | **Yes** | `replace-with-strong-random-secret` | Session and CSRF signing key (min 32 chars in `production`) |
| `LOG_LEVEL` | No | `INFO` | Structured logger level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `DEFAULT_EVENT_CURRENCY` | No | `INR` | Default 3-letter ISO currency code for new events |
| `DEFAULT_EVENT_TIMEZONE` | No | `UTC` | Default internal IANA timezone fallback |

### MongoDB

| Variable | Required | Default / Placeholder | Purpose |
|---|---|---|---|
| `MONGODB_URI` | **Yes** | `mongodb://127.0.0.1:27017/agent_trio` | Primary MongoDB connection URI (`mongodb://` or `mongodb+srv://`) |
| `MONGODB_DATABASE` | No | `agent_trio` | Target MongoDB database name |

### AI Providers (Gemini & Groq)

At least one Gemini or Groq API key is required for AI features; all other platform capabilities run without them.

| Variable | Required | Default / Placeholder | Purpose |
|---|---|---|---|
| `AI_PROVIDER` | No | `auto` | Provider routing mode (`auto`, `gemini`, `groq`) |
| `AI_PRIMARY_PROVIDER` | No | `gemini` | Primary AI provider |
| `AI_FALLBACK_PROVIDER` | No | `groq` | Fallback AI provider |
| `AI_MAX_CORRECTION_ATTEMPTS` | No | `3` | Maximum bounded correction attempts (`0`–`3`) |
| `AI_QUOTA_COOLDOWN_SECONDS` | No | `300` | Cooldown window on quota exhaustion |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` | Base Gemini model (`GEMINI_API_KEY_1..3` use per-key assigned models) |
| `GEMINI_API_KEY` | Optional | *(empty)* | Primary Gemini API key slot (`gemini-2.5-flash`) |
| `GEMINI_API_KEY_1` .. `_3` | Optional | *(empty)* | Additional Gemini pool keys (`gemini-3.5-flash-lite`) |
| `GROQ_MODEL` | No | `openai/gpt-oss-120b` | Groq fallback model identifier |
| `GROQ_API_KEY`, `GROQ_API_KEY_1` .. `_3` | Optional | *(empty)* | Groq fallback key pool slots |
| `GROQ_TIMEOUT` | No | `60` | AI request timeout in seconds (`5`–`120`) |
| `GROQ_MAX_RETRIES` | No | `3` | Bounded transient retries (`0`–`5`) |
| `GROQ_MAX_RETRY_WAIT` | No | `25` | Maximum retry backoff in seconds |
| `GROQ_MAX_COMPLETION_TOKENS` | No | `4096` | Default completion token limit |
| `GROQ_MAX_TOKENS_MASTERMIND` | No | `2400` | Mastermind completion token cap (also accepts `AI_MAX_TOKENS_MASTERMIND`) |
| `GROQ_MAX_TOKENS_WORKHORSE` | No | `4500` | Workhorse completion token cap (also accepts `AI_MAX_TOKENS_WORKHORSE`) |
| `GROQ_MAX_TOKENS_DEVILS_ADVOCATE` | No | `4096` | Devil's Advocate completion token cap (also accepts `AI_MAX_TOKENS_DEVILS_ADVOCATE`) |

### Testing & Migration

| Variable | Required | Default / Placeholder | Purpose |
|---|---|---|---|
| `TEST_MONGODB_URI` | Test only | *(commented)* | Isolated test DB URI (database name must contain `test`) |
| `LEGACY_DATABASE_URL` | Migration only | *(commented)* | Read-only PostgreSQL source URI for `scripts/migrate_postgres_to_mongo.py` |

---

## Project Structure

```text
agent-trio/
├── .github/workflows/ci.yml      # GitHub Actions CI (Python 3.11 + MongoDB 7)
├── app/
│   ├── __init__.py               # Application factory, config validation, ProxyFix, security headers
│   ├── config.py                 # Development, Testing, and Production configuration
│   ├── errors.py                 # HTML and JSON error handlers (CSRF, HTTP, PyMongo)
│   ├── extensions.py             # MongoManager and CSRFProtect instances
│   ├── logging_config.py         # Structured JSON logging with secret redaction
│   ├── ai/                       # Key pools, Gemini/Groq clients, router, prompts, agents
│   ├── db/mongo.py               # MongoDB connection & per-collection index management
│   ├── models/                   # User, Event, EventPlan, AgentRun, AgentLog, Vendor, Assistant
│   ├── routes/                   # web.py (HTML pages) and api_v1.py (REST API & exports)
│   ├── schemas/                  # Pydantic input validation & strict AI output schemas
│   ├── security/                 # Auth decorators, Argon2id hashing, and rate limiters
│   ├── services/                 # Orchestrator, planning checks, PDF, intelligence, reporting
│   ├── static/                   # css/main.css and js/main.js
│   └── templates/                # Jinja2 templates (auth, dashboard, events, report, shared)
├── docs/                         # Architecture, implementation, progress, and test reports
├── scripts/                      # Legacy PostgreSQL-to-MongoDB migration utility
├── tests/                        # 18 Pytest modules (120 tests)
├── pyproject.toml                # PEP 621 dependencies, pytest config, Vercel entrypoint
├── requirements.txt              # References .[dev] (single source of truth in pyproject.toml)
├── run.py                        # Local dev & WSGI entrypoint (run:app)
└── vercel.json                   # Vercel function maxDuration configuration
```

---

## API Documentation

All `/api/v1/*` endpoints return standardized JSON envelopes (`{"data": ...}` or `{"error": {"code", "message"}}`). Authenticated mutations require a valid session cookie and `X-CSRFToken` header.

### Authentication

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/health` | Public | Application and MongoDB health check |
| `GET` | `/api/v1/auth/csrf` | Public | Retrieve CSRF token |
| `POST` | `/api/v1/auth/register` | Public + CSRF | Register a new user account |
| `POST` | `/api/v1/auth/login` | Public + CSRF | Authenticate and create session |
| `POST` | `/api/v1/auth/logout` | Session + CSRF | End current session |
| `GET` / `PATCH` | `/api/v1/auth/me` | Session (+ CSRF) | View or update user profile |
| `POST` | `/api/v1/auth/change-password` | Session + CSRF | Rotate account password |

### Events

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/events/prefill` | Session + CSRF | Extract structured event fields from natural language |
| `GET` / `POST` | `/api/v1/events` | Session (+ CSRF) | List owned events or create event and auto-start AI |
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/v1/events/<event_id>` | Owner (+ CSRF) | Retrieve, update, or delete an owned event |

### AI Planning

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` / `POST` | `/api/v1/events/<event_id>/ai/runs` | Owner (+ CSRF) | List AI runs or start a three-agent planning run |
| `GET` | `/api/v1/events/<event_id>/ai/runs/<run_id>` | Owner | Poll run status, stage progress, and logs |
| `POST` | `/api/v1/events/<event_id>/ai/runs/<run_id>/cancel` | Owner + CSRF | Cancel an active `pending` or `running` AI run |
| `GET` | `/api/v1/events/<event_id>/plans` | Owner | List all versioned `EventPlan` snapshots |
| `GET` | `/api/v1/events/<event_id>/plans/latest` | Owner | Fetch current `EventPlan` with workspace metrics |
| `GET` | `/api/v1/events/<event_id>/plans/<plan_id>` | Owner | Fetch a specific plan version |
| `GET` | `/api/v1/events/<event_id>/plans/compare` | Owner | Compare initial and latest plan versions |

### Schedule

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/schedule` | Owner + CSRF | Add a schedule item and revalidate |
| `PATCH` / `DELETE` | `/api/v1/events/<event_id>/plans/<plan_id>/schedule/<item_index>` | Owner + CSRF | Update or remove a schedule item |
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/schedule/reorder` | Owner + CSRF | Reorder schedule activities |
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/schedule/impact` | Owner + CSRF | Preview downstream overlap and dependency impact |

### Budget

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `PATCH` | `/api/v1/events/<event_id>/plans/<plan_id>/budget/<item_index>` | Owner + CSRF | Update estimated, actual, committed, paid, or lock state |

### Checklist

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/checklist` | Owner + CSRF | Add a checklist task |
| `PATCH` | `/api/v1/events/<event_id>/plans/<plan_id>/checklist/<item_index>` | Owner + CSRF | Edit checklist task details |
| `PATCH` | `/api/v1/events/<event_id>/plans/<plan_id>/checklist/<item_index>/status` | Owner + CSRF | Transition completion or approval status |
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/checklist/<item_index>/delay-impact` | Owner + CSRF | Preview downstream task delay impact |

### Vendors

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` / `POST` | `/api/v1/events/<event_id>/vendors` | Owner (+ CSRF) | List or create event vendors |
| `GET` / `PATCH` / `DELETE` | `/api/v1/events/<event_id>/vendors/<vendor_id>` | Owner (+ CSRF) | View, update, or delete a vendor |
| `PATCH` | `/api/v1/events/<event_id>/vendors/<vendor_id>/quotation` | Owner + CSRF | Update quoted price and currency |
| `PATCH` | `/api/v1/events/<event_id>/vendors/<vendor_id>/status` | Owner + CSRF | Update vendor booking status |
| `POST` | `/api/v1/events/<event_id>/vendors/extract-quote` | Owner + CSRF | Extract structured quote data from text or file |
| `POST` | `/api/v1/events/<event_id>/vendors/<vendor_id>/decision` | Owner + CSRF | Record `accept`, `reject`, or `verify_quote` decision |

### Assistant

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` / `POST` / `DELETE` | `/api/v1/events/<event_id>/assistant/messages` | Owner (+ CSRF) | Read, send, or clear event-aware assistant messages |
| `POST` | `/api/v1/events/<event_id>/assistant/proposals/<message_id>/confirm` | Owner + CSRF | Apply a confirmed assistant plan proposal |
| `POST` | `/api/v1/events/<event_id>/assistant/brainstorm` | Owner + CSRF | Generate event-grounded creative ideas |

### Intelligence

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/events/<event_id>/decision-room` | Owner | Fetch Decision Room timeline, diffs, readiness, and logs |
| `GET` | `/api/v1/events/<event_id>/intelligence` | Owner | Fetch risk intelligence, cost forecast, and approvals |
| `POST` | `/api/v1/events/<event_id>/simulate` | Owner + CSRF | Run stateless What-If scenario simulation |
| `GET` / `POST` | `/api/v1/events/<event_id>/approvals` | Owner (+ CSRF) | List or record human approvals |

### Sharing & Versioning

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/events/<event_id>/plans/<plan_id>/restore` | Owner + CSRF | Restore a historical plan as a new current version |
| `GET` | `/api/v1/events/<event_id>/report` | Owner | Fetch structured JSON report payload |
| `POST` / `DELETE` | `/api/v1/events/<event_id>/share` | Owner + CSRF | Create or revoke a hashed read-only share link (`/shared/<token>`) |

### Exports

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/events/<event_id>/exports/report.pdf` | Owner | Download complete multi-page ReportLab PDF report |
| `GET` | `/api/v1/events/<event_id>/exports/schedule.md` | Owner | Export schedule as Markdown |
| `GET` | `/api/v1/events/<event_id>/exports/schedule.ics` | Owner | Export schedule as RFC 5545 `.ics` calendar |
| `GET` | `/api/v1/events/<event_id>/exports/budget.csv` | Owner | Export formula-sanitized budget breakdown CSV |
| `GET` | `/api/v1/events/<event_id>/exports/checklist.csv` | Owner | Export formula-sanitized checklist CSV |
| `GET` | `/api/v1/events/<event_id>/exports/checklist.ics` | Owner | Export checklist deadlines as `.ics` calendar |

---

## Testing

Run Python bytecode compilation and the full Pytest suite (Windows PowerShell):

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts run.py
.\.venv\Scripts\pytest.exe -q
```

- **Verified Result:** `120 passed` across 18 test modules (`tests/test_agent_trio_2.py`, `tests/test_ai_phase3.py`, `tests/test_ai_phase4.py`, `tests/test_app_startup.py`, `tests/test_assistant.py`, `tests/test_auth_security.py`, `tests/test_auto_planning.py`, `tests/test_decision_room.py`, `tests/test_error_handlers.py`, `tests/test_event_prefill.py`, `tests/test_events.py`, `tests/test_mongo_and_providers.py`, `tests/test_pdf_export.py`, `tests/test_plan_workspace.py`, `tests/test_protected_routes.py`, `tests/test_ui_components.py`, `tests/test_validation_csrf.py`, `tests/test_vendors.py`).
- **Test Isolation:** Local runs use `mongomock` and mocked AI SDK responses unless `TEST_MONGODB_URI` is explicitly provided. GitHub Actions CI (`.github/workflows/ci.yml`) executes the full suite against a `mongo:7` service container.

---

## Security

- **Password Security:** Argon2id (`argon2-cffi`) with per-user salts.
- **Session & CSRF Protection:** `Flask-WTF` CSRF tokens on forms and API mutations; `HttpOnly`, `SameSite=Lax`, and `SESSION_COOKIE_SECURE=True` in `ProductionConfig`; `ProxyFix` enabled for reverse proxies.
- **Strict Ownership Enforcement:** All event-scoped routes and services verify `owner_user_id` via `get_user_event`, returning `404` on unauthorized access.
- **File, Export & Share Safety:** Quote uploads accept only UTF-8 `.txt`, `.md`, and `.csv` files up to `512 KB`; CSV cells neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`); share links store only SHA-256 token hashes and expose sanitized public summaries.
- **Structured Secret Redaction:** `StructuredLogFormatter` (`app/logging_config.py`) masks API keys (`AIza...`, `gsk_...`), MongoDB credentials, cookies, passwords, and Bearer tokens.

---

## Deployment

Agent Trio is configured for **Vercel** (`pyproject.toml` `[tool.vercel] entrypoint = "run:app"`, `vercel.json` `"maxDuration": 60`) backed by **MongoDB Atlas**.

- **Production URL:** [https://agent-trio-ruby.vercel.app](https://agent-trio-ruby.vercel.app)
- **Serverless Execution Mode:** When `VERCEL=1` is detected, `start_event_planning_async()` executes the reserved planning run synchronously in-request so serverless invocation termination does not cut off background threads.
- **Required Vercel Environment Settings:** Set `FLASK_ENV=production`, a 32+ character `SECRET_KEY`, `MONGODB_URI`, `MONGODB_DATABASE`, and your Gemini/Groq API keys in Vercel Project Settings, and permit Vercel's network access in MongoDB Atlas.

---

## Roadmap

### Completed
- Authenticated Flask + MongoDB platform with per-collection idempotent index recovery
- Three-agent orchestration (`Mastermind` -> `Workhorse` <-> `Devil's Advocate`) with bounded `<= 3` correction loop and Gemini/Groq key pools
- Natural-language Quick Pre-fill and Intelligent Event Intake
- Interactive Schedule, `Decimal` Budget, and Checklist workspaces with locking, impact previews, and exports (`.md`, `.csv`, `.ics`)
- Vendor management, safe AI quote extraction, and decision audit history
- Event-aware AI Assistant, brainstorming, Decision Room, Readiness Score, Risk Intelligence, What-If Simulator, Command Center, Human Approvals, and Complete PDF Export

### Planned
- Multi-user team collaboration and role-based event sharing
- Persistent What-If scenario snapshots and scheduled email/calendar reminders
- Automated browser end-to-end Playwright test suite and committed UI screenshots

---

## Contributing

1. Fork the repository and create a feature branch from `main`.
2. Set up a local `.venv`, copy `.env.example` to `.env`, and install dependencies with `pip install -r requirements.txt`.
3. Add or update Pytest tests for your changes and confirm `.\.venv\Scripts\pytest.exe -q` passes.
4. Open a pull request with a clear summary of your changes.

---

## License

No `LICENSE` file has been added to this repository yet; licensing terms have not been specified.

---

## Acknowledgements

Built with [Flask](https://flask.palletsprojects.com/), [MongoDB](https://www.mongodb.com/), [Pydantic](https://docs.pydantic.dev/), [Google Gemini](https://ai.google.dev/), [Groq](https://groq.com/), [ReportLab](https://www.reportlab.com/), and [Vercel](https://vercel.com/).
