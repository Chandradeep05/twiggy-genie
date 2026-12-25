# Twiggy Genie — Project & Workspace Audit (`PROJECT_AUDIT.md`)

**Date:** 2026-12-24  
**Phase:** Phase 0 — Investigate the Existing Workspace  
**Status:** `[VERIFIED]` Baseline Ready — Awaiting Phase 0 Authorization  
**Canonical Decisions:** [`DECISIONS.md`](./DECISIONS.md)

---

## 1. Repository & Workspace Overview

- `[VERIFIED]` No active IDE workspace was open when preparation began. The system default project root is `C:\Users\a4ama\.gemini\antigravity\scratch`.
- `[VERIFIED]` `C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie` did **not** exist prior to this task (`Test-Path` returned `False`).
- `[VERIFIED]` A clean project directory was created at `C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie` solely to hold `AGENTS.md`, `DECISIONS.md`, preparation documents, and proposed configuration files.
- `[VERIFIED]` The supplied dataset archive at `C:\Users\a4ama\Downloads\1797832421911-twiggy_genie_v1.zip` (87,361 bytes) was inspected in read-only mode without modifying or extracting the original archive.

---

## 2. Existing Files & Their Purposes

- `[VERIFIED]` Zero application source files, migrations, or secret files exist in `twiggy-genie`.
- `[VERIFIED]` Root governance: `AGENTS.md` (saved verbatim from founder input) and `DECISIONS.md` (founder-approved baseline).
- `[VERIFIED]` Dataset archive `C:\Users\a4ama\Downloads\1797832421911-twiggy_genie_v1.zip` contains 6 files under `twiggy_genie_v1/`:
  - `README.md` (1,438 bytes)
  - `restaurants.json` (35,463 bytes) & `restaurants.csv` (16,460 bytes) — 120 restaurants across 6 Indian cities
  - `dishes.json` (720,446 bytes) & `dishes.csv` (191,365 bytes) — 3,000 dishes (25 per restaurant)
  - `intents.json` (8,788 bytes) — 40 sample evaluation intents

---

## 3. Existing Dependencies & Local Runtime Environment

- `[VERIFIED]` Non-destructive CLI runtime checks (`where.exe python`, `py -0p`, `node --version`, `npm --version`, `git --version`):
  - **Default `python` on PATH:** `Python 3.9.7` (`C:\Users\a4ama\AppData\Local\Programs\Python\Python39\python.exe`)
  - **Installed Python Launcher runtimes (`py -0p`):**
    - `Python 3.13` (`-V:3.13 *` -> `C:\Users\a4ama\AppData\Local\Programs\Python\Python313\python.exe`)
    - `Python 3.12.10` (`-V:3.12` -> `C:\Users\a4ama\AppData\Local\Programs\Python\Python312\python.exe`)
    - `Python 3.9` (`-V:3.9` -> `C:\Users\a4ama\AppData\Local\Programs\Python\Python39\python.exe`)
  - **Node.js:** `v24.14.1`
  - **npm:** `11.11.0`
  - **Git:** `git version 2.50.1.windows.1`
- `[VERIFIED]` **Resolution of Runtime Finding (`DEC-01`):** `Python 3.12.10` is already installed locally alongside `3.9.7` and `3.13`. Per `DEC-01`, **Python 3.11 or 3.12** is approved (preferring **Python 3.12** if all dependencies and Render support it, falling back to **Python 3.11** otherwise). Future virtual environments will be created via `py -3.12 -m venv backend/.venv` without modifying system Python.
- `[VERIFIED]` No packages have been installed and no virtual environments or lockfiles have been created.

---

## 4. Git State

- `[VERIFIED]` `git status` inside `C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie` returned `fatal: not a git repository (or any of the parent directories): .git`.
- `[VERIFIED]` No `.git` repository has been initialized and no commits, branches, or remotes exist yet.
- `[PROPOSED]` Initialize Git (`main` + staged feature branches) only after founder authorization to begin Phase 0.

---

## 5. Governance & PRD Audit (`AGENTS.md`)

- `[VERIFIED]` `AGENTS.md` was preserved verbatim at `C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie\AGENTS.md`. It is already tailored to Twiggy Genie (no legacy ARTH references).
- `[VERIFIED]` The original PRD v2.0 was inspected directly from the founder's specification message (no separate `PRD.md` file exists in the repository).
- `[VERIFIED]` Key governance mandates aligned with `DECISIONS.md`:
  1. **Backend as Source of Truth (§1, §3):** Integer paise, PostgreSQL concurrency/atomicity, AI never authorizes transactions.
  2. **Food Safety Precedence (§4):** Deterministic filtering, fail-closed on missing/malformed/unsupported allergen coverage (`DEC-05`), untrusted catalog isolation.
  3. **Staged Delivery & Independent Audit Protocol (§11, §12):** Every implementation phase requires separate Independent Auditor `PASS` before dependent phases begin.
  4. **Explicit Confirmation (§8.3):** Genie LLM receives 7 tools (`place_order` excluded; `DEC-11`); external `/mcp` exposes 8 tools with documented client-approval limits.

---

## 6. Remaining Blockers & Pre-Phase-0 Checklist

1. `[VERIFIED]` **Unset Active IDE Workspace:** Open `C:\Users\a4ama\.gemini\antigravity\scratch\twiggy-genie` as the active workspace before Phase 0 starts.
2. `[UNRESOLVED]` **External Accounts & Secrets (`OPS-01`):** Supabase project connection strings, Supabase JWT config, `TOKEN_PEPPER`, Gemini API key & verified model ID, Groq API key & verified model ID, GitHub remote, Render always-on service, and Vercel project must be provisioned by the founder.
3. `[UNRESOLVED]` **Local PostgreSQL Test Instance (`DEC-07` / `OPS-01`):** An isolated PostgreSQL database (`TEST_DATABASE_URL`) must be available for Phase 1/3 transaction & concurrency tests.
4. `[VERIFIED]` **Tight Hackathon Window:** Current time is `2026-12-25 00:41 IST`; ~71.3 hours remain until `2026-12-27 23:59 IST`.
