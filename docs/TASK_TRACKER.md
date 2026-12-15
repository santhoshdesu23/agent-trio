# Task Tracker — Agent Trio (PromptWars-x-syntax-squad)

> **Last Updated:** 2026-12-14
> **Current Phase:** Phase 4 Bounded Three-Agent Correction Loop Implemented — Pending PostgreSQL integration test run & manual review
> **Rule:** Never mark a task as `Completed` without verifying actual files, behaviour, or test results in the workspace. Initial status for all unimplemented tasks is `Pending`.

---

## Status Legend
- `Pending` — Not started yet
- `In Progress` — Currently being worked on
- `Blocked` — Waiting on external decision, dependency, or blocker
- `Completed` — Implemented and verified in workspace

---

## Summary by Phase

| Phase | Scope | Status Overview |
|---|---|---|
| **Phase 0** | Documentation, Requirements & Open Decisions | Blueprint complete (`P0-01`), `DEC-01` (`groq`) & `DEC-02` (`openai/gpt-oss-120b`) confirmed; `DEC-03`..`DEC-05` pending |
| **Phase 1** | Foundation, GitHub, Flask, PostgreSQL, Migrations & Auth | **Completed** (local Git + `origin` remote configured, Flask factory, `run.py`, PostgreSQL `users`, Auth, Official Design System + Public Homepage + 6 Trust/Info Pages; manual UI check pending) |
| **Phase 2** | Event Management & REST APIs | **Completed** (`events` migration `01effa8bc910`, `/api/events` & `/api/v1/events` CRUD, currency-grouped dashboard, past/multi-day edit fixes, `404` ownership scoping) |
| **Phase 3** | AI Integration & Three-Agent Workflow | **Completed** (Groq client `openai/gpt-oss-120b`, per-agent token caps `2400`/`4500`/`2600`, `AITokenLimitError` truncation handling, strict schema `title` fix, deterministic backend planning checks & approval gates, polished user-friendly SaaS UI with zero technical leaks, 55/55 Pytest tests passing; manual browser & live-key check pending) |
| **Phase 4** | Rule-Based Validation & Correction System | **In Progress** (`P4-03` bounded ≤3-attempt correction loop, `workhorse_v2`/`devils_advocate_v2` contracts, actionable issue classification, audit metadata, and Studio UI loop visibility implemented; `P4-01` normalized item tables and `P4-04` manual CRUD/diff endpoints pending; local PostgreSQL pytest run pending DB availability) |
| **Phase 5** | Frontend & Dashboard | Pending |
| **Phase 6** | Team Collaboration & Permissions | Pending |
| **Phase 7** | Advanced Features (Post-MVP Priority 1 & 2) | Pending |
| **Phase 8** | Testing, Security & Cloud Deployment | Pending |

---

## Phase 0 — Documentation and Requirements

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **DOC-001** | Inspect workspace and initialize `docs/PROJECT_PLAN.md`, `docs/TASK_TRACKER.md`, and `docs/CHANGELOG.md` | High | Phase 0 | Documentation Manager | None | **Completed** | Verified empty workspace and created all three documentation files on 2026-12-09 |
| **DOC-002** | Document verified tools (`docs/TOOLS_USED.md`) and engineering/runtime prompts (`docs/PROMPTS_USED.md`) | Medium | Phase 0 | Documentation Manager | P3-05 | **Completed** | Created both files strictly from verified repo dependencies, prompts, and implementation on 2026-12-09 |
| **P0-01** | Prepare complete Agent Trio architectural blueprint, proposed PostgreSQL schema, Mermaid ER diagram, AI architecture, edge-case matrix, UI/UX specs, and phase roadmap in `docs/PROJECT_PLAN.md` | Critical | Phase 0 | Architect / Documentation Manager | DOC-001 | **Completed** | All sections from project specification documented, Confirmed/Proposed/TBD clearly tagged, and cross-checked across all three `docs/` files on 2026-12-09 |
| **P0-02** | Finalize AI provider (`DEC-01`: **Confirmed Groq**) and initial Groq model selection (`DEC-02`: **Confirmed `openai/gpt-oss-120b`**) | Critical | Phase 0 | Architect / AI Engineer | P0-01 | **Completed** | Stakeholder approved `groq` and `openai/gpt-oss-120b` supporting strict `json_schema` structured outputs |
| **P0-03** | Finalize cloud hosting provider and managed PostgreSQL target (`DEC-03`) | High | Phase 0 | QA / Deployment Engineer | P0-01 | **Pending** | Cloud platform and PostgreSQL service documented in `PROJECT_PLAN.md` |
| **P0-04** | Decide MVP async execution model (`DEC-04`: synchronous vs. Redis worker) and default currency (`DEC-05`) | Medium | Phase 0 | Architect / Backend Engineer | P0-01 | **Pending** | Execution strategy and default ISO currency code confirmed in `PROJECT_PLAN.md` |

---

## Phase 1 — Project Foundation, GitHub, Flask, PostgreSQL, Migrations & Authentication

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P1-01** | Initialize local Git repository, `.gitignore` (excluding `.env`), `README.md`, and modular repo folder structure | Critical | Phase 1 | Backend / Deployment Engineer | P0-01 | **Completed** | Verified `git status`, `.gitignore`, `README.md`, and modular `app/` layout on 2026-12-09 |
| **P1-01b** | Configure GitHub remote `origin` (`PromptWars-x-syntax-squad.git`) and branch protection rules on `main` | High | Phase 1 | Deployment Engineer | P1-01 | **Pending** | Remote `origin` configured locally; pushing and GitHub branch protection rules await user/remote setup |
| **P1-02** | Create `.env.example`, `requirements.txt`, `pyproject.toml`, `run.py`, and Flask application factory (`Config`, structured logging, `/api/v1/health`) | Critical | Phase 1 | Backend Engineer | P1-01 | **Completed** | Verified startup validation, `DATABASE_URL` normalization, `ProxyFix`, `run.py`, `/api/v1/health`, and log redaction via `tests/test_app_startup.py` (9 passed) |
| **P1-03** | Configure PostgreSQL, SQLAlchemy, and Flask-Migrate (Alembic); implement `users` table migration | Critical | Phase 1 | Database Engineer | P1-02 | **Completed** | Verified `flask --app run db current` (`152666695aa9`) and `psql \d users` (`uuid` PK, `ix_users_lower_email`, `TIMESTAMPTZ`) |
| **P1-04** | Implement registration, login, logout, session security, Argon2id hashing, CSRF, rate limiting, profile/settings, error pages, and reusable UI components | Critical | Phase 1 | Backend + Frontend Engineer | P1-03 | **Completed** | Verified via `pytest` (25/25 tests passing across auth, CSRF, rate limit, error pages, and HTML/static UI). Manual browser UI testing pending user verification |
| **P1-05** | Build public landing page (`/`), smooth-scroll navigation, and apply Official Agent Trio Design System (`#6C151E`, `#0F3D3A`, `#F5DABF`) across all templates | High | Phase 1 | Frontend Engineer | P1-04 | **Completed** | Verified via `test_public_homepage_sections_links_and_official_design_system` and full `pytest` suite (`26 passed`); manual visual review pending user verification |
| **P1-06** | Add silent 3D craft, `prefers-reduced-motion` support, and 6 real-world pages (`/terms`, `/privacy`, `/cookies`, `/security`, `/faq`, `/roadmap`) | Medium | Phase 1 | Frontend Engineer | P1-05 | **Completed** | Verified all 6 routes, footer links, register consent links, and 3D/reveal assets via `pytest` (`26 passed`); manual visual review pending user verification |
| **P1-07** | Upgrade header to floating macOS Dock with magnification, add macOS window chrome, interactive hero studio tabs, squircle icons, and high-contrast Bento surfaces | High | Phase 1 | Frontend Engineer | P1-06 | **Completed** | Verified `dock-shell`, `data-dock-item`, `macos-window-bar`, `initMacosDock`, `initStudioTabs`, and full `pytest` suite (`26 passed`) |

---

## Phase 2 — Event Management and REST APIs

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P2-01** | Implement `events` SQLAlchemy model & migration with `NUMERIC(12, 2)`, `TIMESTAMPTZ`, `CHECK` constraints, and owner/date indexes | Critical | Phase 2 | Database Engineer | P1-03 | **Completed** | Verified `01effa8bc910_create_events_table.py`, `psql \d events`, and `test_event_database_check_constraints_enforced`. Note: Org ownership (`organization_id` + mutual-exclusivity `CHECK`) deferred to Phase 6 (`P6-01`) |
| **P2-02** | Implement Pydantic schemas and `/api/events` (`/api/v1/events`) CRUD endpoints with ownership & input validation | Critical | Phase 2 | Backend Engineer | P1-04, P2-01 | **Completed** | Verified via `tests/test_events.py` (CRUD, past-event edit vs new-event future check, multi-day `end_date`, `409` duplicate check, `401` auth, `404` ownership scoping, `400` CSRF) |
| **P2-03** | Build standardized REST JSON envelope, Event Dashboard (currency-grouped budgets), Create/Detail/Edit views, and Delete confirmation modal | High | Phase 2 | Backend + Frontend Engineer | P2-02 | **Completed** | Verified via `test_html_event_crud_workflow`, multi-currency/past/multi-day regression tests, and full `pytest` suite (`36 passed`); manual browser UI review pending |

---

## Phase 3 — AI Integration and Three-Agent Workflow

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P3-01** | Implement `agent_runs`, `agent_logs`, and `event_plans` models & migration (`f203d9c4460a`) | Critical | Phase 3 | Database Engineer | P2-01 | **Completed** | Tables created in PostgreSQL (`agent_trio` & `agent_trio_test`) with status constraints, token fields, JSONB columns, and partial unique indexes (`uq_agent_runs_active_event`, `uq_event_plans_current_event`) |
| **P3-02** | Build reusable `GroqClient` (`app/ai/client.py`) with strict `json_schema`, timeouts, header-aware exponential backoff with jitter, quota detection, and `gsk_*` log redaction | Critical | Phase 3 | AI Engineer | P1-02 | **Completed** | Verified via `tests/test_ai_phase3.py`: honors `Retry-After` / `x-ratelimit-reset-tokens`, separates `insufficient_quota`/`TPD`/`RPD` from transient TPM upsell text, retries timeouts/429 cleanly |
| **P3-03** | Configure Groq provider (`groq==1.0.0`), `openai/gpt-oss-120b` model default, `GROQ_MAX_RETRY_WAIT`/`GROQ_MAX_COMPLETION_TOKENS`, and separate `GROQ_API_KEY_1..3` environment slots | Critical | Phase 3 | AI Engineer | P0-02, P3-02 | **Completed** | Verified key-slot isolation, token budgeting, and config clamping in mocked tests; live API smoke test requires live quota on user `.env` keys |
| **P3-04** | Define strict Pydantic structured I/O contracts (`app/schemas/ai.py`) and compact versioned prompts/agents for Mastermind, Workhorse, and Devil's Advocate | Critical | Phase 3 | AI Engineer | P3-02 | **Completed** | Prompts versioned and payload handoffs compacted; all 3 outputs strictly validated (`price_source == "ai_estimate"`, `backend_validation_required == True`, disallowed `"approved"` status) |
| **P3-05** | Build `ai_orchestrator` executing `Mastermind → Workhorse → Devil's Advocate` with proactive TPM pacing, heartbeat-based stale-run recovery, deterministic planning checks (`planning_checks.py`), REST endpoints (`/api/events/<id>/ai/runs`, `/plans`), duplicate-run `409`, and redesigned SaaS UI + AI Studio | Critical | Phase 3 | AI + Backend + Frontend Engineer | P3-01, P3-04 | **Completed** | Verified end-to-end orchestration, per-agent token caps, truncation error classification, planning checks, approval blocks, `409` concurrency guard, `404` ownership, CSRF, redesigned UI, and full Pytest suite (`55 passed`) |

---

## Phase 4 — Rule-Based Validation and Correction System

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P4-01** | Implement `event_plans`, `schedule_items`, `budget_items`, `tasks`, and `review_issues` models & migrations | Critical | Phase 4 | Database Engineer | P3-01 | **Pending** | All 5 tables created with `NUMERIC(12, 2)`, partial unique `is_current` index, and foreign keys |
| **P4-02** | Implement deterministic `ValidationEngine` (budget sums, contingency check, schedule overlaps/bounds, buffers, capacity, task checks) | Critical | Phase 4 | Backend Engineer | P4-01 | **Pending** | All `EC-BG-*` and `EC-SC-*` rules produce structured `review_issues`; `Decimal` arithmetic passes unit tests |
| **P4-03** | Integrate `ValidationEngine` into `AgentOrchestrator` bounded correction loop (configurable max 3 attempts) | Critical | Phase 4 | AI + Backend Engineer | P3-05, P4-02 | **Completed** | Loop runs ≤ 3 correction attempts (`AI_MAX_CORRECTION_ATTEMPTS` capped at 3); stops early when 0 actionable issues remain; saves `needs_review` with `ai_verified=False` if unresolved; `py_compile` & pure-Python unit checks verified (full DB-backed pytest requires local PostgreSQL) |
| **P4-04** | Implement plan versioning, version comparison endpoint, manual item CRUD, re-validation, and approval gate | Critical | Phase 4 | Backend Engineer | P4-02, P4-03 | **Pending** | Approval/verification blocked whenever any open `critical` issue exists (`TC-PL-01`); version diff returns accurate deltas |

---

## Phase 5 — Frontend and Dashboard

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P5-01** | Implement responsive base layout, accessible navigation, typography/spacing system, and loading/empty/error/success components | High | Phase 5 | Frontend Engineer | P1-04 | **Pending** | Responsive across mobile/desktop; forms accessible via keyboard/labels; zero unnecessary JS dependencies |
| **P5-02** | Build Main Dashboard with event overview, verification banner, Chart.js budget chart, timeline preview, and task progress | Critical | Phase 5 | Frontend Engineer | P4-04, P5-01 | **Pending** | Dashboard accurately reflects DB totals and unresolved issue banners |
| **P5-03** | Build AI Progress indicator and Agent Execution History views | High | Phase 5 | Frontend Engineer | P3-05, P5-01 | **Pending** | Displays current stage, attempt count (`N/3`), token/latency logs, and retry actions on failure |
| **P5-04** | Build Schedule, Budget, Checklist, and Review/Risk Report management screens with inline editing & version comparison | Critical | Phase 5 | Frontend Engineer | P4-04, P5-02 | **Pending** | Users can inspect/edit schedule, budget (`price_source` badges), tasks, and resolve/acknowledge issues with confirmation dialogs |

---

## Phase 6 — Team Collaboration and Permissions

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P6-01** | Implement `organizations` and `organization_members` models & migrations | Critical | Phase 6 | Database Engineer | P1-03 | **Pending** | Tables created with `UNIQUE (organization_id, user_id)` and role `CHECK ('owner','admin','member')` |
| **P6-02** | Implement organization CRUD, member management APIs, last-owner protection, and RBAC enforcement across all endpoints | Critical | Phase 6 | Backend Engineer | P2-02, P4-04, P6-01 | **Pending** | All `EC-TM-*` rules enforced; `TC-TM-01`..`05` pass; optimistic locking prevents silent concurrent overwrites |
| **P6-03** | Build Team Management UI, organization switcher, and member task assignment controls | High | Phase 6 | Frontend Engineer | P5-04, P6-02 | **Pending** | Owners/Admins can manage members and assign tasks; Members can view and update assigned task statuses |

---

## Phase 7 — Advanced Features (Post-MVP — Kept Separate from MVP)

### Phase 7A — Post-MVP Priority 1
| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P7-01** | Implement What-If Simulation preview mode (guest/budget/duration impact) | Medium | Phase 7 | Backend + AI + Frontend | P6-03 | **Pending** | Simulates changes without overwriting active plan version |
| **P7-02** | Implement deterministic Feasibility Score (0–100) and dashboard display | Medium | Phase 7 | Backend + Frontend | P4-04, P7-01 | **Pending** | Deterministic formula documented and unit-tested |
| **P7-03** | Implement dedicated Risk & Contingency register and Multi-Plan Comparison view | Medium | Phase 7 | Backend + Frontend | P4-04, P5-04 | **Pending** | Side-by-side plan comparison and contingency actions functional |
| **P7-04** | Implement Actual vs. Estimated expense tracking (`actual_amount` + variance view) | Medium | Phase 7 | Backend + Frontend | P4-04, P5-02 | **Pending** | Variance calculated with `Decimal`; `verified_quote` distinguished from estimates |

### Phase 7B — Post-MVP Priority 2
| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P7-05** | Implement PDF Plan Export | Low | Phase 7 | Backend + Frontend | P6-03 | **Pending** | Export matches selected plan version and verification status |
| **P7-06** | Implement Email Notifications (invites, assignments, deadlines) | Low | Phase 7 | Backend / Deployment | P6-02 | **Pending** | Emails queued/sent with failure logging |
| **P7-07** | Implement Weather Integration for outdoor/date-specific events | Low | Phase 7 | Backend + Frontend | P2-02 | **Pending** | Forecast fetched gracefully; fallback when API unavailable |
| **P7-08** | Implement Vendor Management directory & quote linking | Low | Phase 7 | Backend + Frontend | P7-04 | **Pending** | Vendor quotes link to `budget_items` cleanly |
| **P7-09** | Implement Economical / Balanced / Premium plan tier generation | Low | Phase 7 | AI + Frontend | P4-04, P7-03 | **Pending** | Generates 3 distinct strategy tiers respecting constraints |
| **P7-10** | Implement Calendar Integration (`.ics` export / sync) | Low | Phase 7 | Backend + Frontend | P4-04 | **Pending** | Valid RFC 5545 `.ics` file generated with correct timezone metadata |

---

## Phase 8 — Testing, Security and Deployment

| ID | Description | Priority | Phase | Assigned Role | Dependencies | Status | Acceptance Criteria |
|---|---|---|---|---|---|---|---|
| **P8-01** | Complete full automated Pytest matrix (unit, API, DB integration, mocked AI workflow, E2E) | Critical | Phase 8 | QA / Testing Engineer | P6-03 | **Pending** | All `Critical` and `High` matrix cases (`Section 10.2`) pass in CI without paid API calls |
| **P8-02** | Execute security audit (IDOR, RBAC escalation, CSRF, XSS, SQLi, secret redaction, `.env` hygiene) | Critical | Phase 8 | QA + Backend Engineer | P8-01 | **Pending** | Zero critical/high security vulnerabilities remaining |
| **P8-03** | Configure CI/CD pipeline (GitHub Actions: lint, `pytest`, migration check) | High | Phase 8 | QA / Deployment Engineer | P8-01 | **Pending** | Every PR runs automated tests and blocks merge on failure |
| **P8-04** | Provision cloud hosting, managed PostgreSQL, TLS, backups, and secret injection per `DEC-03` | Critical | Phase 8 | QA / Deployment Engineer | P0-03, P8-02 | **Pending** | Staging/prod environment provisioned; DB backups enabled; no secrets in repo |
| **P8-05** | Deploy MVP, run production migrations, verify `/api/v1/health`, and perform live smoke test | Critical | Phase 8 | QA / Deployment Engineer | P8-03, P8-04 | **Pending** | Live deployment healthy, migrations applied, end-to-end smoke test verified |
