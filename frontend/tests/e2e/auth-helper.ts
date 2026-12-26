import crypto from "node:crypto";
import type { Page } from "@playwright/test";

export const E2E_SUPABASE_URL = "http://127.0.0.1:54321";
export const E2E_API_URL = process.env.E2E_API_BASE_URL || "http://127.0.0.1:8001";
// Local test-only HS256 secret shared solely with backend/tests/e2e_backend.py.
const E2E_JWT_SECRET = "e2e-only-local-hs256-secret-32-chars-minimum";

export interface E2ETestUser {
  id: string;
  email: string;
  password: string;
}

export const E2E_USER_A: E2ETestUser = {
  id: "11111111-1111-4111-8111-111111111101",
  email: "e2e-user-a@twiggy-e2e.local",
  password: "E2ePassword123!",
};

export const E2E_USER_B: E2ETestUser = {
  id: "22222222-2222-4222-8222-222222222202",
  email: "e2e-user-b@twiggy-e2e.local",
  password: "E2ePassword123!",
};

function base64Url(input: Buffer | string): string {
  return Buffer.from(input)
    .toString("base64")
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

export function signLocalHs256Jwt(user: E2ETestUser): string {
  const nowSec = Math.floor(Date.now() / 1000);
  const header = base64Url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const payload = base64Url(
    JSON.stringify({
      sub: user.id,
      email: user.email,
      aud: "authenticated",
      iss: `${E2E_SUPABASE_URL}/auth/v1`,
      iat: nowSec,
      exp: nowSec + 3600,
    })
  );
  const sig = crypto
    .createHmac("sha256", E2E_JWT_SECRET)
    .update(`${header}.${payload}`)
    .digest();
  return `${header}.${payload}.${base64Url(sig)}`;
}

/**
 * Intercept ONLY the external local Supabase Auth stub URL (127.0.0.1:54321)
 * so the browser runs @supabase/ssr normally and sends real HS256 Bearer JWTs
 * to the unmodified FastAPI backend + isolated PostgreSQL 17 database.
 */
export async function mockLocalSupabaseAuth(page: Page, user: E2ETestUser): Promise<void> {
  const token = signLocalHs256Jwt(user);
  const userObj = {
    id: user.id,
    aud: "authenticated",
    role: "authenticated",
    email: user.email,
    email_confirmed_at: new Date().toISOString(),
    app_metadata: { provider: "email", providers: ["email"] },
    user_metadata: {},
    created_at: new Date().toISOString(),
  };

  await page.route(`${E2E_SUPABASE_URL}/auth/v1/**`, async (route) => {
    const req = route.request();
    const url = req.url();
    const corsHeaders = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Headers": "*",
      "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
      "Content-Type": "application/json",
    };

    if (req.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }

    if (url.includes("/token")) {
      await route.fulfill({
        status: 200,
        headers: corsHeaders,
        body: JSON.stringify({
          access_token: token,
          token_type: "bearer",
          expires_in: 3600,
          expires_at: Math.floor(Date.now() / 1000) + 3600,
          refresh_token: `e2e-refresh-${user.id}`,
          user: userObj,
        }),
      });
      return;
    }

    if (url.includes("/user")) {
      await route.fulfill({
        status: 200,
        headers: corsHeaders,
        body: JSON.stringify(userObj),
      });
      return;
    }

    if (url.includes("/logout")) {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }

    await route.fulfill({
      status: 404,
      headers: corsHeaders,
      body: JSON.stringify({ error: "Unhandled E2E auth stub path" }),
    });
  });
}

export async function loginViaUi(page: Page, user: E2ETestUser): Promise<void> {
  await mockLocalSupabaseAuth(page, user);
  await page.goto("/");
  await page.waitForURL(/\/auth/);
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.waitForURL(/\/profile/);
}
