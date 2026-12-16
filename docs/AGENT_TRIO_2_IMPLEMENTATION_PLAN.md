# Agent Trio 2.0 — Implementation Plan & Feature Integration Matrix

## Phase 0 Audit Matrix (Source-Verified)

| Phase | Feature Area | Current Status | Existing Files & Symbols | Upgrade Scope |
|---|---|---|---|---|
| **1** | Intelligent Event Intake | **Partially Implemented** | `app/schemas/event_prefill.py`, `app/services/event_prefill_service.py`, `app/templates/events/form.html` | Add style/vibe, user priorities, custom event type note, editable extracted summary, and re-run planning trigger on edit |
| **2** | Three-Agent Execution | **Implemented (Core)** | `app/services/ai_orchestrator.py`, `app/ai/agents.py`, `app/ai/router.py` | Add cancel endpoint for active `AgentRun`, targeted section regeneration / re-run controls, execution timer UI |
| **3** | Advanced Schedule Management | **Implemented (Core)** | `app/services/plan_workspace_service.py`, `app/services/planning_checks.py` | Add priority/dependencies/buffer validation, downstream impact preview before saving, Markdown & ICS export endpoints |
| **4** | Advanced Budget Intelligence | **Implemented (Core)** | `app/services/plan_workspace_service.py`, `app/services/planning_checks.py` | Add category locking, contingency reserve, cost-per-guest, committed/paid tracking, Decimal reconciliation & budget CSV export |
| **5** | Intelligent Task & Checklist | **Implemented (Core)** | `app/services/plan_workspace_service.py`, `app/schemas/plan_workspace.py` | Add `in_progress`/`verified`/`approved` statuses (separate completion vs approval), dependencies, delay impact analysis, CSV & ICS export |
| **6** | Advanced Vendor Management | **Implemented (Core)** | `app/models/vendor.py`, `app/services/vendor_service.py`, `app/routes/api_v1.py` | Add safe quote text/document extraction (AI-assisted, never auto-verified), included/excluded/cancellation terms, accept/reject + budget sync |
| **7** | Event-Aware AI Assistant | **Implemented (Core)** | `app/services/assistant_service.py`, `app/services/assistant_context_service.py` | Add brainstorming mode (themes, food, activities, decor, invitations) with individual idea regeneration & section navigation links |
| **8** | Agent Review & Verification | **Implemented (Core)** | `app/services/decision_room_service.py`, `app/services/planning_checks.py` | Add readiness score (0–100), circular dependency check, overall deterministic verdict, and targeted correction trigger |
| **9** | Reporting, Sharing & Exports | **Missing (Exports/Sharing)** | `app/services/decision_room_service.py` (`compare_plan_versions`) | Add printable event report, Markdown/CSV/ICS exports, server-side signed/token-scoped read-only share links, authorized plan restore |
| **10** | Unique Agent Trio Intelligence | **Missing** | — | Add Event Risk Intelligence, What-If Scenario Simulator (isolated from saved plan), Command Center summary, Human Approval log, Final Cost Forecast |
| **11** | UI/UX Improvements | **Implemented (Existing Theme)** | `app/templates/base.html`, `app/templates/home/index.html`, `app/templates/dashboard/index.html`, `app/templates/events/detail.html`, `app/static/js/main.js`, `app/static/css/main.css` | Preserve Agent Trio identity; integrate new controls into Dashboard Command Center & Event Studio tabs cleanly and responsively |
| **12** | Security, Performance & QA | **Implemented (Core)** | `app/security/`, `app/errors.py`, `tests/` | Add comprehensive tests for every new service, route, permission check, Decimal math, scenario isolation, and export |
