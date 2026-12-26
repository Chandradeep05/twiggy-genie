"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, LogOut, Receipt, Sparkles } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError } from "@/lib/api/errors";
import type { OrderResponse } from "@/lib/api/order-types";
import { formatPaise } from "@/lib/format";
import { BannerAlert, Button, Card } from "@/components/ui/primitives";
import {
  getOrderStatusBadgeClass,
  getOrderStatusLabel,
} from "@/components/orders/OrderStatusStepper";

export default function OrdersPage() {
  const router = useRouter();
  const { user, isLoading: authLoading, apiClient, signOut } = useAuth();

  const [orders, setOrders] = useState<OrderResponse[]>([]);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const currentUserIdRef = useRef<string | null>(user?.id ?? null);
  const prevUserIdRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  currentUserIdRef.current = user?.id ?? null;

  useEffect(() => {
    const nextUserId = user?.id ?? null;
    if (prevUserIdRef.current !== nextUserId) {
      abortRef.current?.abort();
      abortRef.current = null;
      setOrders([]);
      setPage(1);
      setTotalPages(0);
      setError(null);
      prevUserIdRef.current = nextUserId;
    }
  }, [user?.id]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  const fetchOrders = useCallback(
    async (targetPage: number) => {
      const requestUserId = currentUserIdRef.current;
      if (!requestUserId) return;

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setIsLoading(true);
      setError(null);

      try {
        const res = await apiClient.listOrders(targetPage, 20, controller.signal);
        if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
        setOrders(res.items);
        setTotalPages(res.pagination.total_pages);
      } catch (err) {
        if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
        if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
        setError(err instanceof Error ? err.message : "Could not load your orders.");
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
        if (!controller.signal.aborted && currentUserIdRef.current === requestUserId) {
          setIsLoading(false);
        }
      }
    },
    [apiClient]
  );

  useEffect(() => {
    if (authLoading || !user) return;
    void fetchOrders(page);
  }, [authLoading, user, page, fetchOrders]);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  if (authLoading || !user) {
    return (
      <main className="mx-auto flex min-h-screen max-w-3xl items-center justify-center px-4">
        <p className="text-sm text-ink-muted">Checking session…</p>
      </main>
    );
  }

  return (
    <div className="min-h-screen bg-canvas">
      <header className="border-b border-border bg-surface">
        <div className="mx-auto flex h-14 max-w-4xl items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2 font-display text-base font-bold text-ink">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-brand text-white">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </span>
            Twiggy Genie
          </Link>
          <div className="flex items-center gap-3">
            <Link href="/profile" className="text-xs font-medium text-ink-secondary hover:text-ink">
              Profile
            </Link>
            <Button variant="ghost" size="sm" onClick={signOut}>
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              Sign Out
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <div>
            <Link
              href="/"
              className="mb-1 inline-flex items-center gap-1 text-xs font-medium text-ink-secondary hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Back to Genie
            </Link>
            <h1 className="font-display text-2xl font-bold tracking-tight text-ink">Your Orders</h1>
          </div>
        </div>

        {isLoading ? (
          <div className="space-y-3" aria-label="Loading orders">
            <div className="h-24 animate-pulse rounded-[var(--radius-card)] bg-surface-muted" />
            <div className="h-24 animate-pulse rounded-[var(--radius-card)] bg-surface-muted" />
          </div>
        ) : error ? (
          <BannerAlert tone="error" title="Could not load orders">
            <div className="space-y-2">
              <p>{error}</p>
              <Button size="sm" variant="secondary" onClick={() => void fetchOrders(page)}>
                Retry
              </Button>
            </div>
          </BannerAlert>
        ) : orders.length === 0 ? (
          <Card className="text-center">
            <Receipt className="mx-auto h-8 w-8 text-ink-muted" aria-hidden="true" />
            <p className="mt-3 text-base font-semibold text-ink">No orders yet</p>
            <p className="mt-1 text-sm text-ink-secondary">
              Start a conversation with Genie to discover restaurants and place your first order.
            </p>
            <Link
              href="/"
              className="mt-4 inline-flex h-10 items-center justify-center rounded-[var(--radius-control)] bg-brand px-4 text-sm font-medium text-white hover:bg-brand-hover"
            >
              Order with Genie
            </Link>
          </Card>
        ) : (
          <div className="space-y-4">
            <ul className="space-y-3">
              {orders.map((order) => (
                <li key={order.id}>
                  <Link
                    href={`/orders/${order.id}`}
                    className="block rounded-[var(--radius-card)] border border-border bg-surface p-4 transition-colors hover:border-brand"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-semibold text-ink">{order.restaurant_name}</p>
                        <p className="text-xs text-ink-muted">
                          {order.order_number} · {new Date(order.placed_at).toLocaleString("en-IN")}
                        </p>
                      </div>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${getOrderStatusBadgeClass(order.status)}`}
                      >
                        {getOrderStatusLabel(order.status)}
                      </span>
                    </div>
                    <div className="mt-3 flex items-center justify-between text-xs text-ink-secondary">
                      <span>
                        {order.items.reduce((sum, item) => sum + item.quantity, 0)} item(s)
                      </span>
                      <span className="text-sm font-bold text-ink tabular-nums">
                        {formatPaise(order.total_paise)}
                      </span>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>

            {totalPages > 1 && (
              <div className="flex items-center justify-between pt-2 text-xs text-ink-secondary">
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </Button>
                <span>
                  Page {page} of {totalPages}
                </span>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </Button>
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
}
