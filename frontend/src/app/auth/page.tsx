"use client";

import React, { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Sparkles } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { BannerAlert, Button, Card, FormField, Input } from "@/components/ui/primitives";

type AuthMode = "login" | "signup";

function validateEmail(email: string): string | undefined {
  const trimmed = email.trim();
  if (!trimmed) return "Email address is required.";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) return "Enter a valid email address.";
  return undefined;
}

function validatePassword(password: string, mode: AuthMode): string | undefined {
  if (!password) return "Password is required.";
  if (mode === "signup" && password.length < 8) {
    return "Password must be at least 8 characters.";
  }
  return undefined;
}

function AuthPageContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, isLoading, configError, signIn, signUp } = useAuth();

  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState<{ email?: string; password?: string }>({});
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const reason = searchParams.get("reason");
  const sessionExpired = reason === "session_expired";
  const confirmationFailed = reason === "confirmation_failed";

  useEffect(() => {
    if (!isLoading && user) {
      router.replace("/profile");
    }
  }, [isLoading, user, router]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitError(null);
    setInfoMessage(null);

    const emailErr = validateEmail(email);
    const passwordErr = validatePassword(password, mode);
    setFieldErrors({ email: emailErr, password: passwordErr });
    if (emailErr || passwordErr) return;

    setIsSubmitting(true);
    try {
      if (mode === "login") {
        const res = await signIn(email.trim(), password);
        if (res.error) {
          setSubmitError(res.error);
          return;
        }
        router.replace("/profile");
      } else {
        const res = await signUp(email.trim(), password);
        if (res.error) {
          setSubmitError(res.error);
          return;
        }
        if (res.needsConfirmation) {
          setInfoMessage(
            "Account created. Please check your email to confirm your address before signing in."
          );
          setMode("login");
          setPassword("");
          return;
        }
        router.replace("/profile");
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-md flex-col justify-center px-4 py-12">
      <div className="mb-8 text-center">
        <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-brand text-white">
          <Sparkles className="h-5 w-5" aria-hidden="true" />
        </div>
        <h1 className="font-display text-2xl font-bold tracking-tight text-ink">Twiggy Genie</h1>
        <p className="mt-1.5 text-sm text-ink-secondary">
          Sign in to manage your dietary preferences and start ordering.
        </p>
      </div>

      <Card>
        <div
          role="tablist"
          aria-label="Authentication mode"
          className="mb-6 grid grid-cols-2 gap-1 rounded-[var(--radius-control)] bg-surface-muted p-1"
        >
          {(["login", "signup"] as const).map((tab) => {
            const active = mode === tab;
            return (
              <button
                key={tab}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => {
                  setMode(tab);
                  setFieldErrors({});
                  setSubmitError(null);
                  setInfoMessage(null);
                }}
                className={`h-8 rounded-md text-sm font-medium transition-colors ${
                  active ? "bg-surface text-ink shadow-xs" : "text-ink-secondary hover:text-ink"
                }`}
              >
                {tab === "login" ? "Sign In" : "Create Account"}
              </button>
            );
          })}
        </div>

        <div className="space-y-4">
          {configError && <BannerAlert tone="error">{configError}</BannerAlert>}
          {sessionExpired && !submitError && (
            <BannerAlert tone="warning">
              Your session expired. Please sign in again to continue.
            </BannerAlert>
          )}
          {confirmationFailed && !submitError && !infoMessage && (
            <BannerAlert tone="error">
              Email confirmation failed or the link has expired. Please sign in or try again.
            </BannerAlert>
          )}
          {submitError && <BannerAlert tone="error">{submitError}</BannerAlert>}
          {infoMessage && <BannerAlert tone="success">{infoMessage}</BannerAlert>}

          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            <FormField id="auth-email" label="Email" error={fieldErrors.email}>
              <Input
                id="auth-email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={isSubmitting}
              />
            </FormField>

            <FormField
              id="auth-password"
              label="Password"
              hint={mode === "signup" ? "Use at least 8 characters." : undefined}
              error={fieldErrors.password}
            >
              <Input
                id="auth-password"
                type="password"
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={isSubmitting}
              />
            </FormField>

            <Button type="submit" className="w-full" isLoading={isSubmitting} disabled={isLoading}>
              {mode === "login" ? "Sign In" : "Create Account"}
            </Button>
          </form>
        </div>
      </Card>
    </main>
  );
}

export default function AuthPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto flex min-h-screen max-w-md items-center justify-center px-4">
          <p className="text-sm text-ink-muted">Loading authentication…</p>
        </main>
      }
    >
      <AuthPageContent />
    </Suspense>
  );
}
