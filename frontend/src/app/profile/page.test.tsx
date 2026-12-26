import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ProfilePage from "./page";
import { ApiError } from "@/lib/api/errors";

const replaceMock = vi.fn();
const signOutMock = vi.fn();
const getProfileMock = vi.fn();
const updateProfileMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
}));

const stableUser = { id: "u1", email: "u1@example.com" };
const stableSession = { access_token: "jwt" };
const stableApiClient = {
  getProfile: getProfileMock,
  updateProfile: updateProfileMock,
};

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: stableUser,
    session: stableSession,
    isLoading: false,
    configError: null,
    apiClient: stableApiClient,
    signOut: signOutMock,
  }),
}));

describe("ProfilePage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows onboarding state only for documented 404 NOT_FOUND", async () => {
    getProfileMock.mockRejectedValue(
      new ApiError({ status: 404, code: "NOT_FOUND", message: "Profile not yet created." })
    );
    render(<ProfilePage />);
    expect(await screen.findByText("Complete Your Profile")).toBeInTheDocument();
    expect(screen.getByText(/Welcome to Twiggy Genie/i)).toBeInTheDocument();
  });

  it("treats non-documented 404 as an ordinary error", async () => {
    getProfileMock.mockRejectedValue(
      new ApiError({ status: 404, code: "HTTP_404", message: "Endpoint missing." })
    );
    render(<ProfilePage />);
    expect(await screen.findByText("Could not load profile")).toBeInTheDocument();
    expect(screen.getByText("Endpoint missing.")).toBeInTheDocument();
  });

  it("loads profile, warns about unsupported allergens, updates profile, and logs out", async () => {
    getProfileMock.mockResolvedValue({
      user_id: "u1",
      diet: "jain",
      allergens: ["dairy", "sesame"],
      unsupported_allergens: ["sesame"],
      city: "Delhi",
      delivery_address: "10 Connaught Place",
      lat: null,
      lng: null,
      default_budget_paise: 50000,
    });
    updateProfileMock.mockResolvedValue({
      user_id: "u1",
      diet: "veg",
      allergens: ["dairy", "peanut", "sesame"],
      unsupported_allergens: ["sesame"],
      city: "Mumbai",
      delivery_address: "10 Marine Drive",
      lat: null,
      lng: null,
      default_budget_paise: 60000,
    });

    render(<ProfilePage />);
    expect(await screen.findByText("Profile & Dietary Preferences")).toBeInTheDocument();
    expect(screen.getByText(/Unsupported allergens declared/i)).toBeInTheDocument();
    expect(screen.getByDisplayValue("Delhi")).toBeInTheDocument();
    expect(screen.getByDisplayValue("500")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /^Vegetarian/i }));
    fireEvent.click(screen.getByRole("button", { name: "Peanut" }));
    fireEvent.change(screen.getByLabelText("City"), { target: { value: "Mumbai" } });
    fireEvent.change(screen.getByLabelText("Default budget (₹)"), { target: { value: "600" } });
    fireEvent.change(screen.getByLabelText("Delivery address"), {
      target: { value: "10 Marine Drive" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Preferences" }));

    await waitFor(() => {
      expect(updateProfileMock).toHaveBeenCalledWith({
        diet: "veg",
        allergens: ["dairy", "peanut", "sesame"],
        city: "Mumbai",
        delivery_address: "10 Marine Drive",
        lat: null,
        lng: null,
        default_budget_paise: 60000,
      });
    });
    expect(await screen.findByText("Preferences saved successfully.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Sign Out" }));
    expect(signOutMock).toHaveBeenCalledTimes(1);
  });

  it("preserves existing non-null lat/lng when updating unrelated fields", async () => {
    getProfileMock.mockResolvedValue({
      user_id: "u1",
      diet: "veg",
      allergens: [],
      unsupported_allergens: [],
      city: "Bengaluru",
      delivery_address: "12 MG Road",
      lat: 12.9716,
      lng: 77.5946,
      default_budget_paise: 40000,
    });
    updateProfileMock.mockResolvedValue({
      user_id: "u1",
      diet: "jain",
      allergens: [],
      unsupported_allergens: [],
      city: "Bengaluru",
      delivery_address: "12 MG Road",
      lat: 12.9716,
      lng: 77.5946,
      default_budget_paise: 75000,
    });

    render(<ProfilePage />);
    expect(await screen.findByDisplayValue("400")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("radio", { name: /^Jain/i }));
    fireEvent.change(screen.getByLabelText("Default budget (₹)"), { target: { value: "750" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Preferences" }));

    await waitFor(() => {
      expect(updateProfileMock).toHaveBeenCalledWith({
        diet: "jain",
        allergens: [],
        city: "Bengaluru",
        delivery_address: "12 MG Road",
        lat: 12.9716,
        lng: 77.5946,
        default_budget_paise: 75000,
      });
    });
    expect(await screen.findByText("Preferences saved successfully.")).toBeInTheDocument();
  });
});
