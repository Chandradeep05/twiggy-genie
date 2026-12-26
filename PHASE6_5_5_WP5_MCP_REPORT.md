# Twiggy Genie — Phase 6.5.5-B WP-5 Remote MCP Report

**Date:** 2026-12-26 (IST)  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`

---

## 1. Check Summary

| # | Check | Target | Status | Evidence / Observation |
|---|---|---|---|---|
| 1 | Remote Render Streamable HTTP `/mcp` endpoint | `https://<service>.onrender.com/mcp` | **NOT VERIFIED** | No deployed Render URL exists in the repository; `MCP_ALLOWED_HOSTS` in `backend/.env` is default-only (`localhost:*,127.0.0.1:*,[::1]:*`). |
| 2 | Live remote `place_order` / disposable test-account journey | Deployed Render `/mcp` + Supabase | **NOT VERIFIED** | Blocked by missing deployment URL, unmigrated live Supabase DB (`0001_initial_phase1`), and no designated founder-owned test account / `tg_` token provided. |
| 3 | Local MCP protocol, exact 8-tool discovery, schemas & security | `backend/tests/test_phase5_mcp_protocol.py` | **PASS** | **`6 passed in 6.62s`** (exit `0`). |
| 4 | Local PostgreSQL 17 MCP integration (verified in WP-3/WP-4 regression) | `backend/tests/test_phase5_mcp_pg_integration.py` | **PASS (prior WP-3/WP-4 run)** | Included in WP-3/WP-4 full PG 17 regression (`241 passed, 0 failed, 0 skipped` in `187.71s`). |

---

## 2. Local MCP Protocol Coverage Verified (`6 passed in 6.62s`)

Verified directly via `pytest -p no:cacheprovider -q tests\test_phase5_mcp_protocol.py`:
1. `test_mcp_allowed_hosts_validation` — rejects bare `*`, malformed hosts, and empty lists.
2. `test_mcp_tool_discovery_exposes_exact_eight_tools` — confirms exact 8 mandatory tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
3. `test_mcp_input_schema_and_validation_errors` — validates strict schemas and structured `VALIDATION_ERROR` responses.
4. `test_mcp_host_header_dns_rebinding_protection` — enforces `TransportSecuritySettings` host allowlist.
5. `test_mcp_auth_failures_no_jwt_fallthrough_and_log_redaction` — rejects unauthorized/invalid Bearer tokens without JWT fallthrough and redacts tokens in logs.
6. `test_mcp_auth_contextvar_isolation_and_reset_on_exception` — ensures per-request ContextVar user isolation and cleanup on exception.

---

## 3. Remote Verification Prerequisites (Next Steps)

To turn items 1–2 from `NOT VERIFIED` to `PASS`:
1. Deploy backend to Render with `MCP_ALLOWED_HOSTS=<service>.onrender.com,localhost:*,127.0.0.1:*`.
2. Approve and run Alembic migrations (`0001_initial_phase1` -> `0005_phase6_conversations`) on Supabase.
3. Provision a disposable founder-owned test user and `tg_` opaque token.
4. Run an external MCP client (e.g., MCP Inspector / Claude Desktop) against `https://<service>.onrender.com/mcp` to execute all 8 tools including explicit confirmation for `place_order` and unauthorized `401` rejection.
