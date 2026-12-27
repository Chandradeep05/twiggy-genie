import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AuthPage from "./page";

const replaceMock = vi.fn();
const signInMock = vi.fn();
const signUpMock = vi.fn();
let currentSearchParams = new URLSearchParams();
let authState = {
  user: null as { id: string; email: string } | null,
  session: null,
  isLoading: false,
  configError: null as string | null,
  apiClient: {},
  signIn: signInMock,
  signUp: signUpMock,
  signOut: vi.fn(),
};

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
  useSearchParams: () => currentSearchParams,
}));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => authState,
}));

describe("AuthPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentSearchParams = new URLSearchParams();
    authState = { ...authState, user: null, isLoading: false, configError: null };
  });

  it("validates email and password before submitting login", async () => {
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByText("Email address is required.")).toBeInTheDocument();
    expect(screen.getByText("Password is required.")).toBeInTheDocument();
    expect(signInMock).not.toHaveBeenCalled();
  });

  it("validates password length on signup and shows confirmation message", async () => {
    signUpMock.mockResolvedValue({ error: null, needsConfirmation: true });
    render(<AuthPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Create Account" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "new@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "short" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Account" }));

    expect(await screen.findByText("Password must be at least 8 characters.")).toBeInTheDocument();
    expect(signUpMock).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "strongpass1" } });
    fireEvent.click(screen.getByRole("button", { name: "Create Account" }));
    expect(
      await screen.findByText(/check your email to confirm your address/i)
    ).toBeInTheDocument();
  });

  it("redirects restored authenticated session to /profile", async () => {
    authState = { ...authState, user: { id: "u1", email: "u1@example.com" }, isLoading: false };
    render(<AuthPage />);
    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith("/profile");
    });
  });

  it("displays backend/Supabase sign-in error", async () => {
    signInMock.mockResolvedValue({ error: "Invalid login credentials" });
    render(<AuthPage />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@b.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrongpass" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
    expect(await screen.findByText("Invalid login credentials")).toBeInTheDocument();
  });

  it("displays an error alert when redirected with reason=confirmation_failed", () => {
    currentSearchParams = new URLSearchParams("reason=confirmation_failed");
    render(<AuthPage />);
    expect(
      screen.getByText(/email confirmation failed or the link has expired/i)
    ).toBeInTheDocument();
  });
});
