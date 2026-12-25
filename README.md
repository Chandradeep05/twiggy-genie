# Twiggy Genie

**AI-Native Food Commerce Platform** — Modular monolith commerce engine with a Next.js conversational web app and a remote Streamable HTTP MCP server.

> **Project Status:** Preparation & Planning Baseline Ready (`Awaiting Founder Authorization for Phase 0`).  
> Application implementation has not started yet. See [`AGENTS.md`](./AGENTS.md), [`DECISIONS.md`](./DECISIONS.md), and [`IMPLEMENTATION_PLAN.md`](./IMPLEMENTATION_PLAN.md).

## Core Philosophy

**The commerce engine is the product. The AI is the interface.**

- Backend domain services are the sole source of truth for restaurant availability, fail-closed dietary/allergen safety, integer-paise pricing, race-safe cart versioning, delivery estimates, and atomic PostgreSQL order placement.
- External AI assistants connect via Streamable HTTP at `/mcp` exposing the eight mandatory tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`).
- The Genie web assistant uses the same commerce services with **7 tools** (`place_order` excluded from the LLM) behind a dedicated server confirmation endpoint.

## Repository Documents

- [`AGENTS.md`](./AGENTS.md) — Engineering constitution & mandatory independent audit protocol.
- [`PRD.md`](./PRD.md) — Product Requirements Document v2.0 reconciled with `DECISIONS.md`.
- [`DECISIONS.md`](./DECISIONS.md) — Canonical founder-approved decisions log & operational prerequisites.
- [`PROJECT_AUDIT.md`](./PROJECT_AUDIT.md) — Workspace & local runtime audit (`py -3.12` verified).
- [`REQUIREMENTS_ANALYSIS.md`](./REQUIREMENTS_ANALYSIS.md) — Reconciled PRD v2.0 requirements & dependencies.
- [`DATASET_AUDIT.md`](./DATASET_AUDIT.md) — Inspection of `twiggy_genie_v1` dataset & canonical schema.
- [`PROPOSED_ARCHITECTURE.md`](./PROPOSED_ARCHITECTURE.md) — Modular monolith architecture & security/transaction boundaries.
- [`ENVIRONMENT_SETUP.md`](./ENVIRONMENT_SETUP.md) — Environment file separation, Supabase pooler modes, and dependency justifications.
- [`IMPLEMENTATION_PLAN.md`](./IMPLEMENTATION_PLAN.md) — Release-gated roadmap & Independent Audit stages.
- [`TEST_STRATEGY.md`](./TEST_STRATEGY.md) — Isolated PostgreSQL concurrency, safety, MCP, AI, and E2E test plan.
- [`RISK_REGISTER.md`](./RISK_REGISTER.md) — Release-blocking risk matrix & Dec 24–27 schedule.

## Setup Overview (Pending Phase 0 Approval)

- Use an isolated Python `3.12` (or `3.11`) virtual environment (`py -3.12 -m venv backend/.venv`) without modifying system Python.
- Separate runtime secrets in `backend/.env` from public browser vars in `frontend/.env.local` (templates in [`.env.example`](./.env.example)).
- Install dependencies and commit verified lockfiles only after founder authorization to start Stage 1 (Phase 0).
