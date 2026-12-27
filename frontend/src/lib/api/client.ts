import {
  type CartClearRequest,
  type CartMutationRequest,
  type CartResponse,
  isCartResponse,
} from "./cart-types";
import {
  type MenuQueryParams,
  type MenuResponse,
  type RestaurantDiscoveryResponse,
  type RestaurantSearchParams,
  isMenuResponse,
  isRestaurantDiscoveryResponse,
} from "./catalog-types";
import {
  type ConversationDetailResponse,
  type ConversationListResponse,
  type ConversationResponse,
  isConversationDetailResponse,
  isConversationListResponse,
  isConversationResponse,
} from "./chat-types";
import {
  type OrderListResponse,
  type OrderPlaceRequest,
  type OrderPreviewAcknowledgeRequest,
  type OrderPreviewResponse,
  type OrderResponse,
  isOrderListResponse,
  isOrderPreviewResponse,
  isOrderResponse,
} from "./order-types";
import { ApiError, parseApiErrorResponse } from "./errors";
import {
  type CurrentUserResponse,
  type ProfilePayload,
  type ProfileResponse,
  isCurrentUserResponse,
  isProfileResponse,
} from "./types";

export interface AuthTokenProvider {
  getAccessToken: () => Promise<string | null>;
  refreshAccessToken: () => Promise<string | null>;
  onAuthExpired: () => void;
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "DELETE" | "PATCH";
  body?: unknown;
  signal?: AbortSignal;
  /** Set true for non-idempotent mutations that must NOT auto-retry after 401 refresh. */
  nonIdempotent?: boolean;
  /** Internal validator to guard against malformed backend payloads. */
  validate?: (data: unknown) => boolean;
}

/**
 * Resolve the backend API base URL.
 *
 * Precedence:
 *   1. NEXT_PUBLIC_API_BASE_URL (primary)
 *   2. NEXT_PUBLIC_API_URL (backward-compatible alias)
 *   3. Safe localhost fallback: http://127.0.0.1:8000
 */
export function getApiBaseUrl(): string {
  const primary = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  const alias = process.env.NEXT_PUBLIC_API_URL?.trim();
  const base =
    primary && primary.length > 0
      ? primary
      : alias && alias.length > 0
        ? alias
        : "http://127.0.0.1:8000";
  return base.replace(/\/+$/, "");
}

function isSafeToRetryAfterRefresh(method: string, nonIdempotent?: boolean): boolean {
  if (nonIdempotent) return false;
  return method === "GET" || method === "PUT" || method === "DELETE";
}

export class ApiClient {
  private readonly baseUrl: string;
  private readonly auth: AuthTokenProvider;
  private readonly fetchImpl: typeof fetch;
  private inflightRefresh: Promise<string | null> | null = null;

  constructor(params: {
    baseUrl?: string;
    auth: AuthTokenProvider;
    fetchImpl?: typeof fetch;
  }) {
    this.baseUrl = (params.baseUrl ?? getApiBaseUrl()).replace(/\/+$/, "");
    this.auth = params.auth;
    this.fetchImpl = params.fetchImpl ?? ((input, init) => fetch(input, init));
  }

  private async refreshOnce(): Promise<string | null> {
    if (!this.inflightRefresh) {
      this.inflightRefresh = this.auth.refreshAccessToken().finally(() => {
        this.inflightRefresh = null;
      });
    }
    return this.inflightRefresh;
  }

  private async performFetch(
    path: string,
    options: RequestOptions,
    token: string | null
  ): Promise<Response> {
    const method = options.method ?? "GET";
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    let body: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }

    try {
      return await this.fetchImpl(`${this.baseUrl}${path}`, {
        method,
        headers,
        body,
        signal: options.signal,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw new ApiError({
          status: 0,
          code: "REQUEST_ABORTED",
          message: "The request was cancelled.",
          isNetworkError: true,
        });
      }
      throw new ApiError({
        status: 0,
        code: "NETWORK_ERROR",
        message: "Unable to reach the Twiggy Genie server. Please try again.",
        isNetworkError: true,
      });
    }
  }

  async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const method = options.method ?? "GET";
    const initialToken = await this.auth.getAccessToken();
    let response = await this.performFetch(path, options, initialToken);

    if (response.status === 401) {
      const refreshedToken = await this.refreshOnce();
      if (!refreshedToken) {
        this.auth.onAuthExpired();
        throw await parseApiErrorResponse(response);
      }

      if (!isSafeToRetryAfterRefresh(method, options.nonIdempotent)) {
        throw new ApiError({
          status: 401,
          code: "SESSION_REFRESHED_RETRY_REQUIRED",
          message: "Your session was refreshed. Please submit your request again.",
        });
      }

      response = await this.performFetch(path, options, refreshedToken);
      if (response.status === 401) {
        this.auth.onAuthExpired();
        throw await parseApiErrorResponse(response);
      }
    }

    if (!response.ok) {
      throw await parseApiErrorResponse(response);
    }

    if (response.status === 204) {
      return undefined as T;
    }

    let data: unknown;
    try {
      data = await response.json();
    } catch {
      throw new ApiError({
        status: response.status,
        code: "INVALID_RESPONSE",
        message: "The server returned an unexpected response format.",
      });
    }

    if (options.validate && !options.validate(data)) {
      throw new ApiError({
        status: response.status,
        code: "INVALID_RESPONSE",
        message: "The server response did not match the expected contract.",
      });
    }

    return data as T;
  }

  getAuthMe(signal?: AbortSignal): Promise<CurrentUserResponse> {
    return this.request<CurrentUserResponse>("/api/auth/me", {
      method: "GET",
      signal,
      validate: isCurrentUserResponse,
    });
  }

  getProfile(signal?: AbortSignal): Promise<ProfileResponse> {
    return this.request<ProfileResponse>("/api/profile", {
      method: "GET",
      signal,
      validate: isProfileResponse,
    });
  }

  updateProfile(payload: ProfilePayload, signal?: AbortSignal): Promise<ProfileResponse> {
    return this.request<ProfileResponse>("/api/profile", {
      method: "PUT",
      body: payload,
      signal,
      validate: isProfileResponse,
    });
  }

  getCart(signal?: AbortSignal): Promise<CartResponse> {
    return this.request<CartResponse>("/api/cart", {
      method: "GET",
      signal,
      validate: isCartResponse,
    });
  }

  mutateCartItem(payload: CartMutationRequest, signal?: AbortSignal): Promise<CartResponse> {
    return this.request<CartResponse>("/api/cart/items", {
      method: "POST",
      body: payload,
      signal,
      nonIdempotent: true,
      validate: isCartResponse,
    });
  }

  clearCart(payload: CartClearRequest, signal?: AbortSignal): Promise<CartResponse> {
    return this.request<CartResponse>("/api/cart", {
      method: "DELETE",
      body: payload,
      signal,
      nonIdempotent: true,
      validate: isCartResponse,
    });
  }

  clearCartRestrictions(signal?: AbortSignal): Promise<CartResponse> {
    return this.request<CartResponse>("/api/cart/restrictions", {
      method: "DELETE",
      signal,
      nonIdempotent: true,
      validate: isCartResponse,
    });
  }

  clearConversationRestrictions(
    conversationId: string,
    signal?: AbortSignal
  ): Promise<ConversationResponse> {
    return this.request<ConversationResponse>(
      `/api/conversations/${encodeURIComponent(conversationId)}/restrictions`,
      {
        method: "DELETE",
        signal,
        nonIdempotent: true,
        validate: isConversationResponse,
      }
    );
  }

  previewOrder(
    signalOrOptions?: AbortSignal | { conversationId?: string | null; signal?: AbortSignal }
  ): Promise<OrderPreviewResponse> {
    const isSignal =
      signalOrOptions !== undefined &&
      typeof (signalOrOptions as AbortSignal).aborted === "boolean";
    const signal = isSignal
      ? (signalOrOptions as AbortSignal)
      : (signalOrOptions as { signal?: AbortSignal } | undefined)?.signal;
    const conversationId = isSignal
      ? undefined
      : (signalOrOptions as { conversationId?: string | null } | undefined)?.conversationId;
    return this.request<OrderPreviewResponse>("/api/orders/preview", {
      method: "POST",
      body: conversationId ? { conversation_id: conversationId } : undefined,
      signal,
      nonIdempotent: true,
      validate: isOrderPreviewResponse,
    });
  }

  acknowledgePreview(
    previewSessionId: string,
    payload: OrderPreviewAcknowledgeRequest,
    signal?: AbortSignal
  ): Promise<OrderPreviewResponse> {
    return this.request<OrderPreviewResponse>(
      `/api/orders/preview/${encodeURIComponent(previewSessionId)}/acknowledge`,
      {
        method: "POST",
        body: payload,
        signal,
        nonIdempotent: true,
        validate: isOrderPreviewResponse,
      }
    );
  }

  confirmOrder(payload: OrderPlaceRequest, signal?: AbortSignal): Promise<OrderResponse> {
    return this.request<OrderResponse>("/api/orders/confirm", {
      method: "POST",
      body: payload,
      signal,
      nonIdempotent: true,
      validate: isOrderResponse,
    });
  }

  listOrders(page = 1, pageSize = 20, signal?: AbortSignal): Promise<OrderListResponse> {
    return this.request<OrderListResponse>(
      `/api/orders?page=${encodeURIComponent(page)}&page_size=${encodeURIComponent(pageSize)}`,
      {
        method: "GET",
        signal,
        validate: isOrderListResponse,
      }
    );
  }

  getOrder(orderId: string, signal?: AbortSignal): Promise<OrderResponse> {
    return this.request<OrderResponse>(`/api/orders/${encodeURIComponent(orderId)}`, {
      method: "GET",
      signal,
      validate: isOrderResponse,
    });
  }

  cancelOrder(orderId: string, signal?: AbortSignal): Promise<OrderResponse> {
    return this.request<OrderResponse>(`/api/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: "POST",
      signal,
      nonIdempotent: true,
      validate: isOrderResponse,
    });
  }

  createConversation(title?: string | null, signal?: AbortSignal): Promise<ConversationResponse> {
    return this.request<ConversationResponse>("/api/conversations", {
      method: "POST",
      body: title ? { title } : {},
      signal,
      nonIdempotent: true,
      validate: isConversationResponse,
    });
  }

  listConversations(
    page = 1,
    pageSize = 20,
    signal?: AbortSignal
  ): Promise<ConversationListResponse> {
    return this.request<ConversationListResponse>(
      `/api/conversations?page=${encodeURIComponent(page)}&page_size=${encodeURIComponent(pageSize)}`,
      {
        method: "GET",
        signal,
        validate: isConversationListResponse,
      }
    );
  }

  getConversation(
    conversationId: string,
    signal?: AbortSignal
  ): Promise<ConversationDetailResponse> {
    return this.request<ConversationDetailResponse>(
      `/api/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "GET",
        signal,
        validate: isConversationDetailResponse,
      }
    );
  }

  deleteConversation(conversationId: string, signal?: AbortSignal): Promise<void> {
    return this.request<void>(`/api/conversations/${encodeURIComponent(conversationId)}`, {
      method: "DELETE",
      signal,
    });
  }

  searchRestaurants(
    params: RestaurantSearchParams = {},
    signal?: AbortSignal
  ): Promise<RestaurantDiscoveryResponse> {
    const qs = new URLSearchParams();
    if (params.city) qs.set("city", params.city);
    if (params.cuisine) qs.set("cuisine", params.cuisine);
    if (params.dish_query) qs.set("dish_query", params.dish_query);
    if (params.restaurant_query) qs.set("restaurant_query", params.restaurant_query);
    if (params.min_price_paise !== undefined && params.min_price_paise !== null) {
      qs.set("min_price_paise", String(params.min_price_paise));
    }
    if (
      params.max_price_paise !== undefined &&
      params.max_price_paise !== null &&
      params.max_price_paise > 0
    ) {
      qs.set("max_price_paise", String(params.max_price_paise));
    }
    if (params.diet) qs.set("diet", params.diet);
    for (const allergen of params.allergens ?? []) {
      if (allergen) qs.append("allergens", allergen);
    }
    if (params.min_rating !== undefined && params.min_rating !== null) {
      qs.set("min_rating", String(params.min_rating));
    }
    if (params.max_eta_minutes !== undefined && params.max_eta_minutes !== null) {
      qs.set("max_eta_minutes", String(params.max_eta_minutes));
    }
    if (params.spice_level_min !== undefined && params.spice_level_min !== null) {
      qs.set("spice_level_min", String(params.spice_level_min));
    }
    if (params.spice_level_max !== undefined && params.spice_level_max !== null) {
      qs.set("spice_level_max", String(params.spice_level_max));
    }
    if (params.price_band !== undefined && params.price_band !== null) {
      qs.set("price_band", String(params.price_band));
    }
    if (params.open_only !== undefined) {
      qs.set("open_only", String(params.open_only));
    }
    if (params.conversation_id) qs.set("conversation_id", params.conversation_id);
    if (params.page !== undefined) qs.set("page", String(params.page));
    if (params.page_size !== undefined) qs.set("page_size", String(params.page_size));
    const query = qs.toString();
    return this.request<RestaurantDiscoveryResponse>(
      `/api/restaurants${query ? `?${query}` : ""}`,
      {
        method: "GET",
        signal,
        validate: isRestaurantDiscoveryResponse,
      }
    );
  }

  getRestaurantMenu(
    restaurantId: string,
    params: MenuQueryParams = {},
    signal?: AbortSignal
  ): Promise<MenuResponse> {
    const qs = new URLSearchParams();
    if (params.diet) qs.set("diet", params.diet);
    for (const allergen of params.allergens ?? []) {
      if (allergen) qs.append("allergens", allergen);
    }
    if (params.dish_query) qs.set("dish_query", params.dish_query);
    if (params.veg_type) qs.set("veg_type", params.veg_type);
    if (params.available_only !== undefined) {
      qs.set("available_only", String(params.available_only));
    }
    if (params.conversation_id) qs.set("conversation_id", params.conversation_id);
    if (params.page !== undefined) qs.set("page", String(params.page));
    if (params.page_size !== undefined) qs.set("page_size", String(params.page_size));
    const query = qs.toString();
    return this.request<MenuResponse>(
      `/api/restaurants/${encodeURIComponent(restaurantId)}/menu${query ? `?${query}` : ""}`,
      {
        method: "GET",
        signal,
        validate: isMenuResponse,
      }
    );
  }

  /**
   * Open an authenticated SSE stream for POST /api/conversations/{id}/messages.
   *
   * On HTTP 401 before streaming starts, attempts one token refresh and retries
   * once (safe because the backend rejects 401 before running the turn).
   */
  async openConversationStream(
    conversationId: string,
    body: { content: string; client_turn_id: string },
    signal?: AbortSignal
  ): Promise<Response> {
    const path = `/api/conversations/${encodeURIComponent(conversationId)}/messages`;
    const initialToken = await this.auth.getAccessToken();

    const doFetch = async (token: string | null): Promise<Response> => {
      const headers: Record<string, string> = {
        Accept: "text/event-stream",
        "Content-Type": "application/json",
      };
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      try {
        return await this.fetchImpl(`${this.baseUrl}${path}`, {
          method: "POST",
          headers,
          body: JSON.stringify(body),
          signal,
        });
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          throw new ApiError({
            status: 0,
            code: "REQUEST_ABORTED",
            message: "Stream cancelled.",
            isNetworkError: true,
          });
        }
        throw new ApiError({
          status: 0,
          code: "NETWORK_ERROR",
          message: "Unable to reach the Twiggy Genie server. Please try again.",
          isNetworkError: true,
        });
      }
    };

    let response = await doFetch(initialToken);
    if (response.status === 401) {
      const refreshed = await this.refreshOnce();
      if (!refreshed) {
        this.auth.onAuthExpired();
        throw await parseApiErrorResponse(response);
      }
      response = await doFetch(refreshed);
      if (response.status === 401) {
        this.auth.onAuthExpired();
        throw await parseApiErrorResponse(response);
      }
    }

    if (!response.ok) {
      throw await parseApiErrorResponse(response);
    }

    return response;
  }
}
