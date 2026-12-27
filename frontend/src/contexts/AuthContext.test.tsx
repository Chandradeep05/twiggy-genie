import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { Session, User } from "@supabase/supabase-js";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AuthPage from "@/app/auth/page";
import { AuthProvider, useAuth } from "./AuthContext";

const replaceMock = vi.fn();
const getSessionMock = vi.fn();
const onAuthStateChangeMock = vi.fn();
const signInWithPasswordMock = vi.fn();
const signUpMock = vi.fn();
const signOutMock = vi.fn();
const refreshSessionMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/supabase", () => ({
  createSupabaseBrowserClient: () => ({
    auth: {
      getSession: getSessionMock,
      onAuthStateChange: onAuthStateChangeMock,
      signInWithPassword: signInWithPasswordMock,
      signUp: signUpMock,
      signOut: signOutMock,
      refreshSession: refreshSessionMock,
    },
  }),
}));

function makeUser(id = "u-1", email = "user@example.com"): User {
  return {
    id,
    email,
    app_metadata: {},
    user_metadata: {},
    aud: "authenticated",
    created_at: "2026-01-01T00:00:00.000Z",
  } as User;
}

function makeSession(user: User): Session {
  return {
    access_token: "access-token-test",
    refresh_token: "refresh-token-test",
    expires_in: 3600,
    token_type: "bearer",
    user,
  } as Session;
}

function AuthStateProbe() {
  const { user, session, isLoading, signUp, signIn } = useAuth();
  return (
    <div>
      <span data-testid="loading">{String(isLoading)}</span>
      <span data-testid="user-id">{user?.id ?? "null"}</span>
      <span data-testid="has-session">{String(session !== null)}</span>
      <button
        type="button"
        onClick={() => void signUp("new@example.com", "strongpass1")}
      >
        Trigger SignUp
      </button>
      <button
        type="button"
        onClick={() => void signIn("existing@example.com", "strongpass1")}
      >
        Trigger SignIn
      </button>
    </div>
  );
}

describe("AuthProvider", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getSessionMock.mockResolvedValue({ data: { session: null } });
    onAuthStateChangeMock.mockReturnValue({
      data: { subscription: { unsubscribe: vi.fn() } },
    });
  });

  it("keeps application user null when signUp returns an unconfirmed user without a session", async () => {
    const unconfirmedUser = makeUser("u-unconfirmed", "new@example.com");
    signUpMock.mockResolvedValue({
      data: { user: unconfirmedUser, session: null },
      error: null,
    });

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("loading")).toHaveTextContent("false");
    });

    fireEvent.click(screen.getByRole("button", { name: "Trigger SignUp" }));

    await waitFor(() => {
      expect(signUpMock).toHaveBeenCalledWith({
        email: "new@example.com",
        password: "strongpass1",
        options: { emailRedirectTo: `${window.location.origin}/auth/callback` },
      });
    });

    expect(screen.getByTestId("user-id")).toHaveTextContent("null");
    expect(screen.getByTestId("has-session")).toHaveTextContent("false");
  });

  it("sets authenticated user and session when signUp returns a valid session", async () => {
    const confirmedUser = makeUser("u-confirmed", "new@example.com");
    const session = makeSession(confirmedUser);
    signUpMock.mockResolvedValue({
      data: { user: confirmedUser, session },
      error: null,
    });

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("loading")).toHaveTextContent("false");
    });

    fireEvent.click(screen.getByRole("button", { name: "Trigger SignUp" }));

    await waitFor(() => {
      expect(screen.getByTestId("user-id")).toHaveTextContent("u-confirmed");
    });
    expect(screen.getByTestId("has-session")).toHaveTextContent("true");
  });

  it("keeps user on /auth with confirmation message visible when AuthPage uses real AuthProvider", async () => {
    const unconfirmedUser = makeUser("u-pending", "pending@example.com");
    signUpMock.mockResolvedValue({
      data: { user: unconfirmedUser, session: null },
      error: null,
    });

    render(
      <AuthProvider>
        <AuthPage />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Sign In" })).toBeEnabled();
    });

    fireEvent.click(screen.getByRole("tab", { name: "Create Account" }));
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "pending@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "strongpass1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create Account" }));

    expect(
      await screen.findByText(/check your email to confirm your address/i)
    ).toBeInTheDocument();
    expect(replaceMock).not.toHaveBeenCalledWith("/profile");
  });

  it("sets authenticated user on signIn", async () => {
    const signedInUser = makeUser("u-login", "existing@example.com");
    const session = makeSession(signedInUser);
    signInWithPasswordMock.mockResolvedValue({
      data: { user: signedInUser, session },
      error: null,
    });

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("loading")).toHaveTextContent("false");
    });

    fireEvent.click(screen.getByRole("button", { name: "Trigger SignIn" }));

    await waitFor(() => {
      expect(screen.getByTestId("user-id")).toHaveTextContent("u-login");
    });
    expect(screen.getByTestId("has-session")).toHaveTextContent("true");
  });

  it("restores authenticated session from getSession", async () => {
    const restoredUser = makeUser("u-restored", "restored@example.com");
    getSessionMock.mockResolvedValue({
      data: { session: makeSession(restoredUser) },
    });

    render(
      <AuthProvider>
        <AuthStateProbe />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("loading")).toHaveTextContent("false");
    });
    expect(screen.getByTestId("user-id")).toHaveTextContent("u-restored");
    expect(screen.getByTestId("has-session")).toHaveTextContent("true");
  });
});
