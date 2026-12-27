import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { OrderPreviewProvider, useOrderPreview } from "@/contexts/OrderPreviewContext";
import { OrderPreviewDrawer } from "./OrderPreviewDrawer";
import { ApiError } from "@/lib/api/errors";
import type { OrderPreviewResponse, OrderResponse } from "@/lib/api/order-types";

const pushMock = vi.fn();
const refreshCartMock = vi.fn();
const previewOrderMock = vi.fn();
const acknowledgePreviewMock = vi.fn();
const confirmOrderMock = vi.fn();
const getProfileMock = vi.fn();

const stableApiClient = {
  previewOrder: previewOrderMock,
  acknowledgePreview: acknowledgePreviewMock,
  confirmOrder: confirmOrderMock,
  getProfile: getProfileMock,
};

let currentUser: { id: string; email: string } | null = { id: "u1", email: "u1@example.com" };
let currentCartVersion = 1;

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: currentUser,
    apiClient: stableApiClient,
  }),
}));

vi.mock("@/contexts/CartContext", () => ({
  useCart: () => ({
    state: { cart: { version: currentCartVersion } },
    refreshCart: refreshCartMock,
  }),
}));

const PREVIEW_ID = "11111111-1111-4111-8111-111111111111";
const CONF_ID = "22222222-2222-4222-8222-222222222222";
const ORDER_ID = "33333333-3333-4333-8333-333333333333";

function makePreview(overrides: Partial<OrderPreviewResponse> = {}): OrderPreviewResponse {
  return {
    preview_session_id: PREVIEW_ID,
    confirmation_id: CONF_ID,
    cart_version: 1,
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
    eta_assumptions: "City estimate",
    effective_budget_paise: null,
    budget_exceeded: false,
    budget_acknowledged: false,
    high_value_required: false,
    high_value_acknowledged: false,
    required_acknowledgements: [],
    price_drift_detected: false,
    cross_contamination_warning: false,
    warnings: [],
    expires_at: new Date(Date.now() + 300_000).toISOString(),
    ...overrides,
  };
}

function makeOrder(): OrderResponse {
  return {
    id: ORDER_ID,
    order_number: "TG-20261226-ABCD1234",
    status: "PLACED",
    restaurant_id: "R001",
    restaurant_name: "Spice Route",
    items: [
      {
        id: "44444444-4444-4444-8444-444444444444",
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
  };
}

function Harness() {
  const { openPreview } = useOrderPreview();
  return (
    <>
      <button type="button" onClick={() => void openPreview()}>
        Open Preview
      </button>
      <OrderPreviewDrawer />
    </>
  );
}

describe("OrderPreviewDrawer & OrderPreviewContext", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentUser = { id: "u1", email: "u1@example.com" };
    currentCartVersion = 1;
    getProfileMock.mockResolvedValue({ delivery_address: "12 MG Road", city: "Bengaluru" });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("enforces independent budget and high-value acknowledgements before enabling confirmation", async () => {
    previewOrderMock.mockResolvedValue(
      makePreview({
        confirmation_id: null,
        total_paise: 250000,
        effective_budget_paise: 50000,
        budget_exceeded: true,
        high_value_required: true,
        required_acknowledgements: ["BUDGET_EXCEEDED", "HIGH_VALUE_CONFIRMATION_REQUIRED"],
      })
    );
    acknowledgePreviewMock.mockResolvedValue(
      makePreview({
        confirmation_id: CONF_ID,
        total_paise: 250000,
        effective_budget_paise: 50000,
        budget_exceeded: true,
        budget_acknowledged: true,
        high_value_required: true,
        high_value_acknowledged: true,
        required_acknowledgements: [],
      })
    );
    confirmOrderMock.mockResolvedValue(makeOrder());

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    expect(screen.getByText("12 MG Road, Bengaluru")).toBeInTheDocument();

    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    const ackBtn = screen.getByRole("button", { name: "Acknowledge & Continue" });
    expect(confirmBtn).toBeDisabled();
    expect(ackBtn).toBeDisabled();

    // Checking only budget is not enough when high-value is also required
    const checkboxes = screen.getAllByRole("checkbox");
    fireEvent.click(checkboxes[0]);
    expect(ackBtn).toBeDisabled();
    expect(confirmBtn).toBeDisabled();

    fireEvent.click(checkboxes[1]);
    expect(ackBtn).not.toBeDisabled();
    fireEvent.click(ackBtn);

    await waitFor(() => {
      expect(acknowledgePreviewMock).toHaveBeenCalledWith(
        PREVIEW_ID,
        { acknowledge_budget_exceeded: true, acknowledge_high_value: true },
        expect.any(AbortSignal)
      );
    });

    await waitFor(() => expect(confirmBtn).not.toBeDisabled());
    fireEvent.change(screen.getByLabelText(/Delivery \/ cooking instructions/i), {
      target: { value: "Ring bell" },
    });
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(confirmOrderMock).toHaveBeenCalledWith(
        { confirmation_id: CONF_ID, customer_instructions: "Ring bell" },
        expect.any(AbortSignal)
      );
    });
    expect(refreshCartMock).toHaveBeenCalledTimes(1);
    expect(pushMock).toHaveBeenCalledWith(`/orders/${ORDER_ID}`);
  });

  it("blocks concurrent double-click confirmation and prevents leak on account switch", async () => {
    let resolveConfirm!: (value: OrderResponse) => void;
    previewOrderMock.mockResolvedValue(makePreview());
    confirmOrderMock.mockImplementationOnce(
      () =>
        new Promise<OrderResponse>((resolve) => {
          resolveConfirm = resolve;
        })
    );

    const { rerender } = render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn).not.toBeDisabled());

    fireEvent.click(confirmBtn);
    fireEvent.click(confirmBtn);
    expect(confirmOrderMock).toHaveBeenCalledTimes(1);
    expect(confirmBtn).toBeDisabled();

    // Account switch while confirmation is in flight aborts/ignores late result
    currentUser = { id: "u2", email: "u2@example.com" };
    rerender(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    await act(async () => {
      resolveConfirm(makeOrder());
    });
    expect(pushMock).not.toHaveBeenCalled();
  });

  it("handles 409 CONFIRMATION_ALREADY_USED by refreshing cart and navigating to existing order", async () => {
    previewOrderMock.mockResolvedValue(makePreview());
    confirmOrderMock.mockRejectedValue(
      new ApiError({
        status: 409,
        code: "CONFIRMATION_ALREADY_USED",
        message: "Already placed.",
        existingOrderId: ORDER_ID,
      })
    );

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn).not.toBeDisabled());
    fireEvent.click(confirmBtn);

    await waitFor(() => {
      expect(pushMock).toHaveBeenCalledWith(`/orders/${ORDER_ID}`);
    });
    expect(refreshCartMock).toHaveBeenCalledTimes(1);
  });

  it("marks preview stale when cart version changes and supports refresh", async () => {
    previewOrderMock
      .mockResolvedValueOnce(makePreview({ cart_version: 1 }))
      .mockResolvedValueOnce(makePreview({ cart_version: 2 }));

    const { rerender } = render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();

    currentCartVersion = 2;
    rerender(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    expect(await screen.findByText(/Your cart changed/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm & Place Order" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Refresh Preview" }));
    await waitFor(() => expect(previewOrderMock).toHaveBeenCalledTimes(2));
    expect(screen.getByRole("button", { name: "Confirm & Place Order" })).not.toBeDisabled();
  });

  it("preserves instructions across temporary close but clears them after placement (P3-1)", async () => {
    previewOrderMock.mockResolvedValue(makePreview());
    confirmOrderMock.mockResolvedValue(makeOrder());

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    const input = screen.getByLabelText(/Delivery \/ cooking instructions/i) as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "No onions" } });
    expect(input.value).toBe("No onions");

    // Temporary close preserves instructions on reopen
    fireEvent.click(screen.getByRole("button", { name: "Close order preview" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    const reopenedInput = (await screen.findByLabelText(
      /Delivery \/ cooking instructions/i
    )) as HTMLTextAreaElement;
    expect(reopenedInput.value).toBe("No onions");

    // Successful placement clears instructions for any future order
    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn).not.toBeDisabled());
    fireEvent.click(confirmBtn);
    await waitFor(() => expect(pushMock).toHaveBeenCalledWith(`/orders/${ORDER_ID}`));

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    const nextInput = (await screen.findByLabelText(
      /Delivery \/ cooking instructions/i
    )) as HTMLTextAreaElement;
    expect(nextInput.value).toBe("");
  });

  it("transitions preview to stale when TTL expires and cleans up timer on close (P3-2)", async () => {
    vi.useFakeTimers();
    const now = Date.now();
    vi.setSystemTime(now);
    previewOrderMock.mockResolvedValue(
      makePreview({ expires_at: new Date(now + 60_000).toISOString() })
    );

    const { unmount } = render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("Spice Route")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm & Place Order" })).not.toBeDisabled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    expect(screen.getByText(/preview has expired/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm & Place Order" })).toBeDisabled();

    // Closing & unmounting clears any scheduled expiry timer
    fireEvent.click(screen.getByRole("button", { name: "Close order preview" }));
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("traps focus inside OrderPreviewDrawer, blocks Escape while confirming, and restores focus on close", async () => {
    let resolveConfirm!: (value: OrderResponse) => void;
    previewOrderMock.mockResolvedValue(makePreview());
    confirmOrderMock.mockImplementationOnce(
      () =>
        new Promise<OrderResponse>((resolve) => {
          resolveConfirm = resolve;
        })
    );

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    const openBtn = screen.getByRole("button", { name: "Open Preview" });
    openBtn.focus();
    fireEvent.click(openBtn);

    const dialog = await screen.findByRole("dialog", { name: "Order Preview & Confirmation" });
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Close via Escape restores focus to open trigger
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(openBtn);

    // Reopen and verify Escape is blocked while confirming
    fireEvent.click(openBtn);
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn).not.toBeDisabled());
    fireEvent.click(confirmBtn);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    await act(async () => {
      resolveConfirm(makeOrder());
    });
  });

  it("disables confirmation when delivery address is missing (P0-3)", async () => {
    getProfileMock.mockResolvedValue({ delivery_address: null, city: "Bengaluru" });
    previewOrderMock.mockResolvedValue(makePreview());

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    expect(
      screen.getByText(/Delivery address required before placing an order/i)
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm & Place Order" })).toBeDisabled();
  });

  it("propagates active conversation_id to preview, acknowledge, and confirm, and marks stale on switch", async () => {
    const CONV_A = "55555555-5555-4555-8555-555555555555";
    const CONV_B = "66666666-6666-4666-8666-666666666666";

    function ConversationHarness() {
      const { openPreview, setActiveConversationId } = useOrderPreview();
      return (
        <>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_A)}>
            Set Conv A
          </button>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_B)}>
            Set Conv B
          </button>
          <button type="button" onClick={() => void openPreview()}>
            Open Active Preview
          </button>
          <OrderPreviewDrawer />
        </>
      );
    }

    previewOrderMock.mockResolvedValue(
      makePreview({
        confirmation_id: null,
        conversation_id: CONV_A,
        budget_exceeded: true,
        required_acknowledgements: ["BUDGET_EXCEEDED"],
      })
    );
    acknowledgePreviewMock.mockResolvedValue(
      makePreview({
        confirmation_id: CONF_ID,
        conversation_id: CONV_A,
        budget_exceeded: true,
        budget_acknowledged: true,
        required_acknowledgements: [],
      })
    );
    confirmOrderMock.mockResolvedValue(makeOrder());

    render(
      <OrderPreviewProvider>
        <ConversationHarness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Set Conv A" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Active Preview" }));

    expect(await screen.findByText("Spice Route")).toBeInTheDocument();
    expect(previewOrderMock).toHaveBeenCalledWith(
      expect.objectContaining({ conversationId: CONV_A })
    );

    fireEvent.click(screen.getByRole("checkbox", { name: /budget/i }));
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge & Continue" }));
    await waitFor(() =>
      expect(acknowledgePreviewMock).toHaveBeenCalledWith(
        PREVIEW_ID,
        expect.objectContaining({
          acknowledge_budget_exceeded: true,
          conversation_id: CONV_A,
        }),
        expect.any(AbortSignal)
      )
    );

    const confirmBtn = screen.getByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn).not.toBeDisabled());

    // Switching conversations invalidates an open preview
    fireEvent.click(screen.getByRole("button", { name: "Set Conv B" }));
    expect(await screen.findByText(/Active conversation changed/i)).toBeInTheDocument();
    expect(confirmBtn).toBeDisabled();

    // Confirming while Conv A preview was active uses CONV_A when not stale
    previewOrderMock.mockResolvedValueOnce(
      makePreview({ confirmation_id: CONF_ID, conversation_id: CONV_A })
    );
    fireEvent.click(screen.getByRole("button", { name: "Set Conv A" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Active Preview" }));
    const confirmBtn2 = await screen.findByRole("button", { name: "Confirm & Place Order" });
    await waitFor(() => expect(confirmBtn2).not.toBeDisabled());
    fireEvent.click(confirmBtn2);
    await waitFor(() =>
      expect(confirmOrderMock).toHaveBeenCalledWith(
        expect.objectContaining({
          confirmation_id: CONF_ID,
          conversation_id: CONV_A,
        }),
        expect.any(AbortSignal)
      )
    );
  });

  it("aborts in-flight loading preview when active conversation changes mid-request", async () => {
    const CONV_A = "55555555-5555-4555-8555-555555555555";
    const CONV_B = "66666666-6666-4666-8666-666666666666";
    let resolveConvA!: (value: OrderPreviewResponse) => void;

    function RaceHarness() {
      const { openPreview, setActiveConversationId } = useOrderPreview();
      return (
        <>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_A)}>
            Set Conv A
          </button>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_B)}>
            Set Conv B
          </button>
          <button type="button" onClick={() => void openPreview()}>
            Open Active Preview
          </button>
          <OrderPreviewDrawer />
        </>
      );
    }

    previewOrderMock.mockImplementationOnce(
      () =>
        new Promise<OrderPreviewResponse>((resolve) => {
          resolveConvA = resolve;
        })
    );

    render(
      <OrderPreviewProvider>
        <RaceHarness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Set Conv A" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Active Preview" }));
    expect(await screen.findByLabelText("Loading order preview")).toBeInTheDocument();

    // Switching to Conv B while Conv A is loading aborts/closes loading drawer cleanly.
    fireEvent.click(screen.getByRole("button", { name: "Set Conv B" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    // Even if Conv A's promise resolves later, drawer must NOT reopen with Conv A!
    await act(async () => {
      resolveConvA(makePreview({ confirmation_id: CONF_ID, conversation_id: CONV_A }));
      await Promise.resolve();
    });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes pre-load error drawer when active conversation changes", async () => {
    const CONV_A = "55555555-5555-4555-8555-555555555555";
    const CONV_B = "66666666-6666-4666-8666-666666666666";

    function ErrorHarness() {
      const { openPreview, setActiveConversationId } = useOrderPreview();
      return (
        <>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_A)}>
            Set Conv A
          </button>
          <button type="button" onClick={() => setActiveConversationId?.(CONV_B)}>
            Set Conv B
          </button>
          <button type="button" onClick={() => void openPreview()}>
            Open Active Preview
          </button>
          <OrderPreviewDrawer />
        </>
      );
    }

    previewOrderMock.mockRejectedValueOnce(
      new ApiError({
        status: 422,
        code: "ALLERGEN_CONFLICT",
        message: "Blocked by dairy allergy",
      })
    );

    render(
      <OrderPreviewProvider>
        <ErrorHarness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Set Conv A" }));
    fireEvent.click(screen.getByRole("button", { name: "Open Active Preview" }));
    expect(await screen.findByText("Blocked by dairy allergy")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Set Conv B" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("falls back to preview delivery address when transient getProfile fetch fails", async () => {
    getProfileMock.mockRejectedValueOnce(
      new ApiError({ status: 503, code: "SERVICE_UNAVAILABLE", message: "Profile temporarily down" })
    );
    previewOrderMock.mockResolvedValueOnce(
      makePreview({
        confirmation_id: CONF_ID,
        delivery_address: "42 MG Road, Bengaluru",
        delivery_city: "Bengaluru",
      })
    );

    render(
      <OrderPreviewProvider>
        <Harness />
      </OrderPreviewProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open Preview" }));
    expect(await screen.findByText(/42 MG Road, Bengaluru/)).toBeInTheDocument();
    expect(screen.queryByText(/Delivery address required/i)).not.toBeInTheDocument();
  });
});
