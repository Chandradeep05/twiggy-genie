import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient, getApiBaseUrl } from "./client";
import { ApiError, isProfileNotFoundError } from "./errors";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function makeProfile(overrides: Record<string, unknown> = {}) {
  return {
    user_id: "00000000-0000-0000-0000-000000000001",
    diet: "veg",
    allergens: ["dairy"],
    unsupported_allergens: [],
    city: "Bengaluru",
    delivery_address: "12 MG Road",
    lat: null,
    lng: null,
    default_budget_paise: 40000,
    ...overrides,
  };
}

describe("ApiClient", () => {
  it("attaches Bearer authorization header from token provider", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(makeProfile()));
    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: {
        getAccessToken: async () => "jwt-initial",
        refreshAccessToken: async () => null,
        onAuthExpired: vi.fn(),
      },
    });

    const profile = await client.getProfile();
    expect(profile.diet).toBe("veg");
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("http://api.test/api/profile");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer jwt-initial");
  });

  it("refreshes once and retries a safe GET request after 401", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ detail: { code: "UNAUTHORIZED", message: "expired" } }, 401))
      .mockResolvedValueOnce(jsonResponse(makeProfile({ city: "Delhi" })));
    const refreshAccessToken = vi.fn().mockResolvedValue("jwt-refreshed");
    const onAuthExpired = vi.fn();

    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: {
        getAccessToken: async () => "jwt-expired",
        refreshAccessToken,
        onAuthExpired,
      },
    });

    const profile = await client.getProfile();
    expect(profile.city).toBe("Delhi");
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(onAuthExpired).not.toHaveBeenCalled();
    expect((fetchImpl.mock.calls[1][1].headers as Record<string, string>).Authorization).toBe(
      "Bearer jwt-refreshed"
    );
  });

  it("does not loop infinitely when retry also returns 401", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValue(jsonResponse({ detail: { code: "UNAUTHORIZED", message: "still bad" } }, 401));
    const refreshAccessToken = vi.fn().mockResolvedValue("jwt-still-bad");
    const onAuthExpired = vi.fn();

    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: {
        getAccessToken: async () => "jwt-old",
        refreshAccessToken,
        onAuthExpired,
      },
    });

    await expect(client.getProfile()).rejects.toMatchObject({ status: 401, code: "UNAUTHORIZED" });
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(onAuthExpired).toHaveBeenCalledTimes(1);
  });

  it("does not auto-retry non-idempotent POST requests after 401 refresh", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401));
    const refreshAccessToken = vi.fn().mockResolvedValue("jwt-new");
    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: {
        getAccessToken: async () => "jwt-old",
        refreshAccessToken,
        onAuthExpired: vi.fn(),
      },
    });

    await expect(
      client.request("/api/orders/confirm", { method: "POST", body: { confirmation_id: "1" }, nonIdempotent: true })
    ).rejects.toMatchObject({ status: 401, code: "SESSION_REFRESHED_RETRY_REQUIRED" });
    expect(refreshAccessToken).toHaveBeenCalledTimes(1);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("normalizes non-JSON errors and distinguishes profile-not-found 404", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(
        new Response("Bad Gateway", { status: 502, headers: { "Content-Type": "text/plain" } })
      )
      .mockResolvedValueOnce(
        jsonResponse({ detail: { code: "NOT_FOUND", message: "Profile not yet created." } }, 404)
      )
      .mockResolvedValueOnce(
        jsonResponse({ detail: { code: "OTHER_NOT_FOUND", message: "Route missing." } }, 404)
      );

    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "tok", refreshAccessToken: async () => null, onAuthExpired: vi.fn() },
    });

    await expect(client.getProfile()).rejects.toMatchObject({
      status: 502,
      code: "SERVER_ERROR",
      message: "Bad Gateway",
    });

    let profileErr: unknown;
    try {
      await client.getProfile();
    } catch (e) {
      profileErr = e;
    }
    expect(isProfileNotFoundError(profileErr)).toBe(true);

    let otherErr: unknown;
    try {
      await client.getProfile();
    } catch (e) {
      otherErr = e;
    }
    expect(otherErr).toBeInstanceOf(ApiError);
    expect(isProfileNotFoundError(otherErr)).toBe(false);
  });

  it("rejects malformed backend responses failing contract validation", async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ user_id: "123", diet: "keto" }));
    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "tok", refreshAccessToken: async () => null, onAuthExpired: vi.fn() },
    });

    await expect(client.getProfile()).rejects.toMatchObject({
      code: "INVALID_RESPONSE",
    });
  });

  it("maps AbortError cleanly", async () => {
    const fetchImpl = vi.fn().mockRejectedValue(new DOMException("aborted", "AbortError"));
    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "tok", refreshAccessToken: async () => null, onAuthExpired: vi.fn() },
    });

    await expect(client.getProfile()).rejects.toMatchObject({
      code: "REQUEST_ABORTED",
      isNetworkError: true,
    });
  });
});

describe("getApiBaseUrl", () => {
  const originalPrimary = process.env.NEXT_PUBLIC_API_BASE_URL;
  const originalAlias = process.env.NEXT_PUBLIC_API_URL;

  afterEach(() => {
    if (originalPrimary === undefined) {
      delete process.env.NEXT_PUBLIC_API_BASE_URL;
    } else {
      process.env.NEXT_PUBLIC_API_BASE_URL = originalPrimary;
    }
    if (originalAlias === undefined) {
      delete process.env.NEXT_PUBLIC_API_URL;
    } else {
      process.env.NEXT_PUBLIC_API_URL = originalAlias;
    }
  });

  it("uses NEXT_PUBLIC_API_BASE_URL when set and strips trailing slashes", () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "https://primary.example.com///";
    delete process.env.NEXT_PUBLIC_API_URL;
    expect(getApiBaseUrl()).toBe("https://primary.example.com");
  });

  it("falls back to NEXT_PUBLIC_API_URL alias when primary is unset or blank", () => {
    delete process.env.NEXT_PUBLIC_API_BASE_URL;
    process.env.NEXT_PUBLIC_API_URL = "https://alias.example.com/";
    expect(getApiBaseUrl()).toBe("https://alias.example.com");

    process.env.NEXT_PUBLIC_API_BASE_URL = "   ";
    expect(getApiBaseUrl()).toBe("https://alias.example.com");
  });

  it("prefers NEXT_PUBLIC_API_BASE_URL when both variables are set", () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = "https://primary.example.com";
    process.env.NEXT_PUBLIC_API_URL = "https://alias.example.com";
    expect(getApiBaseUrl()).toBe("https://primary.example.com");
  });

  it("falls back to safe localhost URL when neither variable is set", () => {
    delete process.env.NEXT_PUBLIC_API_BASE_URL;
    delete process.env.NEXT_PUBLIC_API_URL;
    expect(getApiBaseUrl()).toBe("http://127.0.0.1:8000");
  });
});
