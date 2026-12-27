import React from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CartProvider, useCart } from "./CartContext";
import type { CartResponse } from "@/lib/api/cart-types";
import { ApiError } from "@/lib/api/errors";

const getCartMock = vi.fn();
const mutateCartItemMock = vi.fn();
const clearCartMock = vi.fn();
const clearCartRestrictionsMock = vi.fn();

const stableApiClient = {
  getCart: getCartMock,
  mutateCartItem: mutateCartItemMock,
  clearCart: clearCartMock,
  clearCartRestrictions: clearCartRestrictionsMock,
};

let currentUser: { id: string; email: string } | null = { id: "u1", email: "u1@example.com" };

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: currentUser,
    isLoading: false,
    apiClient: stableApiClient,
  }),
}));

function makeCart(version = 1, subtotal = 20000): CartResponse {
  return {
    cart_id: version === 0 ? null : "cart-1",
    version,
    restaurant_id: version === 0 ? null : "R001",
    restaurant:
      version === 0
        ? null
        : {
            id: "R001",
            name: "Spice Route",
            city: "Bengaluru",
            cuisine: "North Indian",
            open_hours: "10:00-23:00",
            timezone: "Asia/Kolkata",
            currently_open: true,
            eta_minutes: 28,
            eta_basis: "city_estimate",
            eta_assumptions: "City-level estimate",
          },
    items:
      version === 0
        ? []
        : [
            {
              cart_item_id: "ci-1",
              dish_id: "D1",
              name: "Paneer Tikka",
              veg_type: "veg",
              jain_friendly: false,
              quantity: 1,
              unit_price_paise: subtotal,
              unit_price_paise_at_add: subtotal,
              price_changed: false,
              line_subtotal_paise: subtotal,
              is_available: true,
              safety_status: "ALLOWED",
              safety_reason: "Matches veg diet",
              cross_contamination_warning: false,
              stale_reasons: [],
            },
          ],
    subtotal_paise: subtotal,
    delivery_fee_paise: version === 0 ? 0 : 3000,
    platform_fee_paise: 0,
    gst_paise: 0,
    total_paise: version === 0 ? 0 : subtotal + 3000,
    is_simulation_policy: true,
    has_stale_items: false,
    stale_reasons: [],
    cross_contamination_warning: false,
    warnings: [],
    idempotent_replay: false,
  };
}

function wrapper({ children }: { children: React.ReactNode }) {
  return <CartProvider>{children}</CartProvider>;
}

describe("CartContext", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentUser = { id: "u1", email: "u1@example.com" };
  });

  it("loads cart on authentication and clears on logout", async () => {
    getCartMock.mockResolvedValue(makeCart(1, 20000));
    const { result, rerender } = renderHook(() => useCart(), { wrapper });

    await waitFor(() => {
      expect(result.current.state.status).toBe("confirmed");
    });
    expect(result.current.state.cart?.total_paise).toBe(23000);

    currentUser = null;
    rerender();
    await waitFor(() => {
      expect(result.current.state.cart).toBeNull();
      expect(result.current.state.status).toBe("idle");
    });
  });

  it("retains last confirmed cart on mutation failure and refreshes on CART_VERSION_CONFLICT", async () => {
    getCartMock.mockResolvedValueOnce(makeCart(1, 20000)).mockResolvedValueOnce(makeCart(2, 40000));
    mutateCartItemMock
      .mockRejectedValueOnce(new ApiError({ status: 422, code: "DIETARY_CONFLICT", message: "Not veg" }))
      .mockRejectedValueOnce(
        new ApiError({ status: 409, code: "CART_VERSION_CONFLICT", message: "Stale" })
      );

    const { result } = renderHook(() => useCart(), { wrapper });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(1));

    await act(async () => {
      await result.current.setItemQuantity("D1", 2);
    });
    expect(result.current.state.cart?.version).toBe(1);
    expect(result.current.state.mutationError?.code).toBe("DIETARY_CONFLICT");

    await act(async () => {
      await result.current.setItemQuantity("D1", 2);
    });
    await waitFor(() => {
      expect(result.current.state.cart?.version).toBe(2);
    });
    expect(getCartMock).toHaveBeenCalledTimes(2);
  });

  it("deduplicates repeated SSE cart_updated events into single-flight plus one trailing refresh", async () => {
    let resolveSecond!: (value: CartResponse) => void;
    getCartMock
      .mockResolvedValueOnce(makeCart(1, 20000))
      .mockImplementationOnce(
        () =>
          new Promise<CartResponse>((resolve) => {
            resolveSecond = resolve;
          })
      )
      .mockResolvedValueOnce(makeCart(3, 60000));

    const { result } = renderHook(() => useCart(), { wrapper });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(1));

    act(() => {
      result.current.handleSseCartUpdated();
      result.current.handleSseCartUpdated();
      result.current.handleSseCartUpdated();
    });
    // Only 1 in-flight refresh started during the burst (total calls = initial + 1).
    expect(getCartMock).toHaveBeenCalledTimes(2);

    await act(async () => {
      resolveSecond(makeCart(2, 40000));
    });
    // Exactly one trailing refresh executes afterwards (total calls = 3).
    await waitFor(() => {
      expect(getCartMock).toHaveBeenCalledTimes(3);
      expect(result.current.state.cart?.version).toBe(3);
    });
  });

  it("discards stale delayed responses and prevents leak on account switch", async () => {
    let resolveOld!: (value: CartResponse) => void;
    getCartMock
      .mockImplementationOnce(
        () =>
          new Promise<CartResponse>((resolve) => {
            resolveOld = resolve;
          })
      )
      .mockResolvedValueOnce(makeCart(5, 50000));

    const { result, rerender } = renderHook(() => useCart(), { wrapper });
    expect(getCartMock).toHaveBeenCalledTimes(1);

    currentUser = { id: "u2", email: "u2@example.com" };
    rerender();
    await waitFor(() => expect(result.current.state.cart?.version).toBe(5));

    await act(async () => {
      resolveOld(makeCart(1, 10000));
    });
    // Old user's late response must never overwrite u2's cart.
    expect(result.current.state.cart?.version).toBe(5);
  });

  it("defers SSE cart_updated refresh during an in-flight mutation and drains once after settlement (P2-1)", async () => {
    let resolveMutation!: (value: CartResponse) => void;
    let resolveTrailingGet!: (value: CartResponse) => void;

    getCartMock
      .mockResolvedValueOnce(makeCart(1, 20000))
      .mockImplementationOnce(
        () =>
          new Promise<CartResponse>((resolve) => {
            resolveTrailingGet = resolve;
          })
      );
    mutateCartItemMock.mockImplementationOnce(
      () =>
        new Promise<CartResponse>((resolve) => {
          resolveMutation = resolve;
        })
    );

    const { result } = renderHook(() => useCart(), { wrapper });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(1));
    expect(getCartMock).toHaveBeenCalledTimes(1);

    // Start mutation (keep unresolved).
    let mutPromise!: Promise<void>;
    act(() => {
      mutPromise = result.current.setItemQuantity("D1", 2);
    });
    expect(result.current.state.status).toBe("mutating");

    // Repeated SSE invalidations during mutation must NOT launch a concurrent GET.
    act(() => {
      result.current.handleSseCartUpdated();
      result.current.handleSseCartUpdated();
      result.current.handleSseCartUpdated();
    });
    expect(getCartMock).toHaveBeenCalledTimes(1);

    // Resolve mutation with v2 -> exactly one queued trailing GET starts.
    await act(async () => {
      resolveMutation(makeCart(2, 40000));
      await mutPromise;
    });
    expect(result.current.state.cart?.version).toBe(2);
    expect(getCartMock).toHaveBeenCalledTimes(2);

    // Resolve trailing GET with authoritative v3 -> final state is v3.
    await act(async () => {
      resolveTrailingGet(makeCart(3, 60000));
    });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(3));
    expect(getCartMock).toHaveBeenCalledTimes(2);
  });

  it("aborts in-flight mutation and drops queued refresh on account switch (P3-1)", async () => {
    let resolveOldMut!: (value: CartResponse) => void;
    let capturedMutSignal: AbortSignal | undefined;

    getCartMock
      .mockResolvedValueOnce(makeCart(1, 20000))
      .mockResolvedValueOnce(makeCart(9, 90000));
    mutateCartItemMock.mockImplementationOnce((_payload, signal: AbortSignal) => {
      capturedMutSignal = signal;
      return new Promise<CartResponse>((resolve) => {
        resolveOldMut = resolve;
      });
    });

    const { result, rerender } = renderHook(() => useCart(), { wrapper });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(1));

    let oldMutPromise!: Promise<void>;
    act(() => {
      oldMutPromise = result.current.setItemQuantity("D1", 2);
      result.current.handleSseCartUpdated();
    });

    // Switch to User B while User A's mutation is in flight with a queued refresh.
    currentUser = { id: "u2", email: "u2@example.com" };
    rerender();
    expect(capturedMutSignal?.aborted).toBe(true);
    await waitFor(() => expect(result.current.state.cart?.version).toBe(9));

    // Late resolution of User A's mutation must not leak or trigger User A's queued refresh.
    await act(async () => {
      resolveOldMut(makeCart(2, 40000));
      await oldMutPromise;
    });
    expect(result.current.state.cart?.version).toBe(9);
    expect(result.current.state.ownerUserId).toBe("u2");
    expect(getCartMock).toHaveBeenCalledTimes(2);
  });

  it("keeps the same user-scoped cart across conversation navigation without refetching (P3-1)", async () => {
    getCartMock.mockResolvedValueOnce(makeCart(4, 35000));

    // Simulate switching /c/conv-1 -> /c/conv-2 beneath the same mounted CartProvider.
    const { result, rerender } = renderHook(
      ({ convId }) => {
        void convId;
        return useCart();
      },
      { wrapper, initialProps: { convId: "conv-1" } }
    );

    await waitFor(() => expect(result.current.state.cart?.version).toBe(4));
    expect(getCartMock).toHaveBeenCalledTimes(1);

    rerender({ convId: "conv-2" });
    expect(result.current.state.cart?.version).toBe(4);
    expect(getCartMock).toHaveBeenCalledTimes(1);
  });

  it("drains queued trailing refresh after clearCartRestrictions completes", async () => {
    let resolveClear!: (value: CartResponse) => void;
    getCartMock
      .mockResolvedValueOnce(makeCart(1, 20000))
      .mockResolvedValueOnce(makeCart(2, 25000));
    clearCartRestrictionsMock.mockImplementationOnce(
      () =>
        new Promise<CartResponse>((resolve) => {
          resolveClear = resolve;
        })
    );

    const { result } = renderHook(() => useCart(), { wrapper });
    await waitFor(() => expect(result.current.state.cart?.version).toBe(1));

    let clearPromise!: Promise<void>;
    act(() => {
      clearPromise = result.current.clearCartRestrictions();
      result.current.handleSseCartUpdated();
    });

    await act(async () => {
      resolveClear(makeCart(1, 20000));
      await clearPromise;
    });
    await waitFor(() => expect(getCartMock).toHaveBeenCalledTimes(2));
    expect(result.current.state.cart?.version).toBe(2);
  });
});
