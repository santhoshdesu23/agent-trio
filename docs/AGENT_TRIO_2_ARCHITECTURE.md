# Agent Trio 2.0 — Architecture Overview

## Core Stack
- **Web Framework:** Flask 3.1.2 (Jinja2 templates + vanilla JS `app/static/js/main.js` + CSS `app/static/css/main.css`)
- **Database:** MongoDB (PyMongo 4.11.3, collections: `users`, `events`, `event_plans`, `agent_runs`, `agent_logs`, `event_vendors`, `event_assistant_messages`, plus additive collections `event_shares`, `event_approvals`)
- **AI Routing:** `ProviderRouterClient` — Gemini primary (`GEMINI_API_KEY` -> `gemini-2.5-flash`, `GEMINI_API_KEY_1..3` -> `gemini-3.5-flash-lite`), Groq fallback (`GROQ_API_KEY`, `GROQ_API_KEY_1..2` -> `openai/gpt-oss-120b`)
- **Three-Agent Pipeline:** Mastermind -> Workhorse <-> Devil's Advocate (bounded max 3 corrections) + deterministic `planning_checks.py`
- **Deployment:** Vercel (`pyproject.toml` `[tool.vercel] entrypoint = "run:app"`, `vercel.json` `maxDuration = 60`, serverless-safe sync fallback in `start_event_planning_async` when `VERCEL=1`)
