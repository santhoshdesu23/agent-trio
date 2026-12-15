# Changelog — Agent Trio (PromptWars-x-syntax-squad)

All notable documentation, architecture, database, and implementation changes to this project will be documented in this file.

> **Policy:** Only completed and verified changes (documentation milestones or tested implementation work) are recorded under released/milestone entries. Planned features are never listed as implemented.

---

## [Unreleased]

- *Remaining Phase 4+ items (normalized `schedule_items` / `budget_items` / `tasks` / `review_issues` tables, manual item CRUD & version diffing, Team Collaboration RBAC, Cloud Deployment) remain planned.*

---

## [0.6.0] - 2026-12-14 (Phase 4: Bounded Three-Agent Feedback & Correction Loop)

### Added
- **Bounded 3-Attempt Correction Loop (`app/services/ai_orchestrator.py`):**
  - Orchestrates `Mastermind` (once) → `Workhorse` → `Devil's Advocate` → deterministic `evaluate_plan_consistency` + `merge_review_issues` + `classify_actionable_issues`.
  - Automatically sends structured feedback (`previous_workhorse_output`, `devils_advocate_findings`, `backend_validation_findings`, `required_corrections`, and preservation instructions) to Workhorse when actionable issues remain, and re-reviews with Devil's Advocate and backend checks.
  - Strictly bounded to `AI_MAX_CORRECTION_ATTEMPTS` (default and hard cap `3`); stops early when zero actionable issues remain; saves unresolved runs honestly as `needs_review` with `ai_verified=False`.
- **Actionable Issue Classification & Diffing (`app/services/planning_checks.py`, `app/schemas/ai.py`):**
  - Added `requires_correction` and `non_blocking_suggestions` to Devil's Advocate schema (`devils_advocate_v2`) to separate critical/high blockers from cosmetic suggestions and external-verification gates (`UNVERIFIED_MARKET_PRICES`, `UNVERIFIED_VENUE_CAPACITY`).
  - Added `classify_actionable_issues()` and `diff_review_issues()` to track resolved vs unresolved issues across attempts.
- **Per-Attempt Audit Metadata (`app/models/ai.py`):**
  - Recorded `correction_attempt` (`0..3`), `execution_sequence`, feedback summaries, and stage statuses in `AgentLog` execution metadata and exposed `correction_attempts_used`, `max_correction_attempts`, and `correction_summary` in `AgentRun.to_dict()`.
- **Agent Trio Studio Loop Visibility (`app/templates/events/detail.html`, `app/static/js/main.js`, `app/static/css/main.css`):**
  - Displays per-agent loop states (`Generating`, `Corrected`, `Reviewing`, `Issues Detected`, `Passed`), `Correction Attempt N/3`, feedback returned to Workhorse, resolved vs unresolved issues, and honest `Draft` / `Needs Review` plan status.
- **Phase 4 Test Suite (`tests/test_ai_phase4.py`):**
  - Added 10 unit and mocked integration tests covering clean first review, 1st/2nd correction passes, 3-attempt cap, `needs_review` fallback, deterministic catch of false AI pass, invalid correction preservation of prior versions, transient retry vs correction separation, and provider timeout handling.

---

## [0.5.5] - 2026-12-09 (Tools & Prompts Documentation)

### Added
- Created `docs/TOOLS_USED.md` documenting verified programming languages, Flask/Python packages (`requirements.txt`), PostgreSQL databases/tables, Groq `gpt-oss-120b` API setup, Antigravity IDE/assistant, external font/Git services, and planned future tools separately.
- Created `docs/PROMPTS_USED.md` documenting verified Phase 0–3 engineering, UI/UX, debugging, and reliability prompts alongside runtime system prompts (`mastermind_v1`, `workhorse_v1`, `devils_advocate_v1`).

### Modified
- Updated `docs/TASK_TRACKER.md` (`DOC-002`) and `docs/CHANGELOG.md`.

---

## [0.5.4] - 2026-12-09 (Final Frontend Polish & Technical Jargon Removal)

### Added
- **Complete Page & Component CSS Styles (`app/static/css/main.css`):** Added styling for `.error-card`, `.error-code`, `.error-actions`, `.roadmap-list`, `.roadmap-item`, `.faq-list`, `.faq-item`, `.faq-question`, `.faq-answer`, `.legal-meta`, `.legal-section`, and `.royal-divider`, plus mobile layout rules.
- **Form & Tab UX Polish (`app/templates/components/_macros.html`, `app/templates/events/form.html`, `app/static/js/main.js`):** Added `attrs` pass-through on `form_field`, currency `<datalist id="common-currencies">` suggestions and numeric bounds (`step`/`min`) on event creation/editing forms, `pageshow` button/spinner reset on browser history navigation, ArrowLeft/ArrowRight keyboard switching on studio tabs, and double-submit protection on confirmation modals.

### Modified
- **User-Friendly Frontend Copy (`app/templates/components/_footer.html`, `app/templates/home/index.html`, `app/templates/events/detail.html`, `app/templates/pages/roadmap.html`, `app/templates/pages/faq.html`, `app/templates/pages/security.html`, `app/static/js/main.js`):**
  - Removed GitHub links, `.env` / `GROQ_API_KEY_*` configuration variable names, provider names (`Groq`), key slots (`Key Slot 1..3`), internal run UUIDs, model strings, raw token/millisecond counters, and internal phase labels from user-facing UI templates and JavaScript notifications.
  - Updated `roadmap.html` and `faq.html` statuses honestly and added plain-English progress, error, and empty states.
  - Updated `tests/test_ai_phase3.py` UI assertions to verify `"Key Slot"`, `"GROQ_API_KEY"`, and model strings are hidden from rendered HTML.

---

## [0.5.3] - 2026-12-09 (Workhorse Output Reliability, Token Limits & Planning Checks)

### Fixed
- **Strict JSON Schema Missing `title` Property Bug (`app/ai/client.py`):** Fixed `_enforce_strict_schema_node()` stripping `"title"` field definitions inside `"properties"` maps (`WorkhorseScheduleItem.title`, `WorkhorseChecklistTask.title`, `DevilsAdvocateIssue.title`), keeping all mandatory fields intact in schema `properties` and `required`.
- **Workhorse Completion-Token Truncation & Classification (`app/ai/client.py`, `app/ai/agents.py`, `app/config.py`, `app/__init__.py`, `.env.example`, `app/services/ai_orchestrator.py`):**
  - Added per-agent completion token limits (`GROQ_MAX_TOKENS_MASTERMIND=2400`, `GROQ_MAX_TOKENS_WORKHORSE=4500`, `GROQ_MAX_TOKENS_DEVILS_ADVOCATE=2600`).
  - Added `AITokenLimitError` (`502 AI_TOKEN_LIMIT_REACHED`, zero auto-acceptance of partial JSON) for both `finish_reason == "length"` responses and Groq `400 json_validate_failed` truncation errors, while recording exact token usage from failed/truncated responses into `AgentLog` and `AgentRun`.

### Added
- **Deterministic Backend Planning Checks (`app/services/planning_checks.py`, `app/models/ai.py`, `app/services/ai_orchestrator.py`):**
  - Added `verify_event_timing_and_timezone()`, `evaluate_plan_consistency()`, `merge_review_issues()`, and `is_plan_approvable()` enforcing exact `Decimal` budget summation vs `event.budget_total`, currency matching, unrealistic per-person catering detection, timezone & event-window validation, schedule overlap/bound checks, minimum setup/teardown durations (`15m`), pre-event checklist vs event-day schedule separation, and open `UNVERIFIED_MARKET_PRICES` / `UNVERIFIED_VENUE_CAPACITY` gates while preserving all Devil's Advocate findings.
  - Added `has_critical_issues` and `approvable` properties to `EventPlan.to_dict()`.
- **Expanded Prompt Guidance & Tests (`app/ai/prompts.py`, `tests/test_ai_phase3.py`):** Explicitly listed mandatory nested field names (`title`, `resource_requirements`, `planning_assumptions`) and added `local_start`/`local_end` timezone context; added tests for per-agent token limits, `finish_reason='length'` & `400` truncation, missing nested `title` rejection, and planning checks (`55/55` tests passing).

---

## [0.5.2] - 2026-12-09 (Code Review Fixes — Schema Truncation, Lease Heartbeat, Retry Cap & Redaction)

### Fixed
- **Groq `json_validate_failed` & Completion Budget (`app/ai/client.py`, `app/config.py`, `app/__init__.py`, `.env.example`):**
  - Raised default `GROQ_MAX_COMPLETION_TOKENS` from `2200` to `4096` (clamped `1024..8192`) because `openai/gpt-oss-120b` counts reasoning tokens within completion limits and live `Workhorse` logs reached `2,339` completion tokens.
  - Mapped Groq `BadRequestError` `code: "json_validate_failed"` to `AIValidationError` (`validation_error`, capturing redacted `failed_generation` excerpt), and stripped `"default"` / `"title"` metadata in `_enforce_strict_schema_node()`.
- **Heartbeat-Based Stale-Run Lease Recovery (`app/services/ai_orchestrator.py`):** Replaced the fixed 10-minute wall-clock timeout with `_compute_run_lease_seconds()` (derived dynamically from `GROQ_TIMEOUT`, `GROQ_MAX_RETRIES`, `GROQ_MAX_RETRY_WAIT`) and `_latest_run_activity()` checking latest stage `AgentLog.created_at` heartbeat so legitimate multi-stage runs cannot be closed prematurely. Wrapped final `EventPlan` persistence in `SQLAlchemyError` rollback/failure recovery and extracted `_execute_agent_stage()`.
- **Strict Retry Ceiling (`app/ai/client.py`):** Clamped `_compute_backoff_delay()` strictly to `<= self.retry_max_wait_seconds` (removing the extra `+ 1.0` margin).
- **Blank `.env` Fallback & Secret Redaction (`app/__init__.py`, `app/logging_config.py`):** Added `"groq"` fallback when `.env` defines an empty `AI_PROVIDER=`, added `Bearer` and JSON-quoted credential patterns to `redact_sensitive_text()`, and set `httpx`/`httpcore`/`groq` loggers to `WARNING`.

### Added
- Added 4 targeted code-review regression tests in `tests/test_ai_phase3.py` (`52/52` tests passing).

---

## [0.5.1] - 2026-12-09 (Groq Rate-Limit Resilience & SaaS UI/UX Redesign)

### Added
- **Groq Header-Aware Backoff, Pacing & Quota Handling (`app/ai/client.py`, `app/services/ai_orchestrator.py`):**
  - Added `parse_duration_seconds()` (`18.9375s`, `1m5.5s`, `500ms`), `extract_rate_limit_headers()`, `extract_retry_after_from_exception()`, and `is_permanent_quota_error()` (accurately separating daily/billing `insufficient_quota`/`TPD`/`RPD` errors from transient TPM errors that include Groq's console upgrade URL).
  - Added `AIQuotaExceededError` (`429 AI_QUOTA_EXHAUSTED`, non-retried) and `GROQ_MAX_RETRY_WAIT` (`25.0s`) + `GROQ_MAX_COMPLETION_TOKENS` (`2200`) configuration bounds in `.env.example`, `app/config.py`, and `app/__init__.py`.
  - Added proactive inter-stage TPM pacing (`_pace_between_stages()`) using Groq `x-ratelimit-remaining-tokens` and `x-ratelimit-reset-tokens` headers, plus abandoned stale-run recovery (`> 10m`) alongside strict `409 DUPLICATE_RUN` concurrency guards.
- **Automated Reliability Tests (`tests/test_ai_phase3.py`):**
  - Added 4 tests covering Groq duration parsing, `Retry-After` jittered retry recovery, long reset fast-fail, permanent quota fail-fast, proactive TPM header pacing, and stale abandoned run recovery (`48/48` passing tests total).

### Modified
- **Prompt & Payload Token Optimization (`app/ai/prompts.py`):** Compacted `build_workhorse_payload()` and `build_devils_advocate_payload()` projections and tightened system prompt output bounds to fit comfortably within shared organization 8,000 TPM windows on `openai/gpt-oss-120b`.
- **Complete SaaS UI/UX Redesign (`app/static/css/main.css`, `app/static/js/main.js`, `app/templates/home/index.html`, `app/templates/events/detail.html`):**
  - Refined official Bordeaux (`#6C151E`), Green (`#0F3D3A`), and Cream (`#F5DABF`) design system onto crisp porcelain (`#FBF8F4`) & elevated white (`#FFFFFF`) surfaces with hairline borders, tabular numerals, focused input rings, refined floating dock navigation bar, streamlined card window headers, live capability statuses on the homepage, and running/failed visual states on AI Planning Studio agent cards & severity-accented Devil's Advocate cards.
- **Documentation:** Updated `docs/PROJECT_PLAN.md`, `docs/TASK_TRACKER.md`, and `docs/CHANGELOG.md`.

### Database Changes
- *None (existing `agent_runs`, `agent_logs`, and `event_plans` schema preserved).*

---

## [0.5.0] - 2026-12-09 (Phase 3 — Groq Integration & Three-Agent AI Workflow)

### Added
- **Groq SDK & Environment Configuration:**
  - Added `groq==1.0.0` to `requirements.txt` and added `AI_PROVIDER=groq`, `GROQ_API_KEY_1..3`, `GROQ_MODEL=openai/gpt-oss-120b`, `GROQ_TIMEOUT=45`, `GROQ_MAX_RETRIES=2` placeholders to `.env.example`, `app/config.py`, and `app/__init__.py`.
  - Extended `redact_sensitive_text()` (`app/logging_config.py`) to redact `gsk_*` Groq API keys automatically.
- **Database Models & Migration (`agent_runs`, `agent_logs`, `event_plans`):**
  - Created `AgentRun`, `AgentLog`, and `EventPlan` models (`app/models/ai.py`) with `agent_runs` and `plans` relationships on `Event` (`app/models/event.py`).
  - Added and applied Alembic migration `migrations/versions/f203d9c4460a_create_agent_runs_agent_logs_and_event_.py` including partial unique indexes `uq_agent_runs_active_event` (active-run duplicate guard) and `uq_event_plans_current_event`.
- **Structured Agent Schemas, Groq Client & Agents:**
  - Added strict Pydantic contracts (`MastermindOutput`, `WorkhorseOutput`, `DevilsAdvocateOutput` and nested item schemas) in `app/schemas/ai.py`, enforcing `price_source == "ai_estimate"` and `backend_validation_required == True` and prohibiting unverified `"approved"` review statuses.
  - Added reusable `GroqClient` (`app/ai/client.py`) with strict `json_schema` enforcement, bounded transient retries (`APITimeoutError`, `RateLimitError`, 5xx/connection errors), fast failures on auth/bad-request/malformed-JSON/Pydantic errors, token accounting, and key redaction.
  - Added versioned prompts (`app/ai/prompts.py`) and independent `MastermindAgent` (`GROQ_API_KEY_1`), `WorkhorseAgent` (`GROQ_API_KEY_2`), and `DevilsAdvocateAgent` (`GROQ_API_KEY_3`) classes (`app/ai/agents.py`).
- **Orchestrator, REST APIs & AI Planning Studio UI:**
  - Added `app/services/ai_orchestrator.py` executing sequential `Mastermind -> Workhorse -> Devil's Advocate`, duplicate active-run protection (`409 DUPLICATE_RUN`), versioned draft `EventPlan` creation (`ai_verified=False`), and failure isolation that persists failed `AgentRun`/`AgentLog` records without saving partial plans.
  - Added authenticated, CSRF-protected, ownership-scoped (`404` cross-user) endpoints under both `/api/events/<event_id>/...` and `/api/v1/events/<event_id>/...` in `app/routes/api_v1.py`: `POST /ai/runs`, `GET /ai/runs`, `GET /ai/runs/<run_id>`, `GET /plans`, `GET /plans/latest`, `GET /plans/<plan_id>`.
  - Integrated the interactive Bordeaux/Green/Cream **AI Planning Studio** into `app/templates/events/detail.html`, `app/routes/web.py`, `app/templates/base.html` (`<meta name="csrf-token">`), `app/static/js/main.js` (`initAiStudio`), and `app/static/css/main.css`.
- **Automated Tests:**
  - Added `tests/test_ai_phase3.py` (8 mocked tests covering schemas, independent agents & key slots, malformed JSON, bounded timeout/429 retries, auth error redaction, full orchestration, version rotation, mid-run failure recovery, `409` duplicate block, `401`/`400`/`404` security, and AI Studio HTML rendering). Verified `44/44` total tests passing in Pytest.

### Modified
- Updated `docs/PROJECT_PLAN.md` (`DEC-02` confirmed as `openai/gpt-oss-120b`, updated `.env.example` & screen status table), `docs/TASK_TRACKER.md` (`P0-02`, `P3-01`..`P3-05`), and `docs/CHANGELOG.md`.

### Fixed
- Added optional `include_outputs: bool = True` parameter to `EventPlan.to_dict()` (`app/models/ai.py`) so `GET /api/events/<event_id>/plans` returns lightweight version summaries cleanly.

### Database Changes
- Added PostgreSQL tables `agent_runs`, `agent_logs`, and `event_plans` via Alembic migration `f203d9c4460a`.

### Removed
- Replaced the static Phase 2 "Coming Next / AI Planning Studio" aside on `app/templates/events/detail.html` with the interactive Phase 3 AI Planning Studio.

---

## [0.4.1] - 2026-12-09 (Phase 2 Bug Fixes — Currency Grouping, Past/Multi-Day Edits & 404 Scoping)

### Added
- Added `end_date` field support across `EventCreateInput`, `EventUpdateInput`, `EventPatchInput`, `Event.to_dict()`, and `app/templates/events/form.html` for accurate multi-day event editing.
- Added `EventUpdateInput` (`_require_future_start = False`) in `app/schemas/event.py` so existing past events can be edited while preserving future-date validation for newly created events and `end_at > start_at` checks on all edits.
- Added regression tests in `tests/test_events.py` for mixed-currency dashboard grouping, past-event editing vs. new-event rejection, multi-day timezone/duration preservation, and `404` ownership responses (total: 36 passing tests).

### Modified
- Updated `dashboard()` (`app/routes/web.py`) and `app/templates/dashboard/index.html` to group budget totals by currency with matching symbols/codes instead of summing across distinct currencies, and to display multi-day date/time ranges cleanly on cards and `app/templates/events/detail.html`.
- Updated `app/services/event_service.py`, `app/routes/api_v1.py`, and `app/routes/web.py` so missing or unowned events consistently return `404` on both API and HTML endpoints.
- Updated `docs/TASK_TRACKER.md` (`P2-02`, `P2-03`).

### Fixed
- Fixed mixed-currency budget summation bug on the Event Dashboard.
- Fixed blocked edits on existing past events while retaining future-start enforcement on creation.
- Fixed multi-day event editing silently truncating event duration when saving unchanged dates/times.
- Fixed inconsistent `403` vs `404` responses leaking UUID existence across user boundaries.

### Database Changes
- *None (existing `events` table and migrations preserved).*

### Removed
- *None.*

---

## [0.4.0] - 2026-12-09 (Phase 2 — Event Management & Core REST APIs)

### Added
- **Database Model & Migration (`events`):**
  - Implemented `Event` SQLAlchemy model (`app/models/event.py`) with `UUID` PK, `owner_user_id` FK (`ON DELETE CASCADE`), `NUMERIC(12, 2)` `budget_total`, `TIMESTAMPTZ` `start_at`/`end_at`/`created_at`/`updated_at`, check constraints (`ck_events_end_after_start`, `ck_events_guest_count_positive`, `ck_events_budget_positive`, `ck_events_valid_status`), and indexes (`ix_events_owner_user_id`, `ix_events_start_at`, `ix_events_owner_start`, unique `ix_events_owner_unique_title_start`).
  - Added and applied Alembic migration `migrations/versions/01effa8bc910_create_events_table.py`.
- **Backend Validation, Service & REST APIs:**
  - Added Pydantic schemas (`EventCreateInput`, `EventPatchInput`, `EVENT_TYPES`) in `app/schemas/event.py` supporting date + start/end time or duration in minutes, ISO datetimes, Decimal budget validation, and future-date enforcement.
  - Added ownership-enforced service functions in `app/services/event_service.py` (`list_user_events`, `get_user_event`, `create_event`, `update_event`, `delete_event`, `merge_patch_with_event`).
  - Added authenticated, CSRF-protected REST endpoints at both `/api/events` and `/api/v1/events` (`GET`, `POST`, `GET /<id>`, `PUT/PATCH /<id>`, `DELETE /<id>`) in `app/routes/api_v1.py`.
- **Event Management UI:**
  - Added reusable `choice_select_field` and `textarea_field` Jinja macros in `app/templates/components/_macros.html` and responsive event styles in `app/static/css/main.css`.
  - Replaced the Phase 1 dashboard placeholder (`app/templates/dashboard/index.html`) with the live Event Dashboard (summary metrics, event cards, empty state, and delete confirmation modal).
  - Created `app/templates/events/form.html` (shared Create/Edit view) and `app/templates/events/detail.html` (Event Details view + Phase 3 AI Planning Studio preview without Groq integration), wired via `/events`, `/events/new`, `/events/<id>`, `/events/<id>/edit`, and `/events/<id>/delete` in `app/routes/web.py`.
- **Automated Testing:**
  - Added `tests/test_events.py` covering API/v1 CRUD, validation edge cases, `409` duplicate events, `401`/`403` IDOR protection, CSRF rejection, PostgreSQL check constraints, and full HTML CRUD workflow (total: 33 passing tests).

### Modified
- Updated `app/models/user.py` (`events` relationship), `app/models/__init__.py`, `app/schemas/__init__.py`, `app/services/__init__.py`, `app/routes/__init__.py`, `app/__init__.py` (`api_events_bp`), and `app/templates/components/_header.html` (active nav highlighting for `/events*`).
- Updated `app/templates/home/index.html` and `app/templates/pages/roadmap.html` to reflect Event Planning as `Available Now`.
- Updated `docs/PROJECT_PLAN.md` (`DEC-01` Groq confirmation, `/api/events` endpoints, Screen status), and `docs/TASK_TRACKER.md` (`P2-01`, `P2-02`, `P2-03`).

### Fixed
- *None.*

### Database Changes
- Created `events` table (`01effa8bc910`) linked to `users(id)` with `NUMERIC(12, 2)`, `TIMESTAMPTZ`, check constraints, and indexes.

### Removed
- *None.*

---

## [0.3.3] - 2026-12-09 (macOS Dock Header & Expressive Royal Bento UI)

### Added
- Replaced standard top navbar with a floating frosted-glass **macOS Dock** header (`app/templates/components/_header.html`, `initMacosDock()` in `app/static/js/main.js`) featuring icon-labeled Dock items, spring magnification, active indicator dot, and neighbor-lift wave interaction.
- Added reusable `macos_window_bar` and `squircle_icon` macros in `app/templates/components/_macros.html` and applied macOS desktop window chrome across the Hero preview, Login, Register, Dashboard, Profile, and Contact panels.
- Added interactive segmented studio preview tabs (`Planning Trio`, `Sample Timeline`, `Budget Split`) in `app/templates/home/index.html` (`initStudioTabs()` in `app/static/js/main.js`).

### Modified
- Upgraded `app/static/css/main.css` with high-contrast Bento spotlight surfaces (Deep Green `#0F3D3A` and Velvet Bordeaux `#6C151E` blocks against `#F5DABF` Cream and `#FFFFFF` windows), 3D squircle icon badges, and ambient radial backdrop depth.
- Updated `tests/test_ui_components.py` to verify macOS Dock, window chrome, and studio tab behavior (26/26 Pytest tests passing).
- Updated `docs/TASK_TRACKER.md` (`P1-07`).

### Fixed
- *None.*

### Database Changes
- *None.*

### Removed
- *None.*

---

## [0.3.2] - 2026-12-09 (Silent 3D Craft & Real-World Informational Pages)

### Added
- Created 6 real-world informational and trust pages under `app/templates/pages/` and wired routes in `app/routes/web.py`:
  - `/terms` (`pages/terms.html` — Terms & Conditions)
  - `/privacy` (`pages/privacy.html` — Privacy Policy)
  - `/cookies` (`pages/cookies.html` — Cookie Policy)
  - `/security` (`pages/security.html` — Security & Trust)
  - `/faq` (`pages/faq.html` — Help Center & FAQ with accessible accordion)
  - `/roadmap` (`pages/roadmap.html` — Product Roadmap)
- Added tactile 3D CSS depth (layered 3D `.trio-showcase` card stage, beveled medallions, button elevation, card hover lift, ornamental `.royal-divider`) and silent `IntersectionObserver` scroll reveal (`initScrollReveal()` in `app/static/js/main.js`) with full `prefers-reduced-motion` support.
- Added automated test `test_informational_and_legal_pages_render_with_shared_design` in `tests/test_ui_components.py` (total: 26 passing tests).

### Modified
- Expanded `app/templates/components/_footer.html` to a 4-column layout linking all legal, trust, FAQ, roadmap, navigation, and account pages.
- Added Terms & Conditions and Privacy Policy consent links on `app/templates/auth/register.html` and FAQ link on `app/templates/home/index.html`.
- Updated `docs/TASK_TRACKER.md` (`P1-06`).

### Fixed
- *None.*

### Database Changes
- *None.*

### Removed
- *None.*

---

## [0.3.1] - 2026-12-09 (Royal Typography & User-Friendly Copy Polish)

### Added
- Added editorial font pairing (`Playfair Display` for display headings and `Plus Jakarta Sans` for UI text, with system font fallbacks) in `app/templates/base.html` and `app/static/css/main.css`.

### Modified
- Refined visual hierarchy, spacing, hairline Cream borders, and symmetrical 4-column feature grid in `app/static/css/main.css` and `app/templates/home/index.html`.
- Replaced technical/engineering phase phrasing across `app/templates/home/index.html`, `app/templates/dashboard/index.html`, and `app/templates/components/_footer.html` with clear, non-technical product language (`Available Now` / `Coming Soon`).
- Updated UI copy assertions in `tests/test_auth_security.py` and `tests/test_ui_components.py` (all 25 Pytest tests passing).

### Fixed
- *None.*

### Database Changes
- *None.*

### Removed
- *None.*

---

## [0.3.0] - 2026-12-09 (Public Landing Page & Official Brand Design System)

### Added
- Created public homepage (`app/templates/home/index.html`) served at `GET /` with five sections: Home/Hero (with 3-agent collaboration visual), About (problem statement + Mastermind/Workhorse/Devil's Advocate cards), Services/Features (with honest `Available Now` vs. `Planned` status badges), How It Works (6-step workflow), and Contact/Repository section.
- Added reusable `section_heading`, `feature_card`, and `agent_card` Jinja macros in `app/templates/components/_macros.html`.
- Added automated test `test_public_homepage_sections_links_and_official_design_system` in `tests/test_ui_components.py` (total: 25 passing tests).

### Modified
- Replaced previous color tokens in `app/static/css/main.css` with the Official Agent Trio Design System (`#6C151E` Bordeaux, `#0F3D3A` Green, `#F5DABF` Cream, `#FFFFFF` surfaces) across all pages, buttons, forms, navigation, cards, alerts, badges, modals, and footer.
- Updated `app/templates/components/_header.html` (sticky Green header with Home, About, Services, How It Works, Contact, Login/Sign Up, and authenticated Dashboard/Profile/Sign out links), `app/templates/components/_footer.html`, `app/templates/base.html`, and `app/static/js/main.js` (auto-close mobile nav on section link click).
- Updated `GET /` in `app/routes/web.py` to render the public landing page instead of redirecting to `/login`.
- Updated `docs/PROJECT_PLAN.md` (Section 8.2) and `docs/TASK_TRACKER.md` (`P1-05`).

### Fixed
- *None.*

### Database Changes
- *None.*

### Removed
- *None.*

---

## [0.2.1] - 2026-12-09 (Phase 1 Review & Deployment Adjustments)

### Added
- Added unified root entry point `run.py` supporting both `python run.py` (development) and `gunicorn run:app` / `flask --app run` (WSGI/CLI).
- Added `normalize_database_url()` in `app/config.py` to normalize `postgres://` and `postgresql://` URIs to `postgresql+psycopg://` for `psycopg` v3 compatibility.
- Enabled `ProxyFix` middleware in `app/__init__.py` for non-debug/non-testing environments behind reverse proxies.
- Added unit tests for `normalize_database_url()` and `run.py` export in `tests/test_app_startup.py` (total: 24 passing tests).

### Modified
- Updated `README.md` and `run.py` docstring to use `python3 run.py` (`python3 run.py`, `flask --app run db upgrade`, `gunicorn run:app`).
- Updated `migrations/env.py` `get_engine()` to prefer `db.engine` over deprecated `db.get_engine()`.

### Fixed
- Eliminated Flask-SQLAlchemy `get_engine()` deprecation warning during migrations/tests.

### Database Changes
- *None.*

### Removed
- Removed redundant root `wsgi.py` in favor of the single `run.py` entry point.

---

## [0.2.0] - 2026-12-09 (Phase 1 — Foundation & Core Architecture)

### Added
- **Project Foundation & Configuration:**
  - Initialized modular Flask application factory (`app/__init__.py`, `wsgi.py`), environment-based configuration with fail-fast validation (`app/config.py`), extension registry (`app/extensions.py`), and structured JSON logging with automatic credential redaction (`app/logging_config.py`).
  - Added `.env.example` (placeholders only), `.gitignore` (excluding `.env`, `.venv/`, caches, logs), `requirements.txt`, `pyproject.toml`, and `README.md` with setup, database, migration, security, and testing instructions.
- **Database & Migrations:**
  - Configured PostgreSQL + SQLAlchemy + Flask-Migrate (`migrations/versions/152666695aa9_create_users_table.py`).
  - Implemented `User` ORM model (`app/models/user.py`) with `UUID` primary key, lowercase unique email index (`ix_users_lower_email`), `TIMESTAMPTZ` timestamps, and `to_safe_dict()`.
- **Authentication, Security & APIs:**
  - Implemented Argon2id password hashing, constant-cost dummy timing verification, and password policy validation (`app/security/passwords.py`).
  - Implemented thread-safe sliding-window login rate limiter (`app/security/rate_limit.py`), session rotation, open-redirect protection, and `login_required`/`anonymous_only` guards (`app/security/decorators.py`).
  - Added Pydantic validation schemas (`app/schemas/auth.py`), auth & health services (`app/services/auth_service.py`, `app/services/health_service.py`), HTML routes (`app/routes/web.py`), and REST JSON API `/api/v1/*` (`app/routes/api_v1.py`: `/health`, `/auth/csrf`, `/auth/register`, `/auth/login`, `/auth/logout`, `/auth/me`, `/auth/change-password`).
  - Implemented centralized HTML and JSON error handlers (`app/errors.py`) for `400`/`CSRFError`, `403`, `404`, `429`, `500`, and `503`.
- **Reusable UI Design System & Phase 1 Screens:**
  - Built shared CSS design system (`app/static/css/main.css`), accessible Vanilla JS interactions (`app/static/js/main.js`), `base.html`, shared header/footer/modal includes, and reusable Jinja macros (`app/templates/components/_macros.html`) including accessible password visibility toggles.
  - Added Phase 1 screens: Login (`auth/login.html`), Registration (`auth/register.html`), Dashboard placeholder (`dashboard/index.html`), Profile & Settings (`profile/settings.html`), and Error pages (`errors/403.html`, `errors/404.html`, `errors/500.html`).
- **Automated Testing:**
  - Added isolated PostgreSQL Pytest suite (`tests/conftest.py`, `tests/test_app_startup.py`, `tests/test_auth_security.py`, `tests/test_protected_routes.py`, `tests/test_validation_csrf.py`, `tests/test_error_handlers.py`, `tests/test_ui_components.py`) with 22 passing tests.

### Modified
- Updated `docs/TASK_TRACKER.md` to mark verified Phase 1 tasks (`P1-01`, `P1-02`, `P1-03`, `P1-04`) as `Completed` and track remote GitHub setup (`P1-01b`) as `Pending`.

### Fixed
- *None.*

### Database Changes
- Created `users` table (`152666695aa9`) in PostgreSQL with `UUID` primary key, `ix_users_lower_email` unique index, `is_active`, and `TIMESTAMPTZ` audit columns.

### Removed
- *None.*

---

## [0.1.0] - 2026-12-09 (Planning Milestone)

### Added
- Completed comprehensive planning documentation in `docs/PROJECT_PLAN.md`:
  - Defined problem statement, objectives, and the three-agent planning workflow (`Mastermind → Workhorse → Rule-Based Validation → Devil's Advocate → Correction Loop (max 3 attempts) → Final Validation → Saved Plan → Dashboard`).
  - Documented confirmed technology baseline and explicitly tagged open decisions (`DEC-01` through `DEC-05`: AI provider, AI model, cloud provider, async execution mechanism, default currency).
  - Separated MVP features (`F-01`..`F-08`) from Post-MVP Priority 1 (`PM-01`..`PM-05`) and Priority 2 (`PM-06`..`PM-11`).
  - Documented proposed layered architecture, REST API endpoints (`/api/v1`), security design, and AI adapter/Pydantic contract specifications.
  - Added proposed PostgreSQL schema (11 tables with `NUMERIC`, `TIMESTAMPTZ`, `JSONB`, mutual-exclusivity ownership constraint, RBAC, and versioning) and Mermaid ER diagram (labeled proposed, not implemented).
  - Documented placeholder `.env.example` specification, UI/UX requirements across 11 screens, comprehensive edge-case/error-handling matrix (7 categories), testing strategy with mocked-AI test matrix, team role mappings (3–5 members), and Phases 0–8 roadmap.
- Expanded `docs/TASK_TRACKER.md` with actionable tasks across Phases 0–8 (`P0-01`..`P8-05`), including priorities, assigned roles, dependencies, `Pending`/`Completed` statuses, and acceptance criteria.

### Modified
- Updated `docs/PROJECT_PLAN.md` and `docs/TASK_TRACKER.md` from initial empty-workspace placeholders to the full Agent Trio planning blueprint.

### Fixed
- *None.*

### Database Changes
- *None implemented (schema in `docs/PROJECT_PLAN.md` is proposed only).*

### Removed
- *None.*

---

## [0.0.0] - 2026-12-09

### Added
- Initialized `docs/` directory and core lifecycle documentation files based on verified workspace inspection (empty workspace):
  - `docs/PROJECT_PLAN.md`
  - `docs/TASK_TRACKER.md`
  - `docs/CHANGELOG.md`

### Modified
- *None.*

### Fixed
- *None.*

### Database Changes
- *None.*

### Removed
- *None.*
