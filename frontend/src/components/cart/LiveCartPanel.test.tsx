import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LiveCartPanel } from "./LiveCartPanel";
import { CartDrawer } from "./CartDrawer";
import type { CartStoreState } from "@/contexts/CartContext";

const refreshCartMock = vi.fn();
const setItemQuantityMock = vi.fn();
const removeItemMock = vi.fn();
const clearCartMock = vi.fn();
const clearCartRestrictionsMock = vi.fn();
const dismissMutationErrorMock = vi.fn();
const openPreviewMock = vi.fn();

let cartState: CartStoreState = {
  ownerUserId: "u1",
  status: "confirmed",
  cart: null,
  loadError: null,
  mutationError: null,
  pendingTarget: null,
  lastUpdatedAt: null,
};

vi.mock("@/contexts/CartContext", () => ({
  useCart: () => ({
    state: cartState,
    refreshCart: refreshCartMock,
    handleSseCartUpdated: vi.fn(),
    setItemQuantity: setItemQuantityMock,
    removeItem: removeItemMock,
    clearCart: clearCartMock,
    clearCartRestrictions: clearCartRestrictionsMock,
    dismissMutationError: dismissMutationErrorMock,
  }),
}));

vi.mock("@/contexts/OrderPreviewContext", () => ({
  useOrderPreview: () => ({
    state: { isOpen: false, status: "closed", preview: null, error: null },
    openPreview: openPreviewMock,
    closePreview: vi.fn(),
    setAckBudgetChecked: vi.fn(),
    setAckHighValueChecked: vi.fn(),
    setCustomerInstructions: vi.fn(),
    submitAcknowledgements: vi.fn(),
    confirmOrder: vi.fn(),
  }),
}));

const POPULATED_CART = {
  cart_id: "cart-1",
  version: 2,
  restaurant_id: "R001",
  restaurant: {
    id: "R001",
    name: "Spice Route",
    city: "Bengaluru",
    cuisine: "North Indian",
    open_hours: "10:00-23:00",
    timezone: "Asia/Kolkata",
    currently_open: true,
    eta_minutes: 28,
    eta_basis: "city_estimate" as const,
    eta_assumptions: "City-level estimate",
  },
  items: [
    {
      cart_item_id: "ci-1",
      dish_id: "D1",
      name: "Paneer Tikka",
      veg_type: "veg",
      jain_friendly: true,
      quantity: 2,
      unit_price_paise: 20000,
      unit_price_paise_at_add: 18000,
      price_changed: true,
      line_subtotal_paise: 40000,
      is_available: true,
      safety_status: "ALLOWED",
      safety_reason: "Matches veg diet",
      cross_contamination_warning: false,
      stale_reasons: [],
    },
  ],
  subtotal_paise: 40000,
  delivery_fee_paise: 3000,
  platform_fee_paise: 0,
  gst_paise: 0,
  total_paise: 43000,
  is_simulation_policy: true,
  has_stale_items: false,
  stale_reasons: [],
  cross_contamination_warning: false,
  warnings: [],
  idempotent_replay: false,
};

describe("LiveCartPanel & CartDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cartState = {
      ownerUserId: "u1",
      status: "confirmed",
      cart: null,
      loadError: null,
      mutationError: null,
      pendingTarget: null,
      lastUpdatedAt: null,
    };
  });

  it("renders empty state when cart has no items", () => {
    cartState = {
      ...cartState,
      cart: { ...POPULATED_CART, cart_id: null, version: 0, restaurant: null, items: [], subtotal_paise: 0, delivery_fee_paise: 0, total_paise: 0 },
    };
    render(<LiveCartPanel />);
    expect(screen.getByText("Your cart is empty")).toBeInTheDocument();
  });

  it("renders populated cart, simulated fee label, price drift, and triggers mutations", () => {
    cartState = { ...cartState, cart: POPULATED_CART };
    render(<LiveCartPanel />);

    expect(screen.getByText("Spice Route")).toBeInTheDocument();
    expect(screen.getByText("Paneer Tikka")).toBeInTheDocument();
    expect(screen.getByText("Jain")).toBeInTheDocument();
    expect(screen.getByText(/Price updated from ₹180/)).toBeInTheDocument();
    expect(screen.getByText("(simulated)")).toBeInTheDocument();
    expect(screen.getByText("₹430")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Increase quantity of Paneer Tikka" }));
    expect(setItemQuantityMock).toHaveBeenCalledWith("D1", 3);

    fireEvent.click(screen.getByRole("button", { name: "Decrease quantity of Paneer Tikka" }));
    expect(setItemQuantityMock).toHaveBeenCalledWith("D1", 1);

    fireEvent.click(screen.getByRole("button", { name: "Remove Paneer Tikka" }));
    expect(removeItemMock).toHaveBeenCalledWith("D1");

    fireEvent.click(screen.getByRole("button", { name: /Clear cart/i }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Clear" }));
    expect(clearCartMock).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Review & Confirm Order" }));
    expect(openPreviewMock).toHaveBeenCalledTimes(1);
  });

  it("opens mobile cart drawer from summary bar and closes on Escape", () => {
    cartState = { ...cartState, cart: POPULATED_CART };
    const onOpenChange = vi.fn();
    const { rerender } = render(<CartDrawer open={false} onOpenChange={onOpenChange} />);
    const trigger = screen.getByRole("button", { name: "Open cart drawer" });
    trigger.focus();

    rerender(<CartDrawer open={true} onOpenChange={onOpenChange} />);
    const dialog = screen.getByRole("dialog", { name: "Your Cart" });
    expect(dialog).toBeInTheDocument();
    expect(dialog.contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onOpenChange).toHaveBeenCalledWith(false);

    // Focus restores to trigger when closed
    rerender(<CartDrawer open={false} onOpenChange={onOpenChange} />);
    expect(document.activeElement).toBe(trigger);
  });

  it("scopes aria-live strictly to cart totals dl and uses >= 36px stepper touch targets", () => {
    cartState = { ...cartState, cart: POPULATED_CART };
    render(<LiveCartPanel />);
    const dec = screen.getByRole("button", { name: "Decrease quantity of Paneer Tikka" });
    const inc = screen.getByRole("button", { name: "Increase quantity of Paneer Tikka" });
    expect(dec.className).toContain("h-9 w-9");
    expect(inc.className).toContain("h-9 w-9");
    const reviewBtn = screen.getByRole("button", { name: "Review & Confirm Order" });
    expect(reviewBtn.closest("[aria-live]")).toBeNull();
    expect(screen.getByText("Total").closest("[aria-live='polite']")).not.toBeNull();
  });

  it("displays temporary cart restrictions distinctly and allows clearing them", () => {
    cartState = {
      ...cartState,
      status: "confirmed",
      cart: {
        ...POPULATED_CART,
        active_diet: "veg",
        active_allergens: ["peanut"],
      },
    };
    render(<LiveCartPanel />);
    expect(screen.getByTestId("cart-temp-restrictions")).toBeInTheDocument();
    expect(screen.getByText(/Diet: veg/)).toBeInTheDocument();
    expect(screen.getByText(/Allergens: peanut/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear temporary cart restrictions" }));
    expect(clearCartRestrictionsMock).toHaveBeenCalledTimes(1);
  });
});
