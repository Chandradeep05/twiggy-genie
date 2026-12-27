import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET } from "./route";

const exchangeCodeForSessionMock = vi.fn();
const cookieGetAllMock = vi.fn();
let capturedSetAll:
  | ((cookies: Array<{ name: string; value: string; options?: Record<string, unknown> }>) => void)
  | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    getAll: cookieGetAllMock,
  })),
}));

vi.mock("@supabase/ssr", () => ({
  createServerClient: vi.fn(
    (
      _url: string,
      _anonKey: string,
      options: {
        cookies: {
          getAll: () => unknown;
          setAll: (
            cookies: Array<{ name: string; value: string; options?: Record<string, unknown> }>
          ) => void;
        };
      }
    ) => {
      capturedSetAll = options.cookies.setAll;
      return {
        auth: {
          exchangeCodeForSession: exchangeCodeForSessionMock,
        },
      };
    }
  ),
}));

describe("GET /auth/callback", () => {
  const originalUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const originalAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  beforeEach(() => {
    vi.clearAllMocks();
    capturedSetAll = undefined;
    cookieGetAllMock.mockReturnValue([{ name: "sb-code-verifier", value: "verifier" }]);
    process.env.NEXT_PUBLIC_SUPABASE_URL = "https://example.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "public-anon-key";
  });

  afterEach(() => {
    if (originalUrl === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_URL;
    else process.env.NEXT_PUBLIC_SUPABASE_URL = originalUrl;

    if (originalAnonKey === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
    else process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = originalAnonKey;
  });

  it("exchanges a valid code, persists cookies, and redirects to /profile", async () => {
    exchangeCodeForSessionMock.mockImplementation(async () => {
      capturedSetAll?.([
        { name: "sb-access-token", value: "session-cookie-value", options: { path: "/" } },
      ]);
      return {
        data: { session: { access_token: "test-access", user: { id: "u1" } } },
        error: null,
      };
    });

    const response = await GET(new Request("https://app.example.com/auth/callback?code=valid-code"));

    expect(exchangeCodeForSessionMock).toHaveBeenCalledWith("valid-code");
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://app.example.com/profile");
    expect(response.headers.get("location")).not.toContain("valid-code");
    expect(response.cookies.get("sb-access-token")?.value).toBe("session-cookie-value");
  });

  it("redirects missing code to /auth?reason=confirmation_failed without exchanging", async () => {
    const response = await GET(new Request("https://app.example.com/auth/callback"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
    expect(exchangeCodeForSessionMock).not.toHaveBeenCalled();
  });

  it("redirects empty or whitespace code to /auth?reason=confirmation_failed", async () => {
    const response = await GET(new Request("https://app.example.com/auth/callback?code=%20%20"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
    expect(exchangeCodeForSessionMock).not.toHaveBeenCalled();
  });

  it("redirects invalid or expired code errors to /auth?reason=confirmation_failed without setting cookies", async () => {
    exchangeCodeForSessionMock.mockImplementation(async () => {
      capturedSetAll?.([
        { name: "sb-access-token", value: "should-not-leak", options: { path: "/" } },
      ]);
      return {
        data: { session: null },
        error: { message: "Auth code expired" },
      };
    });

    const response = await GET(new Request("https://app.example.com/auth/callback?code=expired"));

    expect(exchangeCodeForSessionMock).toHaveBeenCalledWith("expired");
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
    expect(response.cookies.get("sb-access-token")).toBeUndefined();
  });

  it("redirects to /auth?reason=confirmation_failed when exchange returns no session", async () => {
    exchangeCodeForSessionMock.mockResolvedValue({
      data: { session: null },
      error: null,
    });

    const response = await GET(new Request("https://app.example.com/auth/callback?code=no-session"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
  });

  it("redirects to /auth?reason=confirmation_failed when exchange throws", async () => {
    exchangeCodeForSessionMock.mockRejectedValue(new Error("network failure"));

    const response = await GET(new Request("https://app.example.com/auth/callback?code=boom"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
  });

  it("redirects to /auth?reason=confirmation_failed when Supabase env vars are missing", async () => {
    delete process.env.NEXT_PUBLIC_SUPABASE_URL;

    const response = await GET(new Request("https://app.example.com/auth/callback?code=valid-code"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://app.example.com/auth?reason=confirmation_failed"
    );
    expect(exchangeCodeForSessionMock).not.toHaveBeenCalled();
  });
});
