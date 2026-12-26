import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OrdersPage from "./page";
import type { OrderResponse } from "@/lib/api/order-types";

const replaceMock = vi.fn();
const signOutMock = vi.fn();
const listOrdersMock = vi.fn();
const stableApiClient = { listOrders: listOrdersMock };
let currentUser: { id: string; email: string } | null = { id: "u1", email: "u1@example.com" };

vi.mock("next/navigation", () => ({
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

function makeOrder(id: string, num: string, status: OrderResponse["status"]): OrderResponse {
  return {
    id,
    order_number: num,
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
        quantity: 1,
        line_total_paise: 20000,
      },
    ],
    subtotal_paise: 20000,
    delivery_fee_paise: 3000,
    platform_fee_paise: 0,
    gst_paise: 0,
    total_paise: 23000,
    prep_minutes: 15,
    eta_minutes: 25,
    eta_basis: "city_estimate",
    delivery_address: "12 MG Road",
    delivery_city: "Bengaluru",
    customer_instructions: null,
    placed_at: "2026-12-26T12:25:00Z",
    cancelled_at: null,
    is_cancellable: status === "PLACED",
  };
}

describe("OrdersPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentUser = { id: "u1", email: "u1@example.com" };
  });

  it("renders empty state when user has no orders", async () => {
    listOrdersMock.mockResolvedValue({
      items: [],
      pagination: { page: 1, page_size: 20, total: 0, total_pages: 0 },
    });
    render(<OrdersPage />);
    expect(await screen.findByText("No orders yet")).toBeInTheDocument();
  });

  it("renders paginated order history and handles account switch cleanup", async () => {
    listOrdersMock
      .mockResolvedValueOnce({
        items: [makeOrder("o1", "TG-001", "PLACED")],
        pagination: { page: 1, page_size: 20, total: 21, total_pages: 2 },
      })
      .mockResolvedValueOnce({
        items: [makeOrder("o2", "TG-002", "DELIVERED")],
        pagination: { page: 2, page_size: 20, total: 21, total_pages: 2 },
      })
      .mockResolvedValueOnce({
        items: [],
        pagination: { page: 1, page_size: 20, total: 0, total_pages: 0 },
      });

    const { rerender } = render(<OrdersPage />);
    expect(await screen.findByText(/TG-001/)).toBeInTheDocument();
    expect(screen.getByText("Placed")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/TG-002/)).toBeInTheDocument();
    expect(screen.getByText("Delivered")).toBeInTheDocument();

    currentUser = { id: "u2", email: "u2@example.com" };
    rerender(<OrdersPage />);
    await waitFor(() => expect(screen.getByText("No orders yet")).toBeInTheDocument());
  });
});
