import type { StructuredErrorBody } from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly existingOrderId: string | null;
  readonly details: Record<string, string | number | boolean | null>;
  readonly isNetworkError: boolean;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    existingOrderId?: string | null;
    details?: Record<string, string | number | boolean | null>;
    isNetworkError?: boolean;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.existingOrderId = params.existingOrderId ?? null;
    this.details = params.details ?? {};
    this.isNetworkError = params.isNetworkError ?? false;
  }
}

/** True only for the documented GET /api/profile onboarding-not-found response. */
export function isProfileNotFoundError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404 && err.code === "NOT_FOUND";
}

function defaultCodeForStatus(status: number): string {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "HTTP_404";
  if (status === 409) return "CONFLICT";
  if (status === 422) return "VALIDATION_ERROR";
  if (status >= 500) return "SERVER_ERROR";
  return `HTTP_${status}`;
}

/** Normalize JSON (FastAPI `{ detail: ... }`) and non-JSON HTTP errors into ApiError. */
export async function parseApiErrorResponse(response: Response): Promise<ApiError> {
  const status = response.status;
  const contentType = response.headers.get("content-type") ?? "";
  let rawText = "";

  try {
    rawText = await response.text();
  } catch {
    rawText = "";
  }

  if (contentType.includes("application/json") && rawText) {
    try {
      const body = JSON.parse(rawText) as { detail?: unknown };
      const detail = body?.detail;
      if (typeof detail === "object" && detail !== null && !Array.isArray(detail)) {
        const structured = detail as StructuredErrorBody;
        return new ApiError({
          status,
          code: typeof structured.code === "string" ? structured.code : defaultCodeForStatus(status),
          message:
            typeof structured.message === "string" && structured.message.trim()
              ? structured.message
              : `Request failed with status ${status}.`,
          existingOrderId:
            typeof structured.existing_order_id === "string" ? structured.existing_order_id : null,
          details: structured.details ?? {},
        });
      }
      if (typeof detail === "string" && detail.trim()) {
        return new ApiError({ status, code: defaultCodeForStatus(status), message: detail });
      }
      if (Array.isArray(detail) && detail.length > 0) {
        const first = detail[0] as { msg?: unknown };
        const msg =
          typeof first?.msg === "string"
            ? first.msg
            : "Please check your input and try again.";
        return new ApiError({ status, code: "VALIDATION_ERROR", message: msg });
      }
    } catch {
      // Fall through to plain-text handling below.
    }
  }

  const fallbackMsg = rawText.trim()
    ? rawText.trim().slice(0, 240)
    : response.statusText || `Request failed with status ${status}.`;
  return new ApiError({
    status,
    code: defaultCodeForStatus(status),
    message: fallbackMsg,
  });
}
