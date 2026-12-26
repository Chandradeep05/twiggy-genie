# Twiggy Genie — Phase 6.5.5-B WP-5 AI Provider Report

**Date:** 2026-12-26 (IST)  
**Branch:** `phase-0/foundation`  
**Base Checkpoint HEAD:** `2c8d8c6ad483aa2f1a2d0cee84aaaef4e6d0241b`  
**Execution Policy:** Minimal single read-only prompts (`temperature=0.0`); zero quota exhaustion; zero secrets logged.

---

## 1. Check Summary

| # | Check | Provider / Model | Status | Evidence / Observed Result |
|---|---|---|---|---|
| 1 | Primary provider tool-calling smoke | `gemini` / `gemini-helium` | **FAIL** | `ELAPSED_MS=2844`, `COMPLETED=False`, `TOOL_CALLS=[]`, `ERRORS=[('PROVIDER_UNAVAILABLE', True, 'gemini request failed unexpectedly (ClientError).')]`. |
| 2 | Primary provider plain `generate_content` diagnostic | `gemini` / `gemini-helium` | **FAIL** | Bounded 10s/12s check timed out: `GEMINI_PLAIN=FAIL http_code=None api_status=None type=ReadTimeout`. |
| 3 | Fallback provider tool-calling smoke | `groq` / `openai/gpt-oss-120b` | **PASS** | `ELAPSED_MS=2718`, `COMPLETED=True`, `ERRORS=[]`, `TOOL_CALLS=[('search_restaurants', ['city', 'cuisine', 'diet', 'open_only', 'page_size'])]`. |
| 4 | Live pre-output provider fallback (`FallbackAIProvider`) | `gemini` -> `groq` | **PASS** | `FALLBACK_ELAPSED_MS=3077`, `FALLBACK_COMPLETED=True`, `PROVIDER_USED=groq`, `FALLBACK_ERRORS=[]`, `FALLBACK_TOOL_CALLS=[('search_restaurants', ['city', 'cuisine', 'diet', 'open_only', 'page_size'])]`. |
| 5 | Timeout / error classification | `GeminiProvider` & `GroqProvider` | **PASS** | Gemini `ClientError` classified cleanly as retryable `PROVIDER_UNAVAILABLE` with no secret leakage and triggered fallback before any assistant text was emitted. |
| 6 | No fabricated prices, availability, ETA, or order status | Prompt/tool architecture | **PASS (structural)** / **NOT VERIFIED (live multi-turn Gemini)** | Both Groq and fallback emitted `search_restaurants` tool calls rather than inventing restaurant names, prices, or ETAs. Live multi-turn Gemini prose generation remains unverified until `GEMINI_MODEL` is corrected. |

---

## 2. Exact Read-Only Requests Performed

- **Prompt:** `"Find veg North Indian restaurants open now in Bengaluru."` with system instruction requiring `search_restaurants` and actual `GENIE_TOOL_SCHEMAS` (7-tool web allowlist; `place_order` excluded).
- **Gemini plain ping:** `client.models.generate_content(model=s.gemini_model, contents="ping")` with `HttpOptions(timeout=10_000)` and `asyncio.wait_for(..., timeout=12)`.
- **Fallback check:** `FallbackAIProvider(GeminiProvider(s), GroqProvider(s)).stream_turn(...)` with 25s bound.
- **No API keys or raw query strings were printed or logged.**

---

## 3. Finding & Recommended Action

- **P1/P2 Launch Config Finding (`GEMINI_MODEL=gemini-helium`):** The configured `GEMINI_MODEL` (`gemini-helium`) failed both streaming tool calling (`ClientError` -> `PROVIDER_UNAVAILABLE`) and a plain ping (`ReadTimeout`). Because `FallbackAIProvider` works cleanly, the runtime transparently fell back to Groq (`openai/gpt-oss-120b`) in `3.08s`, which prevented total outage—**but** primary Gemini should be pointed at a verified, accessible Gemini model ID on the account before production launch.
- **No code change was made in WP-5** because `backend/.env` / provider model selection is an environment configuration decision owned by the founder.
