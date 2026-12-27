"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Clock, LogOut, MapPin, RefreshCw, Sparkles } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { ApiError } from "@/lib/api/errors";
import type { OrderResponse } from "@/lib/api/order-types";
import { formatPaise } from "@/lib/format";
import { BannerAlert, Button, Card } from "@/components/ui/primitives";
import {
  OrderStatusStepper,
  getOrderStatusBadgeClass,
  getOrderStatusLabel,
  isTerminalOrderStatus,
} from "@/components/orders/OrderStatusStepper";

const POLL_INTERVAL_MS = 10_000;

export default function OrderDetailPage() {
  const params = useParams<{ orderId: string }>();
  const orderId = params?.orderId ?? "";
  const router = useRouter();
  const { user, isLoading: authLoading, apiClient, signOut } = useAuth();

  const [order, setOrder] = useState<OrderResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);

  const currentUserIdRef = useRef<string | null>(user?.id ?? null);
  const activeOrderIdRef = useRef<string>(orderId);
  const prevUserIdRef = useRef<string | null>(null);
  const requestSeqRef = useRef(0);
  const latestAppliedSeqRef = useRef(0);
  const fetchAbortRef = useRef<AbortController | null>(null);
  const cancelAbortRef = useRef<AbortController | null>(null);
  const pollInFlightRef = useRef(false);

  currentUserIdRef.current = user?.id ?? null;
  activeOrderIdRef.current = orderId;

  useEffect(() => {
    const nextUserId = user?.id ?? null;
    if (prevUserIdRef.current !== nextUserId) {
      fetchAbortRef.current?.abort();
      fetchAbortRef.current = null;
      cancelAbortRef.current?.abort();
      cancelAbortRef.current = null;
      pollInFlightRef.current = false;
      latestAppliedSeqRef.current = requestSeqRef.current;
      setOrder(null);
      setLoadError(null);
      setActionError(null);
      setConfirmingCancel(false);
      prevUserIdRef.current = nextUserId;
    }
  }, [user?.id]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  const fetchOrder = useCallback(
    async (isBackgroundPoll = false) => {
      const requestUserId = currentUserIdRef.current;
      if (!requestUserId || !orderId) return;
      if (isBackgroundPoll && pollInFlightRef.current) return;

      if (isBackgroundPoll) {
        pollInFlightRef.current = true;
      } else {
        fetchAbortRef.current?.abort();
      }

      const controller = new AbortController();
      fetchAbortRef.current = controller;
      const targetOrderId = orderId;
      const seq = ++requestSeqRef.current;

      if (!isBackgroundPoll) {
        setIsRefreshing(true);
        setLoadError(null);
      }

      try {
        const res = await apiClient.getOrder(targetOrderId, controller.signal);
        if (
          controller.signal.aborted ||
          currentUserIdRef.current !== requestUserId ||
          activeOrderIdRef.current !== targetOrderId ||
          res.id !== targetOrderId ||
          seq < latestAppliedSeqRef.current
        ) {
          return;
        }
        latestAppliedSeqRef.current = seq;
        setOrder(res);
        setLoadError(null);
      } catch (err) {
        if (
          controller.signal.aborted ||
          currentUserIdRef.current !== requestUserId ||
          activeOrderIdRef.current !== targetOrderId ||
          seq < latestAppliedSeqRef.current
        ) {
          return;
        }
        if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
        if (!isBackgroundPoll) {
          setLoadError(err instanceof Error ? err.message : "Could not load order details.");
        }
      } finally {
        if (fetchAbortRef.current === controller) {
          fetchAbortRef.current = null;
        }
        if (isBackgroundPoll) {
          pollInFlightRef.current = false;
        } else if (
          currentUserIdRef.current === requestUserId &&
          activeOrderIdRef.current === targetOrderId
        ) {
          setIsLoading(false);
          setIsRefreshing(false);
        }
      }
    },
    [apiClient, orderId]
  );

  useEffect(() => {
    if (authLoading || !user || !orderId) return;
    cancelAbortRef.current?.abort();
    cancelAbortRef.current = null;
    setOrder(null);
    setLoadError(null);
    setActionError(null);
    setConfirmingCancel(false);
    setIsCancelling(false);
    setIsLoading(true);
    void fetchOrder(false);
  }, [authLoading, user, orderId, fetchOrder]);

  // Visibility-aware 10s polling while order is non-terminal.
  const orderKey = order?.id ?? null;
  const orderStatus = order?.status ?? null;
  useEffect(() => {
    if (authLoading || !user || !orderKey || !orderStatus || isTerminalOrderStatus(orderStatus)) {
      return;
    }

    const tick = () => {
      if (document.visibilityState === "visible") {
        void fetchOrder(true);
      }
    };

    const intervalId = window.setInterval(tick, POLL_INTERVAL_MS);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") {
        void fetchOrder(true);
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [authLoading, user, orderKey, orderStatus, fetchOrder]);

  useEffect(() => {
    return () => {
      fetchAbortRef.current?.abort();
      cancelAbortRef.current?.abort();
    };
  }, []);

  async function handleConfirmCancel() {
    const requestUserId = currentUserIdRef.current;
    if (!requestUserId || !order || isCancelling) return;

    setIsCancelling(true);
    setActionError(null);
    setConfirmingCancel(false);

    fetchAbortRef.current?.abort();
    fetchAbortRef.current = null;
    const controller = new AbortController();
    cancelAbortRef.current = controller;
    const seq = ++requestSeqRef.current;

    try {
      const updated = await apiClient.cancelOrder(order.id, controller.signal);
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current ||
        updated.id !== orderId
      ) {
        return;
      }
      latestAppliedSeqRef.current = seq;
      setOrder(updated);
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      if (err instanceof ApiError && err.code === "ORDER_NOT_CANCELLABLE") {
        setActionError(err.message);
        void fetchOrder(false);
      } else {
        setActionError(err instanceof Error ? err.message : "Could not cancel this order.");
      }
    } finally {
      if (cancelAbortRef.current === controller) {
        cancelAbortRef.current = null;
      }
      if (currentUserIdRef.current === requestUserId) {
        setIsCancelling(false);
      }
    }
  }

  if (authLoading || !user) {
    return (
      <main className="mx-auto flex min-h-screen max-w-4xl items-center justify-center px-4">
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
            <Link href="/orders" className="text-xs font-medium text-ink-secondary hover:text-ink">
              Orders
            </Link>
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

      <main className="mx-auto max-w-4xl space-y-6 px-4 py-8 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <Link
              href="/orders"
              className="mb-1 inline-flex items-center gap-1 text-xs font-medium text-ink-secondary hover:text-ink"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              All Orders
            </Link>
            <h1 className="font-display text-2xl font-bold tracking-tight text-ink">
              {order ? `Order ${order.order_number}` : "Order Details"}
            </h1>
          </div>
          {order && (
            <Button
              size="sm"
              variant="secondary"
              disabled={isRefreshing}
              onClick={() => void fetchOrder(false)}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              Refresh status
            </Button>
          )}
        </div>

        {isLoading && !order ? (
          <Card>
            <p className="text-sm text-ink-muted">Loading order…</p>
          </Card>
        ) : loadError && !order ? (
          <BannerAlert tone="error" title="Could not load order">
            <div className="space-y-2">
              <p>{loadError}</p>
              <Button size="sm" variant="secondary" onClick={() => void fetchOrder(false)}>
                Retry
              </Button>
            </div>
          </BannerAlert>
        ) : order ? (
          <>
            {actionError && <BannerAlert tone="error">{actionError}</BannerAlert>}

            <Card className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="text-base font-bold text-ink">{order.restaurant_name}</p>
                  <p className="mt-1 inline-flex items-center gap-1.5 text-xs text-ink-secondary">
                    <Clock className="h-3.5 w-3.5 text-brand" aria-hidden="true" />
                    Est. {order.eta_minutes} mins · Placed{" "}
                    {new Date(order.placed_at).toLocaleString("en-IN")}
                  </p>
                </div>
                <span
                  className={`rounded-full px-3 py-1 text-xs font-semibold ${getOrderStatusBadgeClass(order.status)}`}
                >
                  {getOrderStatusLabel(order.status)}
                </span>
              </div>

              <OrderStatusStepper status={order.status} cancelledAt={order.cancelled_at} />

              {(order.delivery_address || order.customer_instructions) && (
                <div className="space-y-1.5 rounded-[var(--radius-control)] border border-border bg-canvas p-3.5 text-xs text-ink-secondary">
                  {order.delivery_address && (
                    <p className="flex items-start gap-1.5">
                      <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" aria-hidden="true" />
                      <span>
                        {order.delivery_address}
                        {order.delivery_city ? `, ${order.delivery_city}` : ""}
                      </span>
                    </p>
                  )}
                  {order.customer_instructions && (
                    <p>
                      <span className="font-medium text-ink">Instructions:</span>{" "}
                      {order.customer_instructions}
                    </p>
                  )}
                </div>
              )}

              <div>
                <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                  Items
                </h2>
                <ul className="divide-y divide-border rounded-[var(--radius-control)] border border-border px-3.5">
                  {order.items.map((item) => (
                    <li key={item.id} className="flex items-center justify-between gap-2 py-2.5 text-sm">
                      <span>
                        {item.quantity} × {item.dish_name}
                      </span>
                      <span className="font-semibold tabular-nums">
                        {formatPaise(item.line_total_paise)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>

              <dl className="space-y-1.5 border-t border-border pt-4 text-xs">
                <div className="flex justify-between text-ink-secondary">
                  <dt>Subtotal</dt>
                  <dd className="tabular-nums">{formatPaise(order.subtotal_paise)}</dd>
                </div>
                <div className="flex justify-between text-ink-secondary">
                  <dt>Delivery fee</dt>
                  <dd className="tabular-nums">{formatPaise(order.delivery_fee_paise)}</dd>
                </div>
                {order.platform_fee_paise > 0 && (
                  <div className="flex justify-between text-ink-secondary">
                    <dt>Platform fee</dt>
                    <dd className="tabular-nums">{formatPaise(order.platform_fee_paise)}</dd>
                  </div>
                )}
                {order.gst_paise > 0 && (
                  <div className="flex justify-between text-ink-secondary">
                    <dt>GST</dt>
                    <dd className="tabular-nums">{formatPaise(order.gst_paise)}</dd>
                  </div>
                )}
                <div className="flex justify-between border-t border-border pt-2 text-sm font-bold text-ink">
                  <dt>Total paid</dt>
                  <dd className="tabular-nums">{formatPaise(order.total_paise)}</dd>
                </div>
              </dl>

              {order.is_cancellable && (
                <div className="border-t border-border pt-4">
                  {confirmingCancel ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-medium text-ink">Cancel this order?</span>
                      <Button
                        size="sm"
                        variant="danger"
                        isLoading={isCancelling}
                        onClick={() => void handleConfirmCancel()}
                      >
                        Confirm Cancellation
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={isCancelling}
                        onClick={() => setConfirmingCancel(false)}
                      >
                        Keep Order
                      </Button>
                    </div>
                  ) : (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => setConfirmingCancel(true)}
                    >
                      Cancel Order
                    </Button>
                  )}
                </div>
              )}
            </Card>
          </>
        ) : null}
      </main>
    </div>
  );
}
