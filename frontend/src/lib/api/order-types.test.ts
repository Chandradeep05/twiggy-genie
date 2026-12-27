import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "./client";
import {
  isOrderListResponse,
  isOrderPlaceRequestValid,
  isOrderPreviewResponse,
  isOrderResponse,
} from "./order-types";

const PREVIEW_ID = "11111111-1111-4111-8111-111111111111";
const CONF_ID = "22222222-2222-4222-8222-222222222222";
const ORDER_ID = "33333333-3333-4333-8333-333333333333";
const ITEM_ID = "44444444-4444-4444-8444-444444444444";

function makePreview(overrides: Record<string, unknown> = {}) {
  return {
    preview_session_id: PREVIEW_ID,
    confirmation_id: null,
    cart_version: 2,
    restaurant_id: "R001",
    restaurant_name: "Spice Route",
    items: [
      {
        dish_id: "D1",
        name: "Paneer Tikka",
        veg_type: "veg",
        jain_friendly: false,
        quantity: 2,
        unit_price_paise: 20000,
        unit_price_paise_at_add: 20000,
        price_changed: false,
        line_total_paise: 40000,
        prep_minutes: 15,
      },
    ],
    subtotal_paise: 40000,
    delivery_fee_paise: 3000,
    platform_fee_paise: 0,
    gst_paise: 0,
    total_paise: 43000,
    prep_minutes: 15,
    eta_minutes: 28,
    eta_basis: "city_estimate",
    eta_assumptions: "City-level estimate",
    effective_budget_paise: 30000,
    budget_exceeded: true,
    budget_acknowledged: false,
    high_value_required: false,
    high_value_acknowledged: false,
    required_acknowledgements: ["BUDGET_EXCEEDED"],
    price_drift_detected: false,
    cross_contamination_warning: false,
    warnings: [],
    expires_at: "2026-12-26T12:30:00Z",
    ...overrides,
  };
}

function makeOrder(overrides: Record<string, unknown> = {}) {
  return {
    id: ORDER_ID,
    order_number: "TG-20261226-ABCD1234",
    status: "PLACED",
    restaurant_id: "R001",
    restaurant_name: "Spice Route",
    items: [
      {
        id: ITEM_ID,
        dish_id: "D1",
        dish_name: "Paneer Tikka",
        veg_type: "veg",
        jain_friendly: false,
        unit_price_paise: 20000,
        quantity: 2,
        line_total_paise: 40000,
      },
    ],
    subtotal_paise: 40000,
    delivery_fee_paise: 3000,
    platform_fee_paise: 0,
    gst_paise: 0,
    total_paise: 43000,
    prep_minutes: 15,
    eta_minutes: 28,
    eta_basis: "city_estimate",
    delivery_address: "12 MG Road",
    delivery_city: "Bengaluru",
    customer_instructions: "Ring bell",
    placed_at: "2026-12-26T12:25:00Z",
    cancelled_at: null,
    is_cancellable: true,
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("order-types validators", () => {
  it("validates preview responses, acknowledgements, and rejects malformed payloads", () => {
    expect(isOrderPreviewResponse(makePreview())).toBe(true);
    expect(isOrderPreviewResponse(makePreview({ confirmation_id: CONF_ID, required_acknowledgements: [] }))).toBe(true);
    expect(isOrderPreviewResponse(makePreview({ preview_session_id: "not-a-uuid" }))).toBe(false);
    expect(isOrderPreviewResponse(makePreview({ conversation_id: "not-a-uuid" }))).toBe(false);
    expect(isOrderPreviewResponse(makePreview({ total_paise: 430.5 }))).toBe(false);
    expect(isOrderPreviewResponse(makePreview({ required_acknowledgements: ["UNKNOWN_ACK"] }))).toBe(false);
  });

  it("validates order detail, statuses, list pagination, and confirmation requests", () => {
    expect(isOrderResponse(makeOrder())).toBe(true);
    expect(isOrderResponse(makeOrder({ status: "CANCELLED", cancelled_at: "2026-12-26T12:26:00Z", is_cancellable: false }))).toBe(true);
    expect(isOrderResponse(makeOrder({ status: "SHIPPED" }))).toBe(false);
    expect(isOrderResponse(makeOrder({ is_cancellable: "yes" }))).toBe(false);
    expect(
      isOrderListResponse({
        items: [makeOrder()],
        pagination: { page: 1, page_size: 20, total: 1, total_pages: 1 },
      })
    ).toBe(true);

    expect(isOrderPlaceRequestValid({ confirmation_id: CONF_ID }).valid).toBe(true);
    expect(isOrderPlaceRequestValid({ confirmation_id: "bad" }).valid).toBe(false);
    expect(
      isOrderPlaceRequestValid({ confirmation_id: CONF_ID, customer_instructions: "x".repeat(501) }).valid
    ).toBe(false);
  });
});

describe("ApiClient order methods", () => {
  it("attaches Bearer token and does not auto-retry confirmOrder or cancelOrder after 401 refresh", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401));
    const refreshAccessToken = vi.fn().mockResolvedValue("jwt-new");
    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "jwt-old", refreshAccessToken, onAuthExpired: vi.fn() },
    });

    await expect(client.confirmOrder({ confirmation_id: CONF_ID })).rejects.toMatchObject({
      status: 401,
      code: "SESSION_REFRESHED_RETRY_REQUIRED",
    });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    expect((fetchImpl.mock.calls[0][1].headers as Record<string, string>).Authorization).toBe(
      "Bearer jwt-old"
    );

    await expect(client.cancelOrder(ORDER_ID)).rejects.toMatchObject({
      status: 401,
      code: "SESSION_REFRESHED_RETRY_REQUIRED",
    });
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it("preserves CONFIRMATION_ALREADY_USED with existing_order_id and ORDER_NOT_CANCELLABLE", async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: {
              code: "CONFIRMATION_ALREADY_USED",
              message: "Already placed.",
              existing_order_id: ORDER_ID,
            },
          },
          409
        )
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: "ORDER_NOT_CANCELLABLE", message: "Too late to cancel." } },
          409
        )
      );

    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "jwt", refreshAccessToken: async () => null, onAuthExpired: vi.fn() },
    });

    await expect(client.confirmOrder({ confirmation_id: CONF_ID })).rejects.toMatchObject({
      status: 409,
      code: "CONFIRMATION_ALREADY_USED",
      existingOrderId: ORDER_ID,
    });
    await expect(client.cancelOrder(ORDER_ID)).rejects.toMatchObject({
      status: 409,
      code: "ORDER_NOT_CANCELLABLE",
    });
  });

  it("supports preview with optional conversation_id/signal/no-args, acknowledge, confirm, and cancel", async () => {
    const CONV_ID = "55555555-5555-4555-8555-555555555555";
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(makePreview({ conversation_id: CONV_ID })))
      .mockResolvedValueOnce(jsonResponse(makePreview()))
      .mockResolvedValueOnce(jsonResponse(makePreview()))
      .mockResolvedValueOnce(jsonResponse(makePreview({ confirmation_id: CONF_ID, conversation_id: CONV_ID, required_acknowledgements: [] })))
      .mockResolvedValueOnce(jsonResponse(makeOrder()))
      .mockResolvedValueOnce(
        jsonResponse({ items: [makeOrder()], pagination: { page: 1, page_size: 20, total: 1, total_pages: 1 } })
      )
      .mockRejectedValueOnce(new DOMException("aborted", "AbortError"));

    const client = new ApiClient({
      baseUrl: "http://api.test",
      fetchImpl,
      auth: { getAccessToken: async () => "jwt", refreshAccessToken: async () => null, onAuthExpired: vi.fn() },
    });

    const p1 = await client.previewOrder({ conversationId: CONV_ID });
    expect(p1.required_acknowledgements).toEqual(["BUDGET_EXCEEDED"]);
    expect(p1.conversation_id).toBe(CONV_ID);
    expect(JSON.parse(fetchImpl.mock.calls[0][1].body as string)).toEqual({
      conversation_id: CONV_ID,
    });

    // No-args and AbortSignal forms remain backwards-compatible without sending conversation_id
    await client.previewOrder();
    await client.previewOrder(new AbortController().signal);
    expect(fetchImpl.mock.calls[1][1].body).toBeUndefined();
    expect(fetchImpl.mock.calls[2][1].body).toBeUndefined();

    const p2 = await client.acknowledgePreview(PREVIEW_ID, {
      acknowledge_budget_exceeded: true,
      acknowledge_high_value: false,
      conversation_id: CONV_ID,
    });
    expect(p2.confirmation_id).toBe(CONF_ID);
    expect(JSON.parse(fetchImpl.mock.calls[3][1].body as string)).toEqual({
      acknowledge_budget_exceeded: true,
      acknowledge_high_value: false,
      conversation_id: CONV_ID,
    });

    const ord = await client.confirmOrder({
      confirmation_id: CONF_ID,
      conversation_id: CONV_ID,
    });
    expect(ord.id).toBe(ORDER_ID);
    expect(JSON.parse(fetchImpl.mock.calls[4][1].body as string)).toEqual({
      confirmation_id: CONF_ID,
      conversation_id: CONV_ID,
    });

    const list = await client.listOrders(1, 20);
    expect(list.items[0].id).toBe(ORDER_ID);

    await expect(client.getOrder(ORDER_ID, new AbortController().signal)).rejects.toMatchObject({
      code: "REQUEST_ABORTED",
    });
  });
});
