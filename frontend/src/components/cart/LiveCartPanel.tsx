"use client";

import React, { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Clock, RefreshCw, ShieldCheck, ShoppingBag, Trash2, X } from "lucide-react";
import { useCart } from "@/contexts/CartContext";
import { useOrderPreview } from "@/contexts/OrderPreviewContext";
import { formatPaise } from "@/lib/format";
import { BannerAlert, Button } from "@/components/ui/primitives";
import { CartItemRow } from "./CartItemRow";

export function LiveCartPanel({ onReviewOrder }: { onReviewOrder?: () => void } = {}) {
  const {
    state,
    refreshCart,
    setItemQuantity,
    removeItem,
    clearCart,
    clearCartRestrictions,
    dismissMutationError,
  } = useCart();
  const { openPreview } = useOrderPreview();
  const [confirmingClear, setConfirmingClear] = useState(false);

  const { cart, status, loadError, mutationError, pendingTarget } = state;
  const isMutating = status === "mutating";
  const isRefreshing = status === "refreshing";
  const isLoading = status === "loading" && cart === null;
  const hasItems = cart !== null && cart.items.length > 0;
  const hasTempCartRestrictions = Boolean(
    cart && (cart.active_diet || (cart.active_allergens && cart.active_allergens.length > 0))
  );

  async function handleConfirmClear() {
    setConfirmingClear(false);
    await clearCart();
  }

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-border px-4">
        <div className="flex items-center gap-2 text-ink">
          <ShoppingBag className="h-4 w-4 text-brand" aria-hidden="true" />
          <h2 className="font-display text-sm font-semibold">Your Cart</h2>
          {hasItems && (
            <span className="rounded-full bg-brand-soft px-2 py-0.5 text-[11px] font-semibold text-brand tabular-nums">
              {cart.items.reduce((sum, item) => sum + item.quantity, 0)}
            </span>
          )}
        </div>
        <button
          type="button"
          aria-label="Refresh cart"
          disabled={isRefreshing || isMutating}
          onClick={() => void refreshCart()}
          className="rounded-md p-1.5 text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin text-brand" : ""}`}
            aria-hidden="true"
          />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-4 py-4">
        {hasTempCartRestrictions && cart && (
          <div
            data-testid="cart-temp-restrictions"
            className="mb-3 rounded-[var(--radius-control)] border border-border bg-canvas p-3 text-xs"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="flex items-center gap-1.5 font-semibold text-ink">
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-brand" aria-hidden="true" />
                  Temporary Cart Restrictions
                </p>
                <p className="mt-1 text-ink-secondary">
                  {cart.active_diet ? `Diet: ${cart.active_diet}` : "Diet: account default"}
                  {cart.active_allergens && cart.active_allergens.length > 0
                    ? ` · Allergens: ${cart.active_allergens.join(", ")}`
                    : ""}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-muted">
                  Applies to this cart only. Permanent rules live in{" "}
                  <Link href="/profile" className="font-medium text-brand underline">
                    Profile
                  </Link>
                  .
                </p>
              </div>
              {clearCartRestrictions && (
                <button
                  type="button"
                  disabled={isMutating}
                  aria-label="Clear temporary cart restrictions"
                  onClick={() => void clearCartRestrictions()}
                  className="inline-flex min-h-7 shrink-0 items-center gap-1 rounded border border-border bg-surface px-2 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-muted hover:text-ink disabled:opacity-50"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                  Clear
                </button>
              )}
            </div>
          </div>
        )}

        {mutationError && (
          <div className="mb-3">
            <BannerAlert tone="error">
              <div className="flex items-start justify-between gap-2">
                <span>{mutationError.message}</span>
                <button
                  type="button"
                  onClick={dismissMutationError}
                  className="shrink-0 text-xs font-medium underline"
                >
                  Dismiss
                </button>
              </div>
            </BannerAlert>
          </div>
        )}

        {isLoading ? (
          <div className="space-y-3" aria-label="Loading cart">
            <div className="h-12 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
            <div className="h-16 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
            <div className="h-16 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
          </div>
        ) : status === "error" && cart === null ? (
          <BannerAlert tone="error" title="Could not load cart">
            <div className="space-y-2">
              <p>{loadError || "Unable to fetch your cart right now."}</p>
              <Button size="sm" variant="secondary" onClick={() => void refreshCart()}>
                Retry
              </Button>
            </div>
          </BannerAlert>
        ) : !hasItems ? (
          <div className="rounded-[var(--radius-card)] border border-dashed border-border bg-canvas p-5 text-center">
            <p className="text-sm font-medium text-ink">Your cart is empty</p>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
              Ask Genie to discover restaurants and add dishes. Confirmed items and authoritative
              prices will appear here.
            </p>
          </div>
        ) : (
          <div className="space-y-4">
            {cart.restaurant && (
              <div className="rounded-[var(--radius-control)] border border-border bg-canvas p-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-ink">
                      {cart.restaurant.name}
                    </p>
                    <p className="text-xs text-ink-secondary">
                      {cart.restaurant.cuisine} · {cart.restaurant.city}
                    </p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      cart.restaurant.currently_open
                        ? "bg-success-soft text-success"
                        : "bg-danger-soft text-danger"
                    }`}
                  >
                    {cart.restaurant.currently_open ? "Open" : "Closed"}
                  </span>
                </div>
                <p
                  className="mt-1.5 inline-flex items-center gap-1 text-[11px] text-ink-muted"
                  title={cart.restaurant.eta_assumptions}
                >
                  <Clock className="h-3 w-3" aria-hidden="true" />
                  Est. {cart.restaurant.eta_minutes} mins
                </p>
              </div>
            )}

            {(cart.has_stale_items || cart.warnings.length > 0) && (
              <BannerAlert tone="warning" title="Please review your cart">
                <ul className="space-y-1 text-xs">
                  {cart.has_stale_items && (
                    <li className="flex items-center gap-1">
                      <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                      Some items changed or are unavailable.
                    </li>
                  )}
                  {cart.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              </BannerAlert>
            )}

            <ul aria-label="Cart items">
              {cart.items.map((item) => (
                <CartItemRow
                  key={item.cart_item_id}
                  item={item}
                  isBusy={isMutating && pendingTarget === item.dish_id}
                  disabled={isMutating}
                  onChangeQuantity={(dishId, qty) => void setItemQuantity(dishId, qty)}
                  onRemove={(dishId) => void removeItem(dishId)}
                />
              ))}
            </ul>
          </div>
        )}
      </div>

      {hasItems && (
        <div className="shrink-0 space-y-3 border-t border-border bg-surface px-4 py-4">
          <dl aria-live="polite" aria-atomic="true" className="space-y-1.5 text-xs">
            <div className="flex items-center justify-between text-ink-secondary">
              <dt>Item subtotal</dt>
              <dd className="tabular-nums">{formatPaise(cart.subtotal_paise)}</dd>
            </div>
            <div className="flex items-center justify-between text-ink-secondary">
              <dt>
                Delivery fee
                {cart.is_simulation_policy && (
                  <span className="ml-1 text-[10px] text-ink-muted">(simulated)</span>
                )}
              </dt>
              <dd className="tabular-nums">{formatPaise(cart.delivery_fee_paise)}</dd>
            </div>
            {cart.platform_fee_paise > 0 && (
              <div className="flex items-center justify-between text-ink-secondary">
                <dt>Platform fee</dt>
                <dd className="tabular-nums">{formatPaise(cart.platform_fee_paise)}</dd>
              </div>
            )}
            {cart.gst_paise > 0 && (
              <div className="flex items-center justify-between text-ink-secondary">
                <dt>GST</dt>
                <dd className="tabular-nums">{formatPaise(cart.gst_paise)}</dd>
              </div>
            )}
            <div className="flex items-center justify-between border-t border-border pt-2 text-sm font-bold text-ink">
              <dt>Total</dt>
              <dd className="tabular-nums">{formatPaise(cart.total_paise)}</dd>
            </div>
          </dl>

          {confirmingClear ? (
            <div className="flex items-center gap-2">
              <Button
                variant="danger"
                size="sm"
                className="flex-1"
                isLoading={isMutating && pendingTarget === "__clear__"}
                onClick={() => void handleConfirmClear()}
              >
                Confirm Clear
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setConfirmingClear(false)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                disabled={isMutating}
                onClick={() => setConfirmingClear(true)}
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-xs font-medium text-ink-muted transition-colors hover:bg-danger-soft hover:text-danger disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                Clear cart
              </button>
              <span className="text-[11px] text-ink-muted">v{cart.version}</span>
            </div>
          )}

          <Button
            type="button"
            className="w-full"
            disabled={isMutating || cart.has_stale_items}
            onClick={() => {
              onReviewOrder?.();
              void openPreview();
            }}
          >
            Review & Confirm Order
          </Button>
        </div>
      )}
    </div>
  );
}
