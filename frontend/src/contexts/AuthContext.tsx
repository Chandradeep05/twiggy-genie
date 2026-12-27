"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { Session, SupabaseClient, User } from "@supabase/supabase-js";
import { ApiClient } from "@/lib/api/client";
import { createSupabaseBrowserClient } from "@/lib/supabase";

export interface AuthContextValue {
  user: User | null;
  session: Session | null;
  isLoading: boolean;
  configError: string | null;
  apiClient: ApiClient;
  signIn: (email: string, password: string) => Promise<{ error: string | null }>;
  signUp: (email: string, password: string) => Promise<{ error: string | null; needsConfirmation: boolean }>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [session, setSession] = useState<Session | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [configError, setConfigError] = useState<string | null>(null);
  const supabaseRef = useRef<SupabaseClient | null>(null);

  const getSupabase = useCallback((): SupabaseClient | null => {
    if (supabaseRef.current) return supabaseRef.current;
    try {
      const client = createSupabaseBrowserClient();
      supabaseRef.current = client;
      return client;
    } catch (err) {
      setConfigError(err instanceof Error ? err.message : "Supabase configuration is missing.");
      return null;
    }
  }, []);

  useEffect(() => {
    const supabase = getSupabase();
    if (!supabase) {
      setIsLoading(false);
      return;
    }

    let active = true;
    supabase.auth
      .getSession()
      .then(({ data }) => {
        if (!active) return;
        setSession(data.session ?? null);
        setUser(data.session?.user ?? null);
      })
      .catch(() => {
        if (!active) return;
        setSession(null);
        setUser(null);
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });

    const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      if (!active) return;
      setSession(nextSession ?? null);
      setUser(nextSession?.user ?? null);
    });

    return () => {
      active = false;
      listener.subscription.unsubscribe();
    };
  }, [getSupabase]);

  const apiClient = useMemo(
    () =>
      new ApiClient({
        auth: {
          getAccessToken: async () => {
            const supabase = getSupabase();
            if (!supabase) return null;
            const { data } = await supabase.auth.getSession();
            return data.session?.access_token ?? null;
          },
          refreshAccessToken: async () => {
            const supabase = getSupabase();
            if (!supabase) return null;
            const { data, error } = await supabase.auth.refreshSession();
            if (error || !data.session) return null;
            setSession(data.session);
            setUser(data.session.user);
            return data.session.access_token;
          },
          onAuthExpired: () => {
            setSession(null);
            setUser(null);
            router.replace("/auth?reason=session_expired");
          },
        },
      }),
    [getSupabase, router]
  );

  const signIn = useCallback(
    async (email: string, password: string) => {
      const supabase = getSupabase();
      if (!supabase) return { error: configError ?? "Authentication service is unavailable." };
      const { data, error } = await supabase.auth.signInWithPassword({ email, password });
      if (error) {
        return { error: error.message };
      }
      setSession(data.session);
      setUser(data.user);
      return { error: null };
    },
    [getSupabase, configError]
  );

  const signUp = useCallback(
    async (email: string, password: string) => {
      const supabase = getSupabase();
      if (!supabase) {
        return {
          error: configError ?? "Authentication service is unavailable.",
          needsConfirmation: false,
        };
      }
      const emailRedirectTo =
        typeof window !== "undefined" ? `${window.location.origin}/auth/callback` : undefined;
      const { data, error } = await supabase.auth.signUp({
        email,
        password,
        ...(emailRedirectTo ? { options: { emailRedirectTo } } : {}),
      });
      if (error) {
        return { error: error.message, needsConfirmation: false };
      }
      setSession(data.session ?? null);
      setUser(data.session?.user ?? null);
      return { error: null, needsConfirmation: data.session === null };
    },
    [getSupabase, configError]
  );

  const signOut = useCallback(async () => {
    const supabase = getSupabase();
    if (supabase) {
      await supabase.auth.signOut();
    }
    setSession(null);
    setUser(null);
    router.replace("/auth");
  }, [getSupabase, router]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      session,
      isLoading,
      configError,
      apiClient,
      signIn,
      signUp,
      signOut,
    }),
    [user, session, isLoading, configError, apiClient, signIn, signUp, signOut]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return ctx;
}
