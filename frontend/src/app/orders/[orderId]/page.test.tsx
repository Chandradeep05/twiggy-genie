import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import OrderDetailPage from "./page";
import { ApiError } from "@/lib/api/errors";
import type { OrderResponse } from "@/lib/api/order-types";

const replaceMock = vi.fn();
const signOutMock = vi.fn();
const getOrderMock = vi.fn();
const cancelOrderMock = vi.fn();
const stableApiClient = { getOrder: getOrderMock, cancelOrder: cancelOrderMock };
let currentUser: { id: string; email: string } | null = { id: "u1", email: "u1@example.com" };
let currentOrderId = "33333333-3333-4333-8333-333333333333";

vi.mock("next/navigation", () => ({
  useParams: () => ({ orderId: currentOrderId }),
  useRouter: () => ({ replace: replaceMock }),
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: currentUser,
    isLoading: false,
    apiClient: stableApiClient,
    signOut: signOutMock,
  }),
}));

function makeOrder(
  status: OrderResponse["status"] = "PLACED",
  isCancellable = true
): OrderResponse {
  return {
    id: "33333333-3333-4333-8333-333333333333",
    order_number: "TG-20261226-ABCD1234",
    status,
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
    cancelled_at: status === "CANCELLED" ? "2026-12-26T12:26:00Z" : null,
    is_cancellable: isCancellable,
  };
}

describe("OrderDetailPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentUser = { id: "u1", email: "u1@example.com" };
    currentOrderId = "33333333-3333-4333-8333-333333333333";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("polls every 10s when visible & non-terminal, pauses when hidden, and stops on DELIVERED", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });

    getOrderMock
      .mockResolvedValueOnce(makeOrder("PLACED", true))
      .mockResolvedValueOnce(makeOrder("ACCEPTED", false))
      .mockResolvedValueOnce(makeOrder("DELIVERED", false));

    const { unmount } = render(<OrderDetailPage />);
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText(/TG-20261226-ABCD1234/)).toBeInTheDocument();
    expect(getOrderMock).toHaveBeenCalledTimes(1);

    // Hidden tab suppresses polling
    visibility = "hidden";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(1);

    // Visible tab resumes polling -> ACCEPTED (no cancel button)
    visibility = "visible";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("button", { name: "Cancel Order" })).not.toBeInTheDocument();

    // Next poll -> DELIVERED (terminal: polling stops)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(3);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(3);
    unmount();
  });

  it("handles inline cancellation and 409 ORDER_NOT_CANCELLABLE refresh", async () => {
    getOrderMock
      .mockResolvedValueOnce(makeOrder("PLACED", true))
      .mockResolvedValueOnce(makeOrder("PREPARING", false));
    cancelOrderMock
      .mockRejectedValueOnce(
        new ApiError({ status: 409, code: "ORDER_NOT_CANCELLABLE", message: "Too late." })
      );

    render(<OrderDetailPage />);
    expect(await screen.findByRole("button", { name: "Cancel Order" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel Order" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Cancellation" }));

    expect(await screen.findByText("Too late.")).toBeInTheDocument();
    await waitFor(() => expect(getOrderMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("button", { name: "Cancel Order" })).not.toBeInTheDocument();
  });

  it("cancels order cleanly when eligible", async () => {
    getOrderMock.mockResolvedValueOnce(makeOrder("PLACED", true));
    cancelOrderMock.mockResolvedValueOnce(makeOrder("CANCELLED", false));

    render(<OrderDetailPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel Order" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Cancellation" }));

    expect(await screen.findByText("Order Cancelled")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel Order" })).not.toBeInTheDocument();
  });

  it("ignores stale polling responses when a newer refresh or cancellation has already settled (P3-2)", async () => {
    vi.useFakeTimers();
    let resolvePoll!: (value: OrderResponse) => void;
    let resolveManualRefresh!: (value: OrderResponse) => void;

    getOrderMock
      .mockResolvedValueOnce(makeOrder("PLACED", true))
      .mockImplementationOnce(
        () =>
          new Promise<OrderResponse>((resolve) => {
            resolvePoll = resolve;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise<OrderResponse>((resolve) => {
            resolveManualRefresh = resolve;
          })
      );

    render(<OrderDetailPage />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getAllByText("Placed").length).toBeGreaterThan(0);

    // Advance 10s so background poll starts (seq 2, unresolved)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(2);

    // Trigger manual refresh (seq 3) and resolve it with ACCEPTED first
    fireEvent.click(screen.getByRole("button", { name: /Refresh status/i }));
    await act(async () => {
      resolveManualRefresh(makeOrder("ACCEPTED", false));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getAllByText("Accepted").length).toBeGreaterThan(0);

    // Late resolution of older poll (seq 2 = PLACED) must NOT overwrite ACCEPTED
    await act(async () => {
      resolvePoll(makeOrder("PLACED", true));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getAllByText("Accepted").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Cancel Order" })).not.toBeInTheDocument();
  });

  it("prevents an in-flight background poll from overwriting a newer cancellation and stops polling (P3-2)", async () => {
    vi.useFakeTimers();
    let resolvePoll!: (value: OrderResponse) => void;

    getOrderMock
      .mockResolvedValueOnce(makeOrder("PLACED", true))
      .mockImplementationOnce(
        () =>
          new Promise<OrderResponse>((resolve) => {
            resolvePoll = resolve;
          })
      );
    cancelOrderMock.mockResolvedValueOnce(makeOrder("CANCELLED", false));

    render(<OrderDetailPage />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole("button", { name: "Cancel Order" })).toBeInTheDocument();

    // Background poll starts (seq 2, unresolved)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(2);

    // User confirms cancellation (seq 3) while poll is still in flight
    fireEvent.click(screen.getByRole("button", { name: "Cancel Order" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Cancellation" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText("Order Cancelled")).toBeInTheDocument();

    // Late poll resolves with stale PLACED -> must NOT overwrite CANCELLED, and polling remains stopped
    await act(async () => {
      resolvePoll(makeOrder("PLACED", true));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText("Order Cancelled")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(getOrderMock).toHaveBeenCalledTimes(2);
  });

  it("clears stale order display on orderId transition and ignores late previous-order responses", async () => {
    const order2Id = "55555555-5555-4555-8555-555555555555";
    let resolveStaleOrder1Refresh!: (value: OrderResponse) => void;
    let resolveOrder2!: (value: OrderResponse) => void;

    getOrderMock
      .mockResolvedValueOnce(makeOrder("PLACED", true))
      .mockImplementationOnce(
        () =>
          new Promise<OrderResponse>((resolve) => {
            resolveStaleOrder1Refresh = resolve;
          })
      )
      .mockImplementationOnce(
        () =>
          new Promise<OrderResponse>((resolve) => {
            resolveOrder2 = resolve;
          })
      );

    const { rerender } = render(<OrderDetailPage />);
    expect(await screen.findByText(/TG-20261226-ABCD1234/)).toBeInTheDocument();

    // Start an in-flight refresh on order1 before navigating to order2.
    fireEvent.click(screen.getByRole("button", { name: /Refresh status/i }));

    currentOrderId = order2Id;
    rerender(<OrderDetailPage />);
    expect(screen.queryByText(/TG-20261226-ABCD1234/)).not.toBeInTheDocument();

    // Late resolution for order1 arrives while viewing order2 -> must be ignored.
    await act(async () => {
      resolveStaleOrder1Refresh({
        ...makeOrder("ACCEPTED", false),
        order_number: "TG-20261226-STALE111",
      });
      await Promise.resolve();
    });
    expect(screen.queryByText(/TG-20261226-STALE111/)).not.toBeInTheDocument();

    await act(async () => {
      resolveOrder2({
        ...makeOrder("ACCEPTED", false),
        id: order2Id,
        order_number: "TG-20261226-NEW99999",
      });
      await Promise.resolve();
    });
    expect(await screen.findByText(/TG-20261226-NEW99999/)).toBeInTheDocument();
  });
});
